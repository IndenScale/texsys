"""Tight-coupled AIDC fast-loop synthesis, Pareto P&R, and fast/slow dual-loop sign-off pipeline.

Fast Loop (seconds for hundreds/thousands of candidates):
  RTL Intent -> Parametric 3D Floorplan -> High-Speed Interconnect Timing (Copper vs Optical cliff)
  + TCS Hydraulic PEX + Busway Electrical PEX + Calibrated PDK Liberty (.lib) PPA -> DRC Gate
  -> Exact Multi-Objective Pareto Frontier (CAPEX, PUE, Area).

Slow Loop (Top-K Pareto candidates):
  Auto-materializes each Pareto candidate with its PEX holdup volume & hydraulic impedance into
  ``AidcPlantConfig`` and runs the multi-grey-box dynamic co-simulation sign-off matrix
  (GPU step load, 10 s utility outage ride-through, single-CDU trip & parallel PID hunting audit).
"""

from __future__ import annotations

from dataclasses import dataclass
import itertools
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, write_json
from texsys.pdk import LibertyTable
from texsys.valuation import rank_constraint_margins
from texsys_controls.pid import PidTuning, StagingConfig

from .cosim import (
  AidcPlantConfig,
  CduGreyBoxSpec,
  DynamicScenario,
  PG25_CP_KJ_KG_K,
  WATER_RHO_KG_M3,
  default_slow_loop_scenarios,
  load_official_pdk_liberties,
  pump_basis_issue,
  run_slow_loop_matrix,
)
from .pnr import (
  PnrSolution,
  SiteObstacle,
  parse_obstacles,
  place_and_route_hall,
  render_pnr_solution_usda,
)


@dataclass(frozen=True)
class AidcSynthesisIntent:
  project_name: str
  liquid_rack_count: int
  rack_power_kw: float
  liquid_cooling_fraction: float = 0.80
  air_rack_count: int = 0
  air_rack_power_kw: float = 15.0
  # Site physical boundaries
  max_length_m: float = 50.0
  max_width_m: float = 35.0
  max_floor_load_kpa: float = 16.0
  wet_bulb_c: float = 24.0
  # Rack & pod geometry
  rack_width_m: float = 0.6
  rack_depth_m: float = 1.2
  rack_mass_kg: float = 1450.0
  pod_size_racks: int = 8
  # High-speed interconnect Timing constraint (DAC copper reach cliff -> optical transceivers)
  links_per_rack_to_spine: int = 16
  copper_max_reach_m: float = 5.0
  copper_link_cost_usd: float = 180.0
  copper_link_power_w: float = 1.5
  optical_link_cost_usd: float = 1450.0
  optical_link_power_w: float = 18.0
  tray_vertical_drop_m: float = 1.4
  # Electrical & hydraulic limits
  voltage_v: float = 400.0
  power_factor: float = 0.95
  max_pue: float = 1.25
  max_tcs_dp_kpa: float = 180.0
  max_busway_vdrop_pct: float = 2.5
  # Thermal targets
  tcs_supply_setpoint_c: float = 32.0
  max_tcs_supply_c: float = 40.0
  max_rack_c: float = 65.0
  cdu_rated_kw: float = 800.0
  chiller_unit_kw: float = 1800.0
  # Design space sweep knobs
  row_counts: tuple[int, ...] = (2, 4, 6)
  aisle_widths_m: tuple[float, ...] = (1.4, 1.8, 2.2)
  cdu_topologies: tuple[str, ...] = ("end-of-row", "in-row-distributed")
  tcs_header_dn_mm: tuple[int, ...] = (150, 200, 250)
  buffer_tank_volumes_m3: tuple[float, ...] = (8.0, 35.0, 65.0)
  fws_supply_temps_c: tuple[float, ...] = (18.0, 22.0, 26.0)
  pid_profiles: tuple[str, ...] = ("balanced",)
  # Optional vendor/custom PDK module path overrides (role -> module directory)
  pdk_overrides: tuple[tuple[str, str], ...] = ()
  # Optional structural columns / shafts / keep-out obstacles for obstacle-aware P&R
  obstacles: tuple[SiteObstacle, ...] = ()

  @property
  def total_it_kw(self) -> float:
    return self.liquid_rack_count * self.rack_power_kw + self.air_rack_count * self.air_rack_power_kw

  @property
  def total_liquid_kw(self) -> float:
    return self.liquid_rack_count * self.rack_power_kw * self.liquid_cooling_fraction

  @property
  def total_air_kw(self) -> float:
    return self.total_it_kw - self.total_liquid_kw


def parse_synthesis_intent(payload: dict[str, Any]) -> AidcSynthesisIntent:
  """Parse a JSON ``aidc.intent.json`` document into an ``AidcSynthesisIntent``."""
  if not isinstance(payload, dict) or payload.get("schema_version") != 1:
    raise ValueError("Synthesis intent requires schema_version = 1.")
  site = payload.get("site", {})
  rack = payload.get("rack", {})
  ic = payload.get("interconnect", {})
  limits = payload.get("limits", {})
  thermal = payload.get("thermal", {})
  space = payload.get("design_space", {})
  pdk = payload.get("pdk", {})
  pdk_overrides = tuple(
    sorted((str(k), str(v)) for k, v in pdk.items() if isinstance(v, str) and v.strip())
  ) if isinstance(pdk, dict) else ()
  raw_obstacles = site.get("obstacles") if isinstance(site, dict) and "obstacles" in site else payload.get("obstacles")
  obstacles = parse_obstacles(raw_obstacles)
  return AidcSynthesisIntent(
    project_name=str(payload["project_name"]),
    liquid_rack_count=int(payload["liquid_rack_count"]),
    rack_power_kw=float(payload["rack_power_kw"]),
    liquid_cooling_fraction=float(payload.get("liquid_cooling_fraction", 0.80)),
    air_rack_count=int(payload.get("air_rack_count", 0)),
    air_rack_power_kw=float(payload.get("air_rack_power_kw", 15.0)),
    max_length_m=float(site.get("max_length_m", 50.0)),
    max_width_m=float(site.get("max_width_m", 35.0)),
    max_floor_load_kpa=float(site.get("max_floor_load_kpa", 16.0)),
    wet_bulb_c=float(site.get("wet_bulb_c", 24.0)),
    rack_width_m=float(rack.get("width_m", 0.6)),
    rack_depth_m=float(rack.get("depth_m", 1.2)),
    rack_mass_kg=float(rack.get("mass_kg", 1450.0)),
    pod_size_racks=int(ic.get("pod_size_racks", 8)),
    links_per_rack_to_spine=int(ic.get("links_per_rack_to_spine", 16)),
    copper_max_reach_m=float(ic.get("copper_max_reach_m", 5.0)),
    copper_link_cost_usd=float(ic.get("copper_link_cost_usd", 180.0)),
    copper_link_power_w=float(ic.get("copper_link_power_w", 1.5)),
    optical_link_cost_usd=float(ic.get("optical_link_cost_usd", 1450.0)),
    optical_link_power_w=float(ic.get("optical_link_power_w", 18.0)),
    max_pue=float(limits.get("max_pue", 1.25)),
    max_tcs_dp_kpa=float(limits.get("max_tcs_dp_kpa", 180.0)),
    max_busway_vdrop_pct=float(limits.get("max_busway_vdrop_pct", 2.5)),
    tcs_supply_setpoint_c=float(thermal.get("tcs_supply_setpoint_c", 32.0)),
    max_tcs_supply_c=float(thermal.get("max_tcs_supply_c", 40.0)),
    max_rack_c=float(thermal.get("max_rack_c", 65.0)),
    cdu_rated_kw=float(thermal.get("cdu_rated_kw", 800.0)),
    chiller_unit_kw=float(thermal.get("chiller_unit_kw", 1800.0)),
    row_counts=tuple(int(x) for x in space.get("row_counts", (2, 4, 6))),
    aisle_widths_m=tuple(float(x) for x in space.get("aisle_widths_m", (1.4, 1.8, 2.2))),
    cdu_topologies=tuple(str(x) for x in space.get("cdu_topologies", ("end-of-row", "in-row-distributed"))),
    tcs_header_dn_mm=tuple(int(x) for x in space.get("tcs_header_dn_mm", (150, 200, 250))),
    buffer_tank_volumes_m3=tuple(float(x) for x in space.get("buffer_tank_volumes_m3", (8.0, 35.0, 65.0))),
    fws_supply_temps_c=tuple(float(x) for x in space.get("fws_supply_temps_c", (18.0, 22.0, 26.0))),
    pid_profiles=tuple(str(x) for x in space.get("pid_profiles", ("balanced",))),
    pdk_overrides=pdk_overrides,
    obstacles=obstacles,
  )


def _darcy_pressure_drop_kpa(flow_kg_s: float, length_m: float, dn_mm: int, bend_count: int) -> tuple[float, float]:
  """Return (pressure_drop_kpa, holdup_volume_m3) for single-phase PG25/water pipe run."""
  d_m = dn_mm / 1000.0
  area = math.pi * (d_m * 0.5) ** 2
  vol_m3 = area * length_m
  if flow_kg_s <= 1e-9 or length_m <= 0.0:
    return 0.0, vol_m3
  velocity = (flow_kg_s / WATER_RHO_KG_M3) / area
  # Smooth stainless pipe Darcy friction factor approximation + 90 deg elbows (K=0.45) + tees
  f_darcy = 0.019
  dp_pa = (f_darcy * (length_m / d_m) + 0.45 * bend_count) * 0.5 * WATER_RHO_KG_M3 * velocity * velocity
  return dp_pa / 1000.0, vol_m3


def _pid_for_profile(profile: str) -> PidTuning:
  if profile == "aggressive":
    return PidTuning(
      kp=1.6,
      ki=0.32,
      kd=0.0,
      output_min=0.20,
      output_max=1.0,
      deadband=0.0,
      max_rate_per_s=0.80,
      dead_time_s=7.0,
    )
  return PidTuning(
    kp=0.14,
    ki=0.012,
    kd=0.15,
    output_min=0.25,
    output_max=1.0,
    deadband=0.15,
    max_rate_per_s=0.12,
    dead_time_s=2.0,
  )


VALID_CDU_TOPOLOGIES = ("end-of-row", "in-row-distributed")
VALID_CDU_REDUNDANCIES = ("N+1", "2N", "distributed")
VALID_POWER_TOPOLOGIES = ("radial", "ring", "2N-busway")
VALID_PID_PROFILES = ("balanced", "aggressive")
REQUIRED_LIBERTY_ROLES = ("cdu", "chiller", "ups")
HEADER_DN_OPTIONS = (100, 150, 200, 250, 300)

_COUPLED_VAR_MAP: dict[str, tuple[str, ...]] = {
  "DRC-HALL-LENGTH": ("row_count", "cdu_topology", "cdu_redundancy", "rack_groups"),
  "DRC-HALL-WIDTH": ("row_count", "aisle_width_m"),
  "DRC-FLOOR-LOAD": ("row_count", "aisle_width_m", "cdu_redundancy", "rack_groups"),
  "DRC-TCS-DP": ("tcs_header_dn_mm", "cdu_topology", "cdu_redundancy", "row_count", "liquid_cooling_fraction"),
  "DRC-BUSWAY-VDROP": ("power_topology", "row_count", "rack_groups"),
  "DRC-PUE": ("fws_supply_c", "row_count", "aisle_width_m", "cdu_topology", "power_topology", "liquid_cooling_fraction", "tcs_header_dn_mm"),
  "DRC-HX-PINCH-MARGIN": ("fws_supply_c", "cdu_redundancy"),
  "DRC-PNR-": ("row_count", "aisle_width_m", "cdu_topology", "cdu_redundancy"),
  "RACK-TEMP": ("buffer_tank_m3", "fws_supply_c", "cdu_redundancy", "tcs_header_dn_mm"),
  "TCS-TEMP": ("buffer_tank_m3", "fws_supply_c", "cdu_redundancy", "tcs_header_dn_mm"),
  "TCS-OSC": ("pid_profile", "cdu_redundancy", "tcs_header_dn_mm"),
  "CDU-HUNTING": ("pid_profile", "cdu_redundancy", "tcs_header_dn_mm"),
  "STAGING": ("buffer_tank_m3", "fws_supply_c"),
  "ENERGY": ("buffer_tank_m3", "pid_profile"),
  "PDK-INDETERMINATE": ("fws_supply_c", "cdu_redundancy", "power_topology"),
}


def _is_finite_number(val: Any) -> bool:
  return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def evaluate_floor_patch(data: dict[str, Any]) -> dict[str, Any]:
  """Uniform floor loading under one specified load-spreading assumption. No wheel or punching check."""
  rule = "DRC-FLOOR-LOAD"
  target = data.get("id") or "floor"
  report = {"status": "indeterminate", "violations": [], "unresolved": [], "target": target}
  for field in ("mass_kg", "area_m2", "background_kpa", "limit_kpa"):
    x = data.get(field)
    if not _is_finite_number(x) or (x < 0 if field == "background_kpa" else x <= 0):
      report["unresolved"].append({"rule": rule, "target": target, "reason": "missing-or-invalid-floor-basis",
                                   "message": f"{target}: missing or invalid {field}."})
  if report["unresolved"]:
    return report
  weight = data["mass_kg"] * 9.80665 / 1000
  pressure = weight / data["area_m2"] + data["background_kpa"]
  margin = data["limit_kpa"] - pressure
  available = data["limit_kpa"] - data["background_kpa"]
  report.update(status="pass" if margin >= 0 else "fail", weight_kn=weight, pressure_kpa=pressure,
                margin_kpa=margin, required_area_m2=weight / available if available > 0 else None,
                input_digest=canonical_digest(data))
  if margin < 0:
    report["violations"].append({"rule": rule, "domain": "structural", "target": target,
                                 "message": f"{target}: distributed pressure {pressure:.9g} kPa exceeds {data['limit_kpa']} kPa."})
  return report


def row_floor_trial(design, assembly, roots):
  """Screen a full-envelope, no-background trial. The actual slab and load path remain unresolved."""
  from texsys.geometry import native_geometry_issues
  from texsys.locked_assets import locked_module
  from texsys.pdk import load_pdk_module
  from texsys.status import combine_statuses

  report = {"status": "indeterminate", "patches": {}, "missing_evidence": [
    "slab-load-combination-and-capacity", "operating-rack-mass-and-centre-of-gravity",
    "bearing-areas-and-load-spread", "wheel-loads-and-punching-resistance",
  ]}
  if issues := native_geometry_issues(design, ("placements",)):
    return {**report, "status": combine_statuses(i["status"] for i in issues), "issues": issues,
            "design_digest": canonical_digest(design), "reason": "untrusted-floor-geometry"}
  places = {p["id"]: p for p in design["placements"]}
  inventory = [("rack", r.get("placement_id")) for r in design["racks"]] + [("cdu", assembly["cdu_placement_id"])]
  if (len(places) != len(design["placements"]) or len({p for _, p in inventory}) != len(inventory)
      or any(places.get(p, {}).get("category") != role for role, p in inventory)):
    return {**report, "reason": "unbound-floor-load"}
  for role, pid in inventory:
    ref = design["pdk_refs"][role]
    module = load_pdk_module(locked_module(roots, ref))
    spec = module.specification
    field = "operating_mass_kg" if role == "cdu" else "mass_kg"
    box = spec.get("envelope_m")
    area = (box[0] * box[1] if isinstance(box, list) and len(box) == 3
            and all(_is_finite_number(x) and x > 0 for x in box) else None)
    data = {"id": pid, "area_m2": area, "mass_kg": spec.get(field), "background_kpa": 0.,
            "limit_kpa": design["site_conditions"].get("floor_load_kpa"), "mass_field": field,
            "family": ref, "digests": module.digests, "origin_m": places[pid]["origin_m"]}
    report["patches"][pid] = {"input": data, "result": evaluate_floor_patch(data)}
  report["scope"] = "uniform envelope footprint only, site figure used for comparison, background omitted"
  report["design_digest"] = canonical_digest(design)
  return report


def _parse_int_field(val: Any, name: str, *, minimum: int = 1) -> int:
  if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
    raise ValueError(f"{name} must be a finite integer, got {val!r}.")
  if isinstance(val, float) and not val.is_integer():
    raise ValueError(f"{name} must be an integer, got {val!r}.")
  iv = int(val)
  if iv < minimum:
    raise ValueError(f"{name} must be >= {minimum}, got {iv}.")
  return iv


def _parse_float_field(
  val: Any,
  name: str,
  *,
  minimum: float | None = None,
  maximum: float | None = None,
  strict_min: bool = False,
) -> float:
  if not _is_finite_number(val):
    raise ValueError(f"{name} must be a finite number, got {val!r}.")
  fv = float(val)
  if minimum is not None:
    if (strict_min and fv <= minimum) or (not strict_min and fv < minimum):
      op = ">" if strict_min else ">="
      raise ValueError(f"{name} must be {op} {minimum}, got {fv}.")
  if maximum is not None and fv > maximum:
    raise ValueError(f"{name} must be <= {maximum}, got {fv}.")
  return fv


def _normalize_intent(intent: AidcSynthesisIntent | dict[str, Any]) -> AidcSynthesisIntent:
  if isinstance(intent, AidcSynthesisIntent):
    return intent
  if isinstance(intent, dict):
    return parse_synthesis_intent(intent)
  raise ValueError(f"intent must be AidcSynthesisIntent or dict, got {type(intent).__name__}.")


def _resolve_liberties(
  intent: AidcSynthesisIntent,
  liberties: dict[str, LibertyTable] | None,
  repo_root: Path | None,
) -> tuple[dict[str, LibertyTable] | None, str | None, str]:
  """Resolve required Liberty PDK tables or return explicit indeterminate/error reason."""
  if liberties is not None:
    if not isinstance(liberties, dict):
      return None, "invalid-liberties-mapping", "error"
    missing = [
      role for role in REQUIRED_LIBERTY_ROLES
      if role not in liberties or not isinstance(liberties[role], LibertyTable)
    ]
    if missing:
      return None, f"missing-pdk-liberty:{','.join(missing)}", "indeterminate"
    return liberties, None, "pass"

  from texsys.project import ProjectError

  candidate_root = repo_root
  if candidate_root is None:
    return None, "missing-pdk-liberty:repo_root_unavailable", "indeterminate"

  try:
    loaded = load_official_pdk_liberties(
      candidate_root,
      overrides=dict(intent.pdk_overrides) if intent.pdk_overrides else None,
    )
  except (ProjectError, OSError, ValueError) as exc:
    return None, f"missing-pdk-liberty:{exc}", "indeterminate"

  missing = [
    role for role in REQUIRED_LIBERTY_ROLES
    if role not in loaded or not isinstance(loaded[role], LibertyTable)
  ]
  if missing:
    return None, f"missing-pdk-liberty:{','.join(missing)}", "indeterminate"
  return loaded, None, "pass"


def _parse_topology_spec(topology_spec: Any, intent: AidcSynthesisIntent) -> dict[str, Any]:
  """Validate and normalize either legacy 7-knob dicts or open-topology dicts."""
  if not isinstance(topology_spec, dict) or not topology_spec:
    raise ValueError("topology_spec must be a non-empty dict.")

  candidate_id = str(topology_spec.get("candidate_id") or "CAND-OPEN-0001").strip() or "CAND-OPEN-0001"
  row_count = _parse_int_field(topology_spec.get("row_count", intent.row_counts[0] if intent.row_counts else 2), "row_count", minimum=1)
  aisle_width_m = _parse_float_field(
    topology_spec.get("aisle_width_m", intent.aisle_widths_m[0] if intent.aisle_widths_m else 1.4),
    "aisle_width_m",
    minimum=0.0,
    strict_min=True,
  )

  cdu_redundancy = str(topology_spec.get("cdu_redundancy", "N+1")).strip()
  if cdu_redundancy not in VALID_CDU_REDUNDANCIES:
    raise ValueError(f"cdu_redundancy must be one of {VALID_CDU_REDUNDANCIES}, got {cdu_redundancy!r}.")

  default_cdu_topo = "in-row-distributed" if cdu_redundancy == "distributed" else (intent.cdu_topologies[0] if intent.cdu_topologies else "end-of-row")
  cdu_topology = str(topology_spec.get("cdu_topology", default_cdu_topo)).strip()
  if cdu_topology not in VALID_CDU_TOPOLOGIES:
    raise ValueError(f"cdu_topology must be one of {VALID_CDU_TOPOLOGIES}, got {cdu_topology!r}.")

  power_topology = str(topology_spec.get("power_topology", "radial")).strip()
  if power_topology not in VALID_POWER_TOPOLOGIES:
    raise ValueError(f"power_topology must be one of {VALID_POWER_TOPOLOGIES}, got {power_topology!r}.")

  tcs_header_dn_mm = _parse_int_field(
    topology_spec.get("tcs_header_dn_mm", intent.tcs_header_dn_mm[0] if intent.tcs_header_dn_mm else 200),
    "tcs_header_dn_mm",
    minimum=1,
  )
  buffer_tank_m3 = _parse_float_field(
    topology_spec.get("buffer_tank_m3", intent.buffer_tank_volumes_m3[0] if intent.buffer_tank_volumes_m3 else 35.0),
    "buffer_tank_m3",
    minimum=0.0,
    strict_min=False,
  )
  fws_supply_c = _parse_float_field(
    topology_spec.get("fws_supply_c", intent.fws_supply_temps_c[0] if intent.fws_supply_temps_c else 22.0),
    "fws_supply_c",
    minimum=0.0,
    strict_min=True,
  )
  pid_profile = str(topology_spec.get("pid_profile", intent.pid_profiles[0] if intent.pid_profiles else "balanced")).strip()
  if pid_profile not in VALID_PID_PROFILES:
    raise ValueError(f"pid_profile must be one of {VALID_PID_PROFILES}, got {pid_profile!r}.")

  raw_liq_frac = topology_spec.get("liquid_cooling_fraction", topology_spec.get("hybrid_cooling_ratio", intent.liquid_cooling_fraction))
  liquid_cooling_fraction = _parse_float_field(
    raw_liq_frac,
    "liquid_cooling_fraction",
    minimum=0.0,
    maximum=1.0,
  )
  has_liq_override = ("liquid_cooling_fraction" in topology_spec) or ("hybrid_cooling_ratio" in topology_spec)

  parsed_groups: list[dict[str, Any]] | None = None
  if "rack_groups" in topology_spec and topology_spec["rack_groups"] is not None:
    raw_groups = topology_spec["rack_groups"]
    if not isinstance(raw_groups, (list, tuple)) or not raw_groups:
      raise ValueError("rack_groups must be a non-empty list of group specifications.")
    parsed_groups = []
    for idx, grp in enumerate(raw_groups):
      if not isinstance(grp, dict):
        raise ValueError(f"rack_groups[{idx}] must be a dict.")
      gid = str(grp.get("group_id") or f"group-{idx + 1}").strip() or f"group-{idx + 1}"
      rc = _parse_int_field(grp.get("rack_count"), f"rack_groups[{idx}].rack_count", minimum=1)
      rp = _parse_float_field(grp.get("rack_power_kw"), f"rack_groups[{idx}].rack_power_kw", minimum=0.0, strict_min=True)
      if "liquid_cooling_fraction" in grp:
        gf = _parse_float_field(grp["liquid_cooling_fraction"], f"rack_groups[{idx}].liquid_cooling_fraction", minimum=0.0, maximum=1.0)
      elif grp.get("cooling_mode") == "air":
        gf = 0.0
      elif grp.get("cooling_mode") == "liquid":
        gf = 1.0
      else:
        gf = liquid_cooling_fraction
      gw = _parse_float_field(grp.get("rack_width_m", intent.rack_width_m), f"rack_groups[{idx}].rack_width_m", minimum=0.1, strict_min=False)
      gd = _parse_float_field(grp.get("rack_depth_m", intent.rack_depth_m), f"rack_groups[{idx}].rack_depth_m", minimum=0.1, strict_min=False)
      default_mass = intent.rack_mass_kg if gf > 0.0 else 750.0
      gm = _parse_float_field(grp.get("rack_mass_kg", default_mass), f"rack_groups[{idx}].rack_mass_kg", minimum=10.0, strict_min=False)
      gpod = _parse_int_field(grp.get("pod_size_racks", intent.pod_size_racks), f"rack_groups[{idx}].pod_size_racks", minimum=1)
      default_links = intent.links_per_rack_to_spine if gf > 0.0 else 4
      glinks = _parse_int_field(grp.get("links_per_rack_to_spine", default_links), f"rack_groups[{idx}].links_per_rack_to_spine", minimum=0)
      parsed_groups.append({
        "group_id": gid,
        "rack_count": rc,
        "rack_power_kw": rp,
        "liquid_cooling_fraction": gf,
        "cooling_mode": "liquid" if gf >= 0.999 else ("air" if gf <= 1e-6 else "hybrid"),
        "rack_width_m": gw,
        "rack_depth_m": gd,
        "rack_mass_kg": gm,
        "pod_size_racks": gpod,
        "links_per_rack_to_spine": glinks,
      })

  return {
    "candidate_id": candidate_id,
    "row_count": row_count,
    "aisle_width_m": aisle_width_m,
    "cdu_topology": cdu_topology,
    "cdu_redundancy": cdu_redundancy,
    "power_topology": power_topology,
    "tcs_header_dn_mm": tcs_header_dn_mm,
    "buffer_tank_m3": buffer_tank_m3,
    "fws_supply_c": fws_supply_c,
    "pid_profile": pid_profile,
    "liquid_cooling_fraction": liquid_cooling_fraction,
    "has_liq_override": has_liq_override,
    "rack_groups": parsed_groups,
  }


def _evaluate_fast_loop_core(
  intent: AidcSynthesisIntent,
  *,
  candidate_id: str,
  row_count: int,
  aisle_width_m: float,
  cdu_topology: str,
  tcs_header_dn_mm: int,
  buffer_tank_m3: float,
  fws_supply_c: float,
  pid_profile: str,
  liberties: dict[str, LibertyTable],
  pnr_cache: dict[tuple[Any, ...], PnrSolution] | None = None,
  cdu_redundancy: str = "N+1",
  power_topology: str = "radial",
  liquid_cooling_fraction: float | None = None,
  rack_groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
  """Stateless fast-loop core supporting both 7-knob grids and open topologies."""
  eff_liq_frac = intent.liquid_cooling_fraction if liquid_cooling_fraction is None else liquid_cooling_fraction
  is_open_topo = (
    cdu_redundancy != "N+1"
    or power_topology != "radial"
    or rack_groups is not None
    or abs(eff_liq_frac - intent.liquid_cooling_fraction) > 1e-9
  )

  if rack_groups is not None:
    eff_liquid_racks = sum(g["rack_count"] for g in rack_groups if g["liquid_cooling_fraction"] > 0.0)
    eff_air_racks = sum(g["rack_count"] for g in rack_groups if g["liquid_cooling_fraction"] == 0.0)
    total_racks = eff_liquid_racks + eff_air_racks
    total_it_kw = sum(g["rack_count"] * g["rack_power_kw"] for g in rack_groups)
    total_liquid_kw = sum(g["rack_count"] * g["rack_power_kw"] * g["liquid_cooling_fraction"] for g in rack_groups)
    total_air_kw = total_it_kw - total_liquid_kw
    total_rack_mass_kg = sum(g["rack_count"] * g["rack_mass_kg"] for g in rack_groups)
    eff_rack_width_m = max(g["rack_width_m"] for g in rack_groups)
    eff_rack_depth_m = max(g["rack_depth_m"] for g in rack_groups)
    eff_liq_frac = (total_liquid_kw / total_it_kw) if total_it_kw > 1e-9 else 0.0
  else:
    eff_liquid_racks = intent.liquid_rack_count
    eff_air_racks = intent.air_rack_count
    total_racks = eff_liquid_racks + eff_air_racks
    total_it_kw = intent.total_it_kw
    total_liquid_kw = intent.liquid_rack_count * intent.rack_power_kw * eff_liq_frac
    total_air_kw = total_it_kw - total_liquid_kw
    total_rack_mass_kg = intent.liquid_rack_count * intent.rack_mass_kg + intent.air_rack_count * 750.0
    eff_rack_width_m = intent.rack_width_m
    eff_rack_depth_m = intent.rack_depth_m

  racks_per_row = math.ceil(total_racks / row_count)

  # CDU sizing according to redundancy topology (N+1 / 2N / distributed)
  if total_liquid_kw <= 1e-9:
    cdu_active = 0
    cdu_total = 0
    cdu_running = 0
  else:
    cdu_active = max(2, math.ceil(total_liquid_kw / (0.85 * intent.cdu_rated_kw)))
    if cdu_redundancy == "2N":
      cdu_total = 2 * cdu_active
      cdu_running = cdu_total
    elif cdu_redundancy == "distributed":
      cdu_total = max(cdu_active + max(1, row_count // 2), row_count * max(1, math.ceil(cdu_active / row_count)))
      cdu_running = cdu_active
    else:
      cdu_total = cdu_active + 1  # N+1 redundancy
      cdu_running = cdu_active

  cdu_width_m = 0.9 if cdu_topology == "in-row-distributed" else 1.2

  pnr_sol: PnrSolution | None = None
  pnr_drc_violations: list[str] = []
  row_pitch_m = eff_rack_depth_m + aisle_width_m

  if intent.obstacles:
    cache_key: tuple[Any, ...] = (
      (row_count, aisle_width_m, cdu_topology, tcs_header_dn_mm)
      if not is_open_topo
      else (row_count, aisle_width_m, cdu_topology, tcs_header_dn_mm, cdu_total, eff_liquid_racks, eff_air_racks, eff_rack_width_m, eff_rack_depth_m)
    )
    if pnr_cache is not None and cache_key in pnr_cache:
      pnr_sol = pnr_cache[cache_key]
    else:
      pnr_sol = place_and_route_hall(
        hall_length_m=intent.max_length_m,
        hall_width_m=intent.max_width_m,
        liquid_rack_count=eff_liquid_racks,
        air_rack_count=eff_air_racks,
        rack_width_m=eff_rack_width_m,
        rack_depth_m=eff_rack_depth_m,
        row_count=row_count,
        aisle_width_m=aisle_width_m,
        cdu_total=cdu_total,
        cdu_topology=cdu_topology,
        cdu_width_m=cdu_width_m,
        tcs_header_dn_mm=tcs_header_dn_mm,
        obstacles=intent.obstacles,
        enable_astar_routing=True,
      )
      if pnr_cache is not None:
        pnr_cache[cache_key] = pnr_sol
    hall_length_m = pnr_sol.used_length_m
    hall_width_m = pnr_sol.used_width_m
    row_len_m = max(1.0, hall_length_m - 2.8)
    cdu_zone_len_m = 3.0 if cdu_topology == "end-of-row" else 0.0
    pnr_drc_violations = list(pnr_sol.drc_violations)
    rack_coords = [
      (u.row_index, idx, u.cx, u.cy)
      for idx, u in enumerate(pnr_sol.liquid_racks)
    ]
  else:
    if cdu_topology == "in-row-distributed":
      cdus_per_row = math.ceil(cdu_total / row_count) if cdu_total > 0 else 0
      row_len_m = racks_per_row * eff_rack_width_m + cdus_per_row * (cdu_width_m + 0.3)
      cdu_zone_len_m = 0.0
    else:
      cdus_per_row = 0
      row_len_m = racks_per_row * eff_rack_width_m
      cdu_zone_len_m = 3.2 if cdu_total > 0 else 0.0

    hall_length_m = round(row_len_m + cdu_zone_len_m + 3.6, 3)
    hall_width_m = round(row_count * row_pitch_m + 3.0, 3)
    racks_placed = 0
    rack_coords = []
    cdu_slot_stride = max(1, racks_per_row // max(1, cdus_per_row)) if cdus_per_row > 0 else racks_per_row + 1
    target_coords_count = total_racks if rack_groups is not None else intent.liquid_rack_count

    for r_idx in range(row_count):
      y_m = 1.5 + r_idx * row_pitch_m + 0.5 * eff_rack_depth_m
      x_cursor = 1.8
      for c_idx in range(racks_per_row):
        if racks_placed >= target_coords_count:
          break
        if cdus_per_row > 0 and c_idx > 0 and c_idx % cdu_slot_stride == 0:
          x_cursor += cdu_width_m + 0.3
        rack_coords.append((r_idx, c_idx, x_cursor + 0.5 * eff_rack_width_m, y_m))
        x_cursor += eff_rack_width_m
        racks_placed += 1

  # 2N CDU hall gallery adds modest mechanical width/footprint when end-of-row
  cdu_extra_footprint_m2 = (
    round(max(0, cdu_total - (cdu_active + 1)) * 2.1, 2)
    if cdu_redundancy != "N+1"
    else 0.0
  )
  tank_footprint_m2 = round(max(4.0, buffer_tank_m3 * 0.42), 3)
  footprint_m2 = round(hall_length_m * hall_width_m + tank_footprint_m2 + cdu_extra_footprint_m2, 2)

  # Distributed floor load
  total_mass_kg = total_rack_mass_kg + cdu_total * 950.0
  bay_area_m2 = max(1.0, row_len_m * (row_count * row_pitch_m))
  floor = evaluate_floor_patch({"id": "rack-bay", "area_m2": bay_area_m2, "mass_kg": total_mass_kg,
                                "background_kpa": 1.8, "limit_kpa": intent.max_floor_load_kpa})
  if floor["unresolved"]:
    raise ValueError(floor["unresolved"][0]["message"])
  floor_load_kpa = floor["pressure_kpa"]

  # 2. High-Speed Interconnect Timing & Copper->Optical Cliff
  copper_links = 0
  optical_links = 0
  max_link_m = 0.0
  total_link_m = 0.0
  row_kw_totals = [0.0] * row_count

  if rack_groups is not None:
    expanded_slots: list[dict[str, Any]] = []
    for g in rack_groups:
      for _ in range(g["rack_count"]):
        expanded_slots.append(g)
    # Match placed coordinates to expanded slots (if obstacles left some unplaced, map prefix)
    mapped_pairs = list(zip(rack_coords, expanded_slots[: len(rack_coords)], strict=False))
    # Compute row power across all slots
    for slot_idx, g in enumerate(expanded_slots):
      row_kw_totals[slot_idx % row_count] += g["rack_power_kw"]

    # Group slots by group_id for pod switching
    by_group: dict[str, list[tuple[tuple[int, int, float, float], dict[str, Any]]]] = {}
    for coord, grp in mapped_pairs:
      by_group.setdefault(grp["group_id"], []).append((coord, grp))

    for items in by_group.values():
      pod_sz = items[0][1]["pod_size_racks"]
      links_per_rack = items[0][1]["links_per_rack_to_spine"]
      if links_per_rack <= 0:
        continue
      for pod_start in range(0, len(items), pod_sz):
        pod = items[pod_start : pod_start + pod_sz]
        cx = sum(c[2] for c, _ in pod) / len(pod)
        cy = sum(c[3] for c, _ in pod) / len(pod)
        for (_, _, rx, ry), _ in pod:
          run_m = abs(rx - cx) + abs(ry - cy) + intent.tray_vertical_drop_m
          max_link_m = max(max_link_m, run_m)
          total_link_m += run_m * links_per_rack
          if run_m <= intent.copper_max_reach_m + 1e-6:
            copper_links += links_per_rack
          else:
            optical_links += links_per_rack
  else:
    for r_i in range(row_count):
      row_kw_totals[r_i] = total_it_kw / row_count
    for pod_start in range(0, len(rack_coords), intent.pod_size_racks):
      pod = rack_coords[pod_start : pod_start + intent.pod_size_racks]
      cx = sum(p[2] for p in pod) / len(pod)
      cy = sum(p[3] for p in pod) / len(pod)
      for _, _, rx, ry in pod:
        run_m = abs(rx - cx) + abs(ry - cy) + intent.tray_vertical_drop_m
        max_link_m = max(max_link_m, run_m)
        total_link_m += run_m * intent.links_per_rack_to_spine
        if run_m <= intent.copper_max_reach_m + 1e-6:
          copper_links += intent.links_per_rack_to_spine
        else:
          optical_links += intent.links_per_rack_to_spine

  total_links = max(1, copper_links + optical_links)
  copper_ratio = copper_links / total_links
  interconnect_capex_usd = copper_links * intent.copper_link_cost_usd + optical_links * intent.optical_link_cost_usd
  interconnect_power_kw = (copper_links * intent.copper_link_power_w + optical_links * intent.optical_link_power_w) / 1000.0

  # 3. TCS Liquid Cooling Pipe PEX Extraction
  if cdu_total == 0:
    tcs_header_len_m = 0.0
    bend_count = 0
  elif pnr_sol is not None and pnr_sol.tcs_total_length_m > 0.0:
    tcs_header_len_m = pnr_sol.tcs_total_length_m
    bend_count = pnr_sol.tcs_total_bends
  elif cdu_topology == "end-of-row":
    tcs_header_len_m = 2.0 * (hall_width_m + row_count * (row_len_m + cdu_zone_len_m))
    bend_count = 6 + 4 * row_count
  else:
    dist_factor = 0.90 if cdu_redundancy == "distributed" else 1.0
    tcs_header_len_m = 2.0 * (0.55 * hall_width_m + row_count * (row_len_m * 0.62)) * dist_factor
    bend_count = 4 + 2 * row_count

  if total_liquid_kw <= 1e-9 or eff_liquid_racks == 0:
    total_tcs_flow_kg_s = 0.0
    rack_coldplate_dp_kpa = 0.0
  elif "rack" in liberties:
    groups = rack_groups or [{"rack_count": eff_liquid_racks, "rack_power_kw": intent.rack_power_kw,
                              "liquid_cooling_fraction": eff_liq_frac}]
    total_tcs_flow_kg_s = rack_coldplate_dp_kpa = 0.0
    for group in groups:
      if group["liquid_cooling_fraction"] <= 0:
        continue
      point = liberties["rack"].invert_increasing_output(
        "load_fraction", "total_power_kw", group["rack_power_kw"], {"tcs_supply_c": intent.tcs_supply_setpoint_c},
      )
      if point["status"] == "indeterminate":
        return {"candidate_id": candidate_id, "status": "indeterminate", "reason": f"rack-liberty:{point['reason']}"}
      flow = point["outputs"]["required_flow_lpm"]["value"]
      total_tcs_flow_kg_s += flow * group["rack_count"] / 60.0 * (WATER_RHO_KG_M3 / 1000.0)
      rack_coldplate_dp_kpa = max(rack_coldplate_dp_kpa, point["outputs"]["rack_dp_kpa"]["value"])
  else:
    total_tcs_flow_kg_s = total_liquid_kw / (PG25_CP_KJ_KG_K * 10.0)
    rack_coldplate_dp_kpa = 68.0

  per_branch_flow_kg_s = total_tcs_flow_kg_s / max(1, row_count)
  header_dp_kpa, _ = _darcy_pressure_drop_kpa(
    per_branch_flow_kg_s, tcs_header_len_m / max(1, row_count), tcs_header_dn_mm, bend_count,
  )
  _, full_tcs_holdup_m3 = _darcy_pressure_drop_kpa(per_branch_flow_kg_s, tcs_header_len_m, tcs_header_dn_mm, 0)

  if cdu_running > 0:
    cdu_load_frac = total_liquid_kw / (cdu_running * intent.cdu_rated_kw)
  else:
    cdu_load_frac = 0.2
  cdu_ev = liberties["cdu"].evaluate({"load_fraction": cdu_load_frac, "fws_supply_c": fws_supply_c})
  if cdu_ev.status == "indeterminate":
    return {
      "candidate_id": candidate_id,
      "status": "indeterminate",
      "reason": f"cdu-liberty:{cdu_ev.reason}",
    }
  if cdu_running > 0 and (issue := pump_basis_issue(liberties["cdu"], cdu_ev)):
    return {"candidate_id": candidate_id, "status": "indeterminate", "reason": issue, "point": cdu_ev.as_dict()}
  cdu_internal_dp_kpa = cdu_ev.value("internal_dp_kpa") if cdu_running > 0 else 0.0
  cdu_base_pump_kw = (cdu_ev.value("pump_power_kw") * cdu_running) if cdu_running > 0 else 0.0
  cdu_approach_k = cdu_ev.value("approach_k")

  tcs_total_dp_kpa = round(header_dp_kpa + rack_coldplate_dp_kpa + cdu_internal_dp_kpa, 2)
  extra_pump_kw = (total_tcs_flow_kg_s / WATER_RHO_KG_M3) * header_dp_kpa / 0.72
  total_cdu_pump_kw = cdu_base_pump_kw + extra_pump_kw
  pex_extra_r = header_dp_kpa / max(1.0, total_tcs_flow_kg_s * total_tcs_flow_kg_s)

  # 4. Electrical Busway PEX Extraction (supports radial / ring / 2N-busway)
  power_factors = {
    "radial": (1.0, 1.0, 1.0, 0.78, 0.0),
    "ring": (1.35, 0.65, 0.75, 0.72, total_it_kw * 95.0),
    "2N-busway": (1.90, 0.55, 0.65, 0.45, total_it_kw * 220.0),
  }
  busway_len_factor, vdrop_factor, loss_factor, ups_load_frac, power_capex_addon_usd = power_factors[power_topology]

  base_busway_len_m = (
    pnr_sol.busway_total_length_m
    if (pnr_sol is not None and pnr_sol.busway_total_length_m > 0.0)
    else round(row_count * (row_len_m + 4.5), 2)
  )
  busway_len_m = round(base_busway_len_m * busway_len_factor, 2)
  busway_r_ohm = 0.000022 * (row_len_m + 4.5)
  peak_row_kw = max(row_kw_totals) if row_kw_totals else (total_it_kw / row_count)
  peak_row_current_a = (peak_row_kw * 1000.0) / (math.sqrt(3.0) * intent.voltage_v * intent.power_factor)
  busway_vdrop_v = math.sqrt(3.0) * peak_row_current_a * busway_r_ohm * 0.55 * vdrop_factor
  busway_vdrop_pct = round(100.0 * busway_vdrop_v / intent.voltage_v, 3)

  total_busway_loss_w = 0.0
  for rkw in row_kw_totals:
    rcurr = (rkw * 1000.0) / (math.sqrt(3.0) * intent.voltage_v * intent.power_factor)
    total_busway_loss_w += 3.0 * (rcurr ** 2) * busway_r_ohm * 0.40 * loss_factor
  busway_loss_kw = round(total_busway_loss_w / 1000.0, 2)

  # 5. Chiller + UPS PDK Liberty (.lib) Evaluation & PUE
  effective_it_kw = total_it_kw + interconnect_power_kw
  ups_ev = liberties["ups"].evaluate({"load_fraction": ups_load_frac})
  if ups_ev.status == "indeterminate":
    return {"candidate_id": candidate_id, "status": "indeterminate", "reason": f"ups-liberty:{ups_ev.reason}"}
  ups_eff = ups_ev.value("efficiency")
  ups_loss_kw = effective_it_kw * (1.0 / ups_eff - 1.0)

  total_heat_kw = effective_it_kw + ups_loss_kw + busway_loss_kw + total_cdu_pump_kw
  chiller_active = max(2, math.ceil(total_heat_kw / (0.85 * intent.chiller_unit_kw)))
  chiller_total = chiller_active + 1
  chiller_plr = min(1.0, max(0.25, total_heat_kw / (chiller_active * intent.chiller_unit_kw)))
  ch_chw_query = min(fws_supply_c, liberties["chiller"].axes[2].maximum)
  ch_ev = liberties["chiller"].evaluate({
    "load_fraction": chiller_plr,
    "wet_bulb_c": intent.wet_bulb_c,
    "chw_supply_c": ch_chw_query,
  })
  if ch_ev.status == "indeterminate":
    return {"candidate_id": candidate_id, "status": "indeterminate", "reason": f"chiller-liberty:{ch_ev.reason}"}
  warm_water_cop_bonus = 1.0 + 0.045 * max(0.0, fws_supply_c - 18.0)
  chiller_cop = round(ch_ev.value("cop") * warm_water_cop_bonus, 3)
  chiller_power_kw = total_heat_kw / chiller_cop
  air_fan_kw = total_air_kw * 0.095
  tower_pump_aux_kw = total_heat_kw * 0.032

  total_facility_kw = (
    effective_it_kw + ups_loss_kw + busway_loss_kw + total_cdu_pump_kw
    + chiller_power_kw + air_fan_kw + tower_pump_aux_kw
  )
  pue = round(total_facility_kw / effective_it_kw, 4)

  # 5b. Fast-loop ROM thermal ride-through inertia
  tcs_base_m3 = max(2.5, eff_liquid_racks * 0.045)
  total_water_kj_k = WATER_RHO_KG_M3 * 4.18 * (buffer_tank_m3 + full_tcs_holdup_m3 * 1.65 + tcs_base_m3)
  avail_dt_k = max(0.0, intent.max_tcs_supply_c - (fws_supply_c + cdu_approach_k))
  rom_ride_through_s = round((total_water_kj_k * avail_dt_k) / max(1.0, total_liquid_kw), 2)

  # 6. CAPEX Model (MUSD)
  pipe_cost_per_m = {150: 320.0, 200: 470.0, 250: 680.0}.get(tcs_header_dn_mm, 500.0)
  capex_usd = (
    cdu_total * 145_000.0
    + chiller_total * 420_000.0
    + buffer_tank_m3 * 4_800.0
    + tcs_header_len_m * pipe_cost_per_m
    + busway_len_m * 1_150.0
    + power_capex_addon_usd
    + interconnect_capex_usd
    + footprint_m2 * 2_800.0
  )
  capex_musd = round(capex_usd / 1_000_000.0, 4)
  annual_elec_musd = round((total_facility_kw * 8760.0 * 0.085) / 1_000_000.0, 4)

  # 7. Hard Static DRC Gate + structured constraint margin list
  drc_violations: list[str] = list(pnr_drc_violations)
  if hall_length_m > intent.max_length_m + 1e-6:
    drc_violations.append(f"hall-length:{hall_length_m}m>{intent.max_length_m}m")
  if hall_width_m > intent.max_width_m + 1e-6:
    drc_violations.append(f"hall-width:{hall_width_m}m>{intent.max_width_m}m")
  if floor["violations"]:
    drc_violations.append(f"floor-load:{floor_load_kpa}kPa>{intent.max_floor_load_kpa}kPa")
  if tcs_total_dp_kpa > intent.max_tcs_dp_kpa + 1e-6:
    drc_violations.append(f"tcs-dp:{tcs_total_dp_kpa}kPa>{intent.max_tcs_dp_kpa}kPa")
  if busway_vdrop_pct > intent.max_busway_vdrop_pct + 1e-6:
    drc_violations.append(f"busway-vdrop:{busway_vdrop_pct}%>{intent.max_busway_vdrop_pct}%")
  if pue > intent.max_pue + 1e-6:
    drc_violations.append(f"pue:{pue}>{intent.max_pue}")
  if fws_supply_c + cdu_approach_k >= intent.tcs_supply_setpoint_c - 0.5:
    drc_violations.append(
      f"hx-pinch-margin:{fws_supply_c}+{cdu_approach_k:.2f}C>={intent.tcs_supply_setpoint_c - 0.5}C"
    )

  margins: list[dict[str, Any]] = [
    {"constraint_id": "DRC-HALL-LENGTH", "domain": "spatial", "observed": hall_length_m, "limit": intent.max_length_m, "kind": "upper", "unit": "m"},
    {"constraint_id": "DRC-HALL-WIDTH", "domain": "spatial", "observed": hall_width_m, "limit": intent.max_width_m, "kind": "upper", "unit": "m"},
    {"constraint_id": "DRC-FLOOR-LOAD", "domain": "structural", "observed": floor_load_kpa, "limit": intent.max_floor_load_kpa, "kind": "upper", "unit": "kPa"},
    {"constraint_id": "DRC-TCS-DP", "domain": "hydraulic", "observed": tcs_total_dp_kpa, "limit": intent.max_tcs_dp_kpa, "kind": "upper", "unit": "kPa"},
    {"constraint_id": "DRC-BUSWAY-VDROP", "domain": "electrical", "observed": busway_vdrop_pct, "limit": intent.max_busway_vdrop_pct, "kind": "upper", "unit": "%"},
    {"constraint_id": "DRC-PUE", "domain": "thermal-ppa", "observed": pue, "limit": intent.max_pue, "kind": "upper", "unit": "ratio"},
    {
      "constraint_id": "DRC-HX-PINCH-MARGIN",
      "domain": "thermal",
      "observed": round(fws_supply_c + cdu_approach_k, 3),
      "limit": round(intent.tcs_supply_setpoint_c - 0.5, 3),
      "kind": "upper",
      "unit": "C",
    },
  ]
  if pnr_sol is not None:
    placed_racks = pnr_sol.liquid_racks_placed + pnr_sol.air_racks_placed
    if placed_racks < total_racks:
      margins.append({
        "constraint_id": "DRC-PNR-RACK-PLACEMENT",
        "domain": "spatial-pnr",
        "observed": placed_racks,
        "limit": max(1, total_racks),
        "kind": "lower",
        "unit": "racks",
      })
    if pnr_sol.cdus_placed < cdu_total:
      margins.append({
        "constraint_id": "DRC-PNR-CDU-PLACEMENT",
        "domain": "spatial-pnr",
        "observed": pnr_sol.cdus_placed,
        "limit": max(1, cdu_total),
        "kind": "lower",
        "unit": "cdus",
      })
    collisions = pnr_sol.obstacle_collision_count + pnr_sol.unit_collision_count
    if collisions > 0:
      margins.append({
        "constraint_id": "DRC-PNR-COLLISION",
        "domain": "spatial-pnr",
        "observed": collisions + 1,
        "limit": 1,
        "kind": "upper",
        "unit": "collisions",
      })

  params_dict: dict[str, Any] = {
    "row_count": row_count,
    "racks_per_row": racks_per_row,
    "aisle_width_m": aisle_width_m,
    "cdu_topology": cdu_topology,
    "tcs_header_dn_mm": tcs_header_dn_mm,
    "buffer_tank_m3": buffer_tank_m3,
    "fws_supply_c": fws_supply_c,
    "pid_profile": pid_profile,
    "cdu_total": cdu_total,
    "chiller_total": chiller_total,
  }
  if is_open_topo:
    params_dict.update({
      "cdu_redundancy": cdu_redundancy,
      "power_topology": power_topology,
      "liquid_cooling_fraction": round(eff_liq_frac, 4),
      "total_it_kw": round(total_it_kw, 2),
      "total_liquid_kw": round(total_liquid_kw, 2),
      "total_air_kw": round(total_air_kw, 2),
      "liquid_rack_count": eff_liquid_racks,
      "air_rack_count": eff_air_racks,
      "rack_groups": rack_groups,
    })

  return {
    "candidate_id": candidate_id,
    "status": "fail" if drc_violations else "pass",
    "drc_violations": drc_violations,
    "params": params_dict,
    "ppa": {
      "capex_musd": capex_musd,
      "pue": pue,
      "footprint_m2": footprint_m2,
      "rom_ride_through_s": rom_ride_through_s,
      "annual_elec_musd": annual_elec_musd,
      "total_facility_kw": round(total_facility_kw, 2),
      "effective_it_kw": round(effective_it_kw, 2),
      "chiller_cop": chiller_cop,
    },
    "geometry": {
      "hall_length_m": hall_length_m,
      "hall_width_m": hall_width_m,
      "floor_load_kpa": round(floor_load_kpa, 3),
      "floor_screen": floor,
      "rack_count_placed": len(rack_coords),
      "obstacle_count": len(intent.obstacles),
      "obstacle_collisions": pnr_sol.obstacle_collision_count if pnr_sol is not None else 0,
      "unit_collisions": pnr_sol.unit_collision_count if pnr_sol is not None else 0,
    },
    "interconnect": {
      "copper_links": copper_links,
      "optical_links": optical_links,
      "copper_ratio": round(copper_ratio, 4),
      "max_link_m": round(max_link_m, 3),
      "interconnect_capex_musd": round(interconnect_capex_usd / 1_000_000.0, 4),
      "interconnect_power_kw": round(interconnect_power_kw, 2),
    },
    "pex": {
      "tcs_header_len_m": round(tcs_header_len_m, 2),
      "tcs_bend_count": bend_count,
      "tcs_header_dp_kpa": round(header_dp_kpa, 2),
      "tcs_total_dp_kpa": tcs_total_dp_kpa,
      "pex_tcs_holdup_volume_m3": round(full_tcs_holdup_m3, 3),
      "pex_fws_holdup_volume_m3": round(full_tcs_holdup_m3 * 0.65, 3),
      "pex_manifold_extra_resistance": round(pex_extra_r, 6),
      "busway_len_m": busway_len_m,
      "busway_vdrop_pct": busway_vdrop_pct,
      "busway_loss_kw": busway_loss_kw,
    },
    "_fast_margins": margins,
  }


def evaluate_fast_loop_candidate(
  intent: AidcSynthesisIntent,
  *,
  candidate_id: str,
  row_count: int,
  aisle_width_m: float,
  cdu_topology: str,
  tcs_header_dn_mm: int,
  buffer_tank_m3: float,
  fws_supply_c: float,
  pid_profile: str,
  liberties: dict[str, LibertyTable],
  pnr_cache: dict[tuple[int, float, str, int], PnrSolution] | None = None,
) -> dict[str, Any]:
  """Run fast-loop coupled floorplan + interconnect timing + PEX + Liberty PPA evaluation."""
  res = _evaluate_fast_loop_core(
    intent,
    candidate_id=candidate_id,
    row_count=row_count,
    aisle_width_m=aisle_width_m,
    cdu_topology=cdu_topology,
    tcs_header_dn_mm=tcs_header_dn_mm,
    buffer_tank_m3=buffer_tank_m3,
    fws_supply_c=fws_supply_c,
    pid_profile=pid_profile,
    liberties=liberties,
    pnr_cache=pnr_cache,
  )
  res.pop("_fast_margins", None)
  return res


def extract_pareto_frontier(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Return the exact non-dominated 4D Pareto frontier:
  minimize (capex_musd, pue, footprint_m2) and maximize rom_ride_through_s.
  """
  feasible = [c for c in candidates if c["status"] == "pass"]
  frontier: list[dict[str, Any]] = []
  for a in feasible:
    pa = a["ppa"]
    dominated = False
    for b in feasible:
      if a["candidate_id"] == b["candidate_id"]:
        continue
      pb = b["ppa"]
      if (
        pb["capex_musd"] <= pa["capex_musd"] + 1e-9
        and pb["pue"] <= pa["pue"] + 1e-9
        and pb["footprint_m2"] <= pa["footprint_m2"] + 1e-9
        and pb["rom_ride_through_s"] >= pa["rom_ride_through_s"] - 1e-9
        and (
          pb["capex_musd"] < pa["capex_musd"] - 1e-9
          or pb["pue"] < pa["pue"] - 1e-9
          or pb["footprint_m2"] < pa["footprint_m2"] - 1e-9
          or pb["rom_ride_through_s"] > pa["rom_ride_through_s"] + 1e-9
        )
      ):
        dominated = True
        break
    if not dominated:
      frontier.append(a)
  return sorted(frontier, key=lambda item: (item["ppa"]["pue"], item["ppa"]["capex_musd"], -item["ppa"]["rom_ride_through_s"]))


def _select_top_k_diverse(frontier: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
  if len(frontier) <= top_k:
    return list(frontier)
  chosen_ids: list[str] = []
  by_id = {c["candidate_id"]: c for c in frontier}

  # Anchor extreme corners first: min CAPEX, min PUE, min Footprint, max ROM Ride-Through.
  for key, maximize in (("capex_musd", False), ("pue", False), ("footprint_m2", False), ("rom_ride_through_s", True)):
    best = (max if maximize else min)(frontier, key=lambda c: c["ppa"][key])
    if best["candidate_id"] not in chosen_ids:
      chosen_ids.append(best["candidate_id"])

  # Fill remaining slots by normalized 4D Utopia distance (ensuring balanced resilient candidates are covered).
  mins = {k: min(c["ppa"][k] for c in frontier) for k in ("capex_musd", "pue", "footprint_m2", "rom_ride_through_s")}
  maxs = {k: max(c["ppa"][k] for c in frontier) for k in ("capex_musd", "pue", "footprint_m2", "rom_ride_through_s")}
  spans = {k: max(1e-9, maxs[k] - mins[k]) for k in mins}

  def _utopia_dist(c: dict[str, Any]) -> float:
    return math.sqrt(
      ((c["ppa"]["capex_musd"] - mins["capex_musd"]) / spans["capex_musd"]) ** 2
      + ((c["ppa"]["pue"] - mins["pue"]) / spans["pue"]) ** 2
      + ((c["ppa"]["footprint_m2"] - mins["footprint_m2"]) / spans["footprint_m2"]) ** 2
      + ((maxs["rom_ride_through_s"] - c["ppa"]["rom_ride_through_s"]) / spans["rom_ride_through_s"]) ** 2
    )

  for c in sorted(frontier, key=_utopia_dist):
    if len(chosen_ids) >= top_k:
      break
    if c["candidate_id"] not in chosen_ids:
      chosen_ids.append(c["candidate_id"])

  return [by_id[cid] for cid in chosen_ids]


def candidate_to_plant_config(
  intent: AidcSynthesisIntent,
  candidate: dict[str, Any],
  liberties: dict[str, LibertyTable],
  *,
  fmu_path: Path | None = None,
) -> AidcPlantConfig:
  """Materialize a fast-loop Pareto candidate into a PEX-annotated slow-loop dynamic plant."""
  params = candidate["params"]
  pex = candidate["pex"]
  pid = _pid_for_profile(params["pid_profile"])
  cdu_count = int(params["cdu_total"])
  cdus = tuple(
    CduGreyBoxSpec(
      cdu_id=f"CDU-{i + 1}",
      rated_kw=intent.cdu_rated_kw,
      rated_flow_kg_s=intent.cdu_rated_kw / (PG25_CP_KJ_KG_K * 10.0),
      pid=pid,
      setpoint_offset_c=(-0.35 if (params["pid_profile"] == "aggressive" and i % 2 == 0) else (0.35 if params["pid_profile"] == "aggressive" else 0.0)),
      fmu_path=(fmu_path if i == 0 else None),
    )
    for i in range(cdu_count)
  )
  ch_total = int(params["chiller_total"])
  design_liquid_kw = float(params.get("total_liquid_kw", intent.total_liquid_kw))
  eff_liquid_racks = int(params.get("liquid_rack_count", intent.liquid_rack_count))
  return AidcPlantConfig(
    name=f"{intent.project_name}/{candidate['candidate_id']}",
    design_it_liquid_kw=design_liquid_kw,
    tcs_supply_setpoint_c=intent.tcs_supply_setpoint_c,
    fws_supply_setpoint_c=float(params["fws_supply_c"]),
    max_tcs_supply_c=intent.max_tcs_supply_c,
    max_rack_c=intent.max_rack_c,
    rack_thermal_capacity_kj_k=max(10000.0, eff_liquid_racks * 260.0),
    tcs_base_volume_m3=max(2.5, eff_liquid_racks * 0.045),
    pex_tcs_holdup_volume_m3=float(pex["pex_tcs_holdup_volume_m3"]),
    buffer_tank_volume_m3=float(params["buffer_tank_m3"]),
    pex_fws_holdup_volume_m3=float(pex["pex_fws_holdup_volume_m3"]),
    manifold_resistance_kpa_per_kg2_s2=0.014,
    pex_manifold_extra_resistance_kpa_per_kg2_s2=float(pex["pex_manifold_extra_resistance"]),
    chiller_unit_kw=intent.chiller_unit_kw,
    chiller_count=ch_total,
    chiller_staging=StagingConfig(total_units=ch_total, min_active=1),
    cdus=cdus,
    wet_bulb_c=intent.wet_bulb_c,
    chiller_liberty=liberties["chiller"],
    cdu_liberty=liberties["cdu"],
  )


def _build_slow_loop_margins(
  slow_matrix: dict[str, Any],
  scenarios: tuple[DynamicScenario, ...],
) -> list[dict[str, Any]]:
  """Convert slow-loop dynamic co-simulation metrics into uniform constraint margins."""
  sc_by_name = {sc.name: sc for sc in scenarios}
  margins: list[dict[str, Any]] = []
  for sc_res in slow_matrix.get("scenarios", []):
    name = str(sc_res.get("scenario") or "unknown")
    sc = sc_by_name.get(name)
    sc_key = name.upper()
    tl = sc_res.get("thermal_limits") or {}
    cs = sc_res.get("control_stability") or {}
    ec = sc_res.get("energy_conservation") or {}
    if "peak_rack_c" in tl and "max_rack_c" in tl:
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-RACK-TEMP",
        "domain": "thermal-dynamic",
        "observed": tl["peak_rack_c"],
        "limit": tl["max_rack_c"],
        "kind": "upper",
        "unit": "C",
      })
    if "peak_tcs_supply_c" in tl and "max_tcs_supply_c" in tl:
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-TCS-TEMP",
        "domain": "thermal-dynamic",
        "observed": tl["peak_tcs_supply_c"],
        "limit": tl["max_tcs_supply_c"],
        "kind": "upper",
        "unit": "C",
      })
    tcs_osc = cs.get("tcs_temperature_oscillation") or {}
    if "tail_peak_to_peak" in tcs_osc and sc is not None:
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-TCS-OSC",
        "domain": "controls",
        "observed": tcs_osc["tail_peak_to_peak"],
        "limit": sc.max_tcs_tail_p2p_c,
        "kind": "upper",
        "unit": "K",
      })
    per_cdu_osc = cs.get("per_cdu_flow_oscillation") or {}
    if per_cdu_osc and sc is not None:
      max_p2p = max(float(v.get("tail_peak_to_peak", 0.0)) for v in per_cdu_osc.values())
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-CDU-HUNTING",
        "domain": "controls",
        "observed": round(max_p2p, 4),
        "limit": sc.max_cdu_flow_spread_p2p_kg_s,
        "kind": "upper",
        "unit": "kg/s",
      })
    if "staging_transitions" in cs and sc is not None:
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-STAGING",
        "domain": "controls",
        "observed": cs["staging_transitions"],
        "limit": sc.max_staging_transitions,
        "kind": "upper",
        "unit": "count",
      })
    if "relative_error_pct" in ec:
      margins.append({
        "constraint_id": f"SLOW-{sc_key}-ENERGY",
        "domain": "conservation",
        "observed": ec["relative_error_pct"],
        "limit": 0.5,
        "kind": "upper",
        "unit": "%",
      })
  return margins


def _coupled_vars_for_rule(rule_id: str) -> tuple[str, ...]:
  if rule_id in _COUPLED_VAR_MAP:
    return _COUPLED_VAR_MAP[rule_id]
  for key, vars_tuple in _COUPLED_VAR_MAP.items():
    if key in rule_id or rule_id.startswith(key):
      return vars_tuple
  return ()


def _relaxation_hint_for_margin(
  m: dict[str, Any],
  params: dict[str, Any],
  interconnect: dict[str, Any],
) -> str:
  cid = m["constraint_id"]
  obs, lim, unit = m["observed"], m["limit"], m["unit"]
  if cid == "DRC-HALL-LENGTH":
    return (
      f"Hall length {obs} {unit} > {lim} {unit}: increase row_count (currently {params.get('row_count')}) "
      f"or switch cdu_topology to 'in-row-distributed'."
    )
  if cid == "DRC-HALL-WIDTH":
    return (
      f"Hall width {obs} {unit} > {lim} {unit}: reduce row_count (currently {params.get('row_count')}) "
      f"or tighten aisle_width_m (currently {params.get('aisle_width_m')} m)."
    )
  if cid == "DRC-FLOOR-LOAD":
    return (
      f"Floor load {obs} {unit} > {lim} {unit}: verify the tributary area, support reactions and slab rating."
    )
  if cid == "DRC-TCS-DP":
    return (
      f"TCS pressure drop {obs} {unit} > {lim} {unit}: increase tcs_header_dn_mm (currently {params.get('tcs_header_dn_mm')}) "
      f"or use distributed CDU topology."
    )
  if cid == "DRC-BUSWAY-VDROP":
    return (
      f"Busway voltage drop {obs} {unit} > {lim} {unit}: switch power_topology from "
      f"{params.get('power_topology', 'radial')!r} to 'ring' or '2N-busway', or increase row_count."
    )
  if cid == "DRC-PUE":
    optical_links = int(interconnect.get("optical_links", 0))
    cliff_note = (
      f" Copper->optical cliff active ({optical_links} optical links, copper_ratio={interconnect.get('copper_ratio')}): "
      f"adjust row_count/aisle_width_m/cdu_topology to pull max_link_m ({interconnect.get('max_link_m')} m) within copper reach."
      if optical_links > 0
      else ""
    )
    return (
      f"PUE {obs} > {lim}: raise fws_supply_c (currently {params.get('fws_supply_c')} C) or "
      f"increase liquid_cooling_fraction.{cliff_note}"
    )
  if cid == "DRC-HX-PINCH-MARGIN":
    return (
      f"HX pinch approach+FWS {obs} C >= {lim} C: lower fws_supply_c (currently {params.get('fws_supply_c')} C)."
    )
  if cid.startswith("DRC-PNR-"):
    return (
      f"Obstacle-aware P&R constraint {cid} failed ({obs} vs {lim} {unit}): adjust row_count/aisle_width_m/cdu_topology around obstacles."
    )
  if cid.endswith("-TCS-TEMP") or cid.endswith("-RACK-TEMP"):
    return (
      f"Dynamic thermal excursion {cid} ({obs} C > {lim} C): increase buffer_tank_m3 "
      f"(currently {params.get('buffer_tank_m3')} m3), lower fws_supply_c, or use 2N CDU redundancy."
    )
  if cid.endswith("-TCS-OSC") or cid.endswith("-CDU-HUNTING"):
    return (
      f"Control hunting/oscillation {cid} ({obs} {unit} > {lim} {unit}): switch pid_profile from "
      f"{params.get('pid_profile')!r} to 'balanced'."
    )
  if cid.endswith("-STAGING"):
    return f"Chiller short-cycling {cid} ({obs} > {lim}): increase buffer_tank_m3."
  return f"Relax or resolve {cid}: observed={obs} {unit}, limit={lim} {unit}."


def _build_candidate_unsat_core(
  ranked_margins: tuple[dict[str, Any], ...],
  params: dict[str, Any],
  interconnect: dict[str, Any],
  *,
  extra_conflict: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Build structured UNSAT core with conflict IDs, coupled variables, and minimal relaxation hints."""
  rules: list[dict[str, Any]] = []
  conflict_ids: list[str] = []
  coupled: set[str] = set()
  hints: list[str] = []

  if extra_conflict is not None:
    cid = str(extra_conflict["rule"])
    conflict_ids.append(cid)
    rules.append(extra_conflict)
    coupled.update(_coupled_vars_for_rule(cid))
    if extra_conflict.get("coupled_variables"):
      coupled.update(extra_conflict["coupled_variables"])
    if extra_conflict.get("hint"):
      hints.append(str(extra_conflict["hint"]))

  for m in ranked_margins:
    if m["status"] != "FAIL":
      continue
    cid = m["constraint_id"]
    conflict_ids.append(cid)
    rules.append({
      "rule": cid,
      "domain": m["domain"],
      "target": m["constraint_id"],
      "observed": m["observed"],
      "limit": m["limit"],
      "unit": m["unit"],
      "margin_pct": m["margin_pct"],
      "message": f"{cid}: observed {m['observed']} {m['unit']} violates limit {m['limit']} {m['unit']} (margin {m['margin_pct']}%).",
    })
    coupled.update(_coupled_vars_for_rule(cid))
    if cid == "DRC-PUE" and int(interconnect.get("optical_links", 0)) > 0:
      coupled.update(("row_count", "aisle_width_m", "cdu_topology"))
    hints.append(_relaxation_hint_for_margin(m, params, interconnect))

  return {
    "conflict_count": len(rules),
    "conflict_ids": conflict_ids,
    "rules": rules,
    "coupled_variables": sorted(coupled),
    "minimal_relaxation_hints": list(dict.fromkeys(hints))[:12],
  }


def _compute_candidate_sensitivity(
  spec: dict[str, Any],
  intent: AidcSynthesisIntent,
  liberties: dict[str, LibertyTable],
  *,
  base_fast_ranked: tuple[dict[str, Any], ...],
  base_ranked: tuple[dict[str, Any], ...],
  base_ppa: dict[str, Any],
  base_ic: dict[str, Any],
  run_slow_loop: bool,
  slow_failed: bool,
  scenarios: tuple[DynamicScenario, ...],
  fmu_path: Path | None,
  pnr_cache: dict[tuple[Any, ...], PnrSolution] | None,
) -> list[dict[str, Any]]:
  """Compute deterministic finite-difference and directional sensitivity hints over continuous and discrete knobs."""
  base_worst_margin = base_ranked[0]["margin_pct"] if base_ranked else 0.0
  base_viol_sum = sum(min(0.0, m["margin_pct"]) for m in base_ranked)
  base_fast_worst = base_fast_ranked[0]["margin_pct"] if base_fast_ranked else 0.0
  base_fast_viol_sum = sum(min(0.0, m["margin_pct"]) for m in base_fast_ranked)
  base_pue = float(base_ppa["pue"])
  base_capex = float(base_ppa["capex_musd"])
  base_copper = float(base_ic["copper_ratio"])

  def _probe(overrides: dict[str, Any], *, with_slow: bool = False) -> tuple[float, float, float, float, float] | None:
    trial = dict(spec)
    trial.update(overrides)
    fast_res = _evaluate_fast_loop_core(
      intent,
      candidate_id="SENS-PROBE",
      row_count=trial["row_count"],
      aisle_width_m=trial["aisle_width_m"],
      cdu_topology=trial["cdu_topology"],
      tcs_header_dn_mm=trial["tcs_header_dn_mm"],
      buffer_tank_m3=trial["buffer_tank_m3"],
      fws_supply_c=trial["fws_supply_c"],
      pid_profile=trial["pid_profile"],
      liberties=liberties,
      pnr_cache=pnr_cache,
      cdu_redundancy=trial["cdu_redundancy"],
      power_topology=trial["power_topology"],
      liquid_cooling_fraction=trial["liquid_cooling_fraction"],
      rack_groups=trial["rack_groups"],
    )
    if fast_res.get("status") == "indeterminate":
      return None
    margins = list(fast_res["_fast_margins"])
    if with_slow:
      plant = candidate_to_plant_config(intent, fast_res, liberties, fmu_path=fmu_path)
      slow_mat = run_slow_loop_matrix(plant, scenarios=scenarios)
      if slow_mat["status"] == "indeterminate":
        return None
      margins.extend(_build_slow_loop_margins(slow_mat, scenarios))
    ranked = rank_constraint_margins(margins)
    worst = ranked[0]["margin_pct"] if ranked else 0.0
    viol_sum = sum(min(0.0, m["margin_pct"]) for m in ranked)
    return worst, viol_sum, float(fast_res["ppa"]["pue"]), float(fast_res["ppa"]["capex_musd"]), float(fast_res["interconnect"]["copper_ratio"])

  hints: list[dict[str, Any]] = []
  use_slow_thermal = run_slow_loop and (slow_failed or base_worst_margin < 5.0)

  # 1. Continuous knobs (finite differences)
  cont_specs: list[tuple[str, float, list[float], bool]] = [
    ("aisle_width_m", float(spec["aisle_width_m"]), [0.2, -0.2] if spec["aisle_width_m"] > 0.6 else [0.2], False),
    ("buffer_tank_m3", float(spec["buffer_tank_m3"]), [max(5.0, 0.25 * max(1.0, spec["buffer_tank_m3"])), -5.0] if spec["buffer_tank_m3"] >= 10.0 else [5.0], use_slow_thermal),
    ("fws_supply_c", float(spec["fws_supply_c"]), [1.0, -1.0], use_slow_thermal),
  ]
  if spec["rack_groups"] is None:
    liq = float(spec["liquid_cooling_fraction"])
    deltas = []
    if liq <= 0.95:
      deltas.append(0.05)
    if liq >= 0.05:
      deltas.append(-0.05)
    if deltas:
      cont_specs.append(("liquid_cooling_fraction", liq, deltas, False))

  for var_name, cur_val, deltas, with_slow in cont_specs:
    ref_worst = base_worst_margin if with_slow else base_fast_worst
    ref_viol = base_viol_sum if with_slow else base_fast_viol_sum
    best_probe: tuple[float, float, float, float, float, float, float] | None = None
    best_score_tup: tuple[float, float, float, float] | None = None
    for d in deltas:
      cand_val = round(cur_val + d, 4)
      if var_name == "liquid_cooling_fraction" and not (0.0 <= cand_val <= 1.0):
        continue
      if var_name != "buffer_tank_m3" and cand_val <= 0.0:
        continue
      if var_name == "buffer_tank_m3" and cand_val < 0.0:
        continue
      res = _probe({var_name: cand_val}, with_slow=with_slow)
      if res is None:
        continue
      w_m, v_sum, pue_v, cap_v, cop_v = res
      d_viol = v_sum - ref_viol
      d_w = w_m - ref_worst
      score_tup = (
        d_viol if ref_viol < -1e-9 else 0.0,
        d_w,
        -(pue_v - base_pue),
        -(cap_v - base_capex),
      )
      if best_score_tup is None or score_tup > best_score_tup:
        best_score_tup = score_tup
        best_probe = (d, cand_val, w_m, v_sum, pue_v, cap_v, cop_v)
    if best_probe is None:
      continue
    d, cand_val, w_m, v_sum, pue_v, cap_v, cop_v = best_probe
    delta_w = w_m - ref_worst
    delta_viol = v_sum - ref_viol
    d_margin = delta_w / d
    d_viol_sens = delta_viol / d
    d_pue = (pue_v - base_pue) / d
    d_capex = (cap_v - base_capex) / d
    d_copper = (cop_v - base_copper) / d
    if delta_viol > 1e-4 or delta_w > 1e-4 or (abs(delta_viol) <= 1e-4 and abs(delta_w) <= 1e-4 and (pue_v < base_pue - 1e-5 or cap_v < base_capex - 1e-4)):
      rec_dir = "increase" if d > 0 else "decrease"
      rec_val: Any = cand_val
    else:
      rec_dir = "neutral"
      rec_val = cur_val
    hints.append({
      "variable": var_name,
      "kind": "continuous",
      "current_value": round(cur_val, 4),
      "candidate_tested": cand_val,
      "step_tested": round(d, 4),
      "worst_margin_sensitivity": round(d_margin, 4),
      "violation_margin_sensitivity": round(d_viol_sens, 4),
      "pue_sensitivity": round(d_pue, 5),
      "capex_sensitivity": round(d_capex, 4),
      "copper_ratio_sensitivity": round(d_copper, 4),
      "delta_worst_margin_pct": round(delta_w, 3),
      "delta_violation_margin_pct": round(delta_viol, 3),
      "recommended_direction": rec_dir,
      "recommended_value": rec_val,
    })

  # 2. Discrete topology & control knobs
  cur_rows = int(spec["row_count"])
  row_alts = sorted({r for r in (cur_rows - 1, cur_rows + 1, cur_rows - 2, cur_rows + 2) if r >= 1 and r != cur_rows})
  cur_dn = int(spec["tcs_header_dn_mm"])
  dn_alts = [d for d in HEADER_DN_OPTIONS if d != cur_dn]
  smaller_dns = [d for d in dn_alts if d < cur_dn]
  larger_dns = [d for d in dn_alts if d > cur_dn]
  dn_cands = ([smaller_dns[-1]] if smaller_dns else []) + ([larger_dns[0]] if larger_dns else [])

  disc_specs: list[tuple[str, Any, list[Any], bool]] = [
    ("row_count", cur_rows, row_alts, False),
    ("tcs_header_dn_mm", cur_dn, dn_cands, False),
    ("cdu_topology", spec["cdu_topology"], [v for v in VALID_CDU_TOPOLOGIES if v != spec["cdu_topology"]], False),
    ("cdu_redundancy", spec["cdu_redundancy"], [v for v in VALID_CDU_REDUNDANCIES if v != spec["cdu_redundancy"]], use_slow_thermal),
    ("power_topology", spec["power_topology"], [v for v in VALID_POWER_TOPOLOGIES if v != spec["power_topology"]], False),
    ("pid_profile", spec["pid_profile"], [v for v in VALID_PID_PROFILES if v != spec["pid_profile"]], run_slow_loop and (slow_failed or spec["pid_profile"] == "aggressive")),
  ]

  for var_name, cur_val, cands, with_slow in disc_specs:
    ref_worst = base_worst_margin if with_slow else base_fast_worst
    ref_viol = base_viol_sum if with_slow else base_fast_viol_sum
    best_disc: tuple[Any, float, float, float, float, float] | None = None
    best_score_tup = None
    for alt in cands:
      res = _probe({var_name: alt}, with_slow=with_slow)
      if res is None:
        continue
      w_m, v_sum, pue_v, cap_v, cop_v = res
      alt_key = (
        (v_sum - ref_viol) if ref_viol < -1e-9 else 0.0,
        w_m - ref_worst,
        -(pue_v - base_pue),
        -(cap_v - base_capex),
      )
      if best_score_tup is None or alt_key > best_score_tup:
        best_score_tup = alt_key
        best_disc = (alt, w_m, v_sum, pue_v, cap_v, cop_v)
    if best_disc is None:
      continue
    alt, w_m, v_sum, pue_v, cap_v, cop_v = best_disc
    delta_w = w_m - ref_worst
    delta_viol = v_sum - ref_viol
    delta_pue = pue_v - base_pue
    delta_capex = cap_v - base_capex
    delta_copper = cop_v - base_copper
    if delta_viol > 1e-4 or delta_w > 1e-4 or (abs(delta_viol) <= 1e-4 and abs(delta_w) <= 1e-4 and (delta_pue < -1e-5 or delta_capex < -1e-4 or delta_copper > 1e-4)):
      rec_dir = f"switch_to:{alt}"
      rec_val = alt
    else:
      rec_dir = "neutral"
      rec_val = cur_val
    hints.append({
      "variable": var_name,
      "kind": "discrete",
      "current_value": cur_val,
      "candidate_tested": alt,
      "step_tested": f"{cur_val}->{alt}",
      "worst_margin_sensitivity": round(delta_w, 4),
      "violation_margin_sensitivity": round(delta_viol, 4),
      "pue_sensitivity": round(delta_pue, 5),
      "capex_sensitivity": round(delta_capex, 4),
      "copper_ratio_sensitivity": round(delta_copper, 4),
      "delta_worst_margin_pct": round(delta_w, 3),
      "delta_violation_margin_pct": round(delta_viol, 3),
      "recommended_direction": rec_dir,
      "recommended_value": rec_val,
    })

  hints.sort(
    key=lambda h: (
      1 if h["recommended_direction"] != "neutral" else 0,
      abs(h["delta_violation_margin_pct"]) + abs(h["delta_worst_margin_pct"]) + 20.0 * abs(h["pue_sensitivity"]) + 2.0 * abs(h["capex_sensitivity"]) + 5.0 * abs(h["copper_ratio_sensitivity"]),
    ),
    reverse=True,
  )
  return hints


def _build_indeterminate_sensitivity(
  spec: dict[str, Any],
  liberties: dict[str, LibertyTable],
  reason: str,
) -> list[dict[str, Any]]:
  """Provide calibrated-domain recovery hints when Liberty table evaluation returns indeterminate."""
  hints: list[dict[str, Any]] = []
  if "cdu-liberty" in reason and "cdu" in liberties and len(liberties["cdu"].axes) >= 2:
    fws_axis = liberties["cdu"].axes[1]
    cur_fws = float(spec["fws_supply_c"])
    if cur_fws > fws_axis.maximum:
      hints.append({
        "variable": "fws_supply_c",
        "kind": "continuous",
        "current_value": cur_fws,
        "candidate_tested": fws_axis.maximum,
        "step_tested": round(fws_axis.maximum - cur_fws, 4),
        "worst_margin_sensitivity": 0.0,
        "pue_sensitivity": 0.0,
        "capex_sensitivity": 0.0,
        "copper_ratio_sensitivity": 0.0,
        "delta_worst_margin_pct": 0.0,
        "recommended_direction": "decrease",
        "recommended_value": fws_axis.maximum,
      })
    elif cur_fws < fws_axis.minimum:
      hints.append({
        "variable": "fws_supply_c",
        "kind": "continuous",
        "current_value": cur_fws,
        "candidate_tested": fws_axis.minimum,
        "step_tested": round(fws_axis.minimum - cur_fws, 4),
        "worst_margin_sensitivity": 0.0,
        "pue_sensitivity": 0.0,
        "capex_sensitivity": 0.0,
        "copper_ratio_sensitivity": 0.0,
        "delta_worst_margin_pct": 0.0,
        "recommended_direction": "increase",
        "recommended_value": fws_axis.minimum,
      })
  return hints


def _empty_eval_response(
  candidate_id: str,
  status: str,
  reason: str,
  params: dict[str, Any],
  unsat_core: dict[str, Any],
  sensitivity_hints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
  return {
    "schema_version": 1,
    "candidate_id": candidate_id,
    "status": status,
    "reason": reason,
    "params": params,
    "fast_loop": {
      "status": status,
      "drc_violations": [],
      "drc_violation_count": 0,
      "pdk_models": {},
    },
    "slow_loop": {
      "executed": False,
      "status": status,
      "passed_count": 0,
      "total_count": 0,
      "failures": [],
      "matrix": None,
    },
    "ppa": {},
    "geometry": {},
    "interconnect": {},
    "pex": {},
    "top_bottlenecks": [],
    "unsat_core": unsat_core,
    "sensitivity_hints": sensitivity_hints or [],
  }


def evaluate_candidate(
  topology_spec: dict[str, Any],
  intent: AidcSynthesisIntent | dict[str, Any],
  *,
  run_slow_loop: bool = True,
  liberties: dict[str, LibertyTable] | None = None,
  pnr_cache: dict[tuple[Any, ...], PnrSolution] | None = None,
  repo_root: Path | None = None,
  scenarios: tuple[DynamicScenario, ...] | None = None,
  fmu_path: Path | None = None,
) -> dict[str, Any]:
  """Stateless single-candidate fast/slow-loop evaluator for open-topology & RL/Agent search.

  Supports both legacy 7-knob parameter dicts and open-topology specs (heterogeneous
  ``rack_groups``, ``cdu_redundancy`` in ``N+1``/``2N``/``distributed``, ``power_topology``
  in ``radial``/``ring``/``2N-busway``, and hybrid ``liquid_cooling_fraction``).

  Enforces strict 4-state status: ``pass`` | ``fail`` | ``error`` | ``indeterminate``.
  """
  cand_id = str(topology_spec.get("candidate_id") or "CAND-OPEN-0001") if isinstance(topology_spec, dict) else "CAND-INVALID"
  try:
    norm_intent = _normalize_intent(intent)
    spec = _parse_topology_spec(topology_spec, norm_intent)
    cand_id = spec["candidate_id"]
  except (ValueError, TypeError, KeyError) as exc:
    unsat = _build_candidate_unsat_core(
      (),
      {},
      {},
      extra_conflict={
        "rule": "INPUT-VALIDATION-ERROR",
        "domain": "schema",
        "target": "topology_spec/intent",
        "message": str(exc),
        "hint": f"Fix invalid or out-of-bounds input: {exc}",
        "coupled_variables": [],
      },
    )
    return _empty_eval_response(cand_id, "error", f"invalid-input:{exc}", {}, unsat)

  resolved_libs, lib_reason, lib_status = _resolve_liberties(norm_intent, liberties, repo_root)
  if resolved_libs is None:
    unsat = _build_candidate_unsat_core(
      (),
      spec,
      {},
      extra_conflict={
        "rule": "PDK-LIBERTY-UNAVAILABLE",
        "domain": "pdk",
        "target": "liberties",
        "message": str(lib_reason),
        "hint": "Provide valid calibrated Liberty PDK tables for roles: cdu, chiller, ups.",
        "coupled_variables": list(_COUPLED_VAR_MAP["PDK-INDETERMINATE"]),
      },
    )
    return _empty_eval_response(cand_id, lib_status, str(lib_reason), spec, unsat)

  fast_res = _evaluate_fast_loop_core(
    norm_intent,
    candidate_id=spec["candidate_id"],
    row_count=spec["row_count"],
    aisle_width_m=spec["aisle_width_m"],
    cdu_topology=spec["cdu_topology"],
    tcs_header_dn_mm=spec["tcs_header_dn_mm"],
    buffer_tank_m3=spec["buffer_tank_m3"],
    fws_supply_c=spec["fws_supply_c"],
    pid_profile=spec["pid_profile"],
    liberties=resolved_libs,
    pnr_cache=pnr_cache,
    cdu_redundancy=spec["cdu_redundancy"],
    power_topology=spec["power_topology"],
    liquid_cooling_fraction=spec["liquid_cooling_fraction"],
    rack_groups=spec["rack_groups"],
  )

  if fast_res.get("status") == "indeterminate":
    reason = str(fast_res.get("reason") or "pdk-indeterminate")
    unsat = _build_candidate_unsat_core(
      (),
      spec,
      {},
      extra_conflict={
        "rule": "PDK-INDETERMINATE",
        "domain": "pdk",
        "target": reason.split(":")[0],
        "message": reason,
        "hint": f"Bring operating point back within calibrated PDK Liberty domain ({reason}).",
        "coupled_variables": list(_COUPLED_VAR_MAP["PDK-INDETERMINATE"]),
      },
    )
    indet_hints = _build_indeterminate_sensitivity(spec, resolved_libs, reason)
    return _empty_eval_response(cand_id, "indeterminate", reason, spec, unsat, indet_hints)

  fast_margins = list(fast_res.pop("_fast_margins", []))
  margins: list[dict[str, Any]] = list(fast_margins)
  fast_status = str(fast_res["status"])
  pdk_models = {
    role: {"model": tbl.model, "state": tbl.state, "source": tbl.source}
    for role, tbl in sorted(resolved_libs.items())
  }
  active_scenarios = scenarios or default_slow_loop_scenarios()

  slow_summary: dict[str, Any] = {
    "executed": False,
    "status": "skipped",
    "passed_count": 0,
    "total_count": 0,
    "failures": [],
    "matrix": None,
  }
  overall_status = fast_status
  slow_failed = False
  reason_str: str | None = None

  if run_slow_loop and int(fast_res["params"].get("cdu_total", 0)) > 0 and float(fast_res["params"].get("total_liquid_kw", norm_intent.total_liquid_kw)) > 1e-9:
    try:
      plant = candidate_to_plant_config(norm_intent, fast_res, resolved_libs, fmu_path=fmu_path)
      slow_matrix = run_slow_loop_matrix(plant, scenarios=active_scenarios)
    except Exception as exc:
      unsat = _build_candidate_unsat_core(
        rank_constraint_margins(margins),
        fast_res["params"],
        fast_res["interconnect"],
        extra_conflict={
          "rule": "SLOW-LOOP-EXECUTION-ERROR",
          "domain": "simulation",
          "target": "slow_loop",
          "message": str(exc),
          "hint": f"Slow-loop simulation failed to execute cleanly: {exc}",
          "coupled_variables": ["buffer_tank_m3", "fws_supply_c", "pid_profile"],
        },
      )
      return _empty_eval_response(cand_id, "error", f"slow-loop-error:{exc}", fast_res["params"], unsat)

    slow_failures = [
      f"{sc['scenario']}: {'; '.join(sc['failures'])}"
      for sc in slow_matrix["scenarios"]
      if sc["status"] != "pass"
    ]
    slow_summary = {
      "executed": True,
      "status": slow_matrix["status"],
      "passed_count": slow_matrix["passed_count"],
      "total_count": slow_matrix["total_count"],
      "failures": slow_failures,
      "matrix": slow_matrix,
    }
    margins.extend(_build_slow_loop_margins(slow_matrix, active_scenarios))
    if slow_matrix["status"] == "indeterminate":
      overall_status = "indeterminate"
      reason_str = "slow-loop-indeterminate"
    elif slow_matrix["status"] == "fail":
      slow_failed = True
      overall_status = "fail"
      reason_str = "slow-loop-failed"

  if overall_status == "pass" and fast_status != "pass":
    overall_status = fast_status
  if overall_status == "fail" and reason_str is None:
    reason_str = "fast-loop-drc-failed"

  ranked_fast = rank_constraint_margins(fast_margins)
  ranked_margins = rank_constraint_margins(margins)
  top_bottlenecks = list(ranked_margins[:10])

  extra_conflict: dict[str, Any] | None = None
  if overall_status == "indeterminate":
    extra_conflict = {
      "rule": "SLOW-LOOP-INDETERMINATE",
      "domain": "pdk",
      "target": "slow_loop",
      "message": "Slow-loop dynamic evaluation returned indeterminate status.",
      "hint": "Check PDK Liberty axis bounds and FMU inputs.",
      "coupled_variables": ["fws_supply_c", "buffer_tank_m3"],
    }
  unsat_core = _build_candidate_unsat_core(
    ranked_margins,
    fast_res["params"],
    fast_res["interconnect"],
    extra_conflict=extra_conflict,
  )
  sensitivity_hints = _compute_candidate_sensitivity(
    spec,
    norm_intent,
    resolved_libs,
    base_fast_ranked=ranked_fast,
    base_ranked=ranked_margins,
    base_ppa=fast_res["ppa"],
    base_ic=fast_res["interconnect"],
    run_slow_loop=run_slow_loop,
    slow_failed=slow_failed,
    scenarios=active_scenarios,
    fmu_path=fmu_path,
    pnr_cache=pnr_cache,
  )

  return {
    "schema_version": 1,
    "candidate_id": cand_id,
    "status": overall_status,
    "reason": reason_str,
    "params": fast_res["params"],
    "fast_loop": {
      "status": fast_status,
      "drc_violations": fast_res["drc_violations"],
      "drc_violation_count": len(fast_res["drc_violations"]),
      "pdk_models": pdk_models,
    },
    "slow_loop": slow_summary,
    "ppa": fast_res["ppa"],
    "geometry": fast_res["geometry"],
    "interconnect": fast_res["interconnect"],
    "pex": fast_res["pex"],
    "top_bottlenecks": top_bottlenecks,
    "unsat_core": unsat_core,
    "sensitivity_hints": sensitivity_hints,
  }


def run_dual_loop_synthesis(
  intent: AidcSynthesisIntent,
  *,
  repo_root: Path,
  top_k: int = 8,
  scenarios: tuple[DynamicScenario, ...] | None = None,
  fmu_path: Path | None = None,
) -> dict[str, Any]:
  """Execute full Fast-Loop Synthesis + Pareto P&R -> Slow-Loop Grey-Box Dynamic Sign-Off."""
  liberties = load_official_pdk_liberties(
    repo_root,
    overrides=dict(intent.pdk_overrides) if intent.pdk_overrides else None,
  )
  all_candidates: list[dict[str, Any]] = []
  pnr_cache: dict[tuple[int, float, str, int], PnrSolution] = {}
  grid = itertools.product(
    intent.row_counts,
    intent.aisle_widths_m,
    intent.cdu_topologies,
    intent.tcs_header_dn_mm,
    intent.buffer_tank_volumes_m3,
    intent.fws_supply_temps_c,
    intent.pid_profiles,
  )
  for idx, (rows, aisle, topo, dn, buf, fws_c, pid_prof) in enumerate(grid, 1):
    cand = evaluate_fast_loop_candidate(
      intent,
      candidate_id=f"CAND-{idx:04d}",
      row_count=rows,
      aisle_width_m=aisle,
      cdu_topology=topo,
      tcs_header_dn_mm=dn,
      buffer_tank_m3=buf,
      fws_supply_c=fws_c,
      pid_profile=pid_prof,
      liberties=liberties,
      pnr_cache=pnr_cache,
    )
    all_candidates.append(cand)

  feasible = [c for c in all_candidates if c["status"] == "pass"]
  indeterminate = [c for c in all_candidates if c["status"] == "indeterminate"]
  frontier = extract_pareto_frontier(all_candidates)
  shortlist = _select_top_k_diverse(frontier, top_k=top_k)

  slow_results: list[dict[str, Any]] = []
  signed_off: list[dict[str, Any]] = []
  rejected_by_slow: list[dict[str, Any]] = []

  for cand in shortlist:
    plant = candidate_to_plant_config(intent, cand, liberties, fmu_path=fmu_path)
    matrix = run_slow_loop_matrix(plant, scenarios=scenarios or default_slow_loop_scenarios())
    entry = {
      "candidate_id": cand["candidate_id"],
      "params": cand["params"],
      "ppa": cand["ppa"],
      "interconnect": cand["interconnect"],
      "pex": cand["pex"],
      "slow_loop_status": matrix["status"],
      "slow_loop_passed": matrix["passed_count"],
      "slow_loop_total": matrix["total_count"],
      "slow_loop_failures": [
        f"{sc['scenario']}: {'; '.join(sc['failures'])}"
        for sc in matrix["scenarios"]
        if sc["status"] != "pass"
      ],
      "slow_loop_matrix": matrix,
    }
    slow_results.append(entry)
    if matrix["status"] == "pass":
      signed_off.append(entry)
    else:
      rejected_by_slow.append(entry)

  # Select recommended winner among fully signed-off Pareto solutions (balanced CAPEX + PUE).
  recommended: dict[str, Any] | None = None
  if signed_off:
    min_cap = min(c["ppa"]["capex_musd"] for c in signed_off)
    span_cap = max(1e-9, max(c["ppa"]["capex_musd"] for c in signed_off) - min_cap)
    min_pue = min(c["ppa"]["pue"] for c in signed_off)
    span_pue = max(1e-9, max(c["ppa"]["pue"] for c in signed_off) - min_pue)
    recommended = min(
      signed_off,
      key=lambda c: ((c["ppa"]["capex_musd"] - min_cap) / span_cap) ** 2 + ((c["ppa"]["pue"] - min_pue) / span_pue) ** 2,
    )

  overall_status = "pass" if recommended is not None else ("indeterminate" if indeterminate and not feasible else "fail")
  report: dict[str, Any] = {
    "schema_version": 1,
    "project_name": intent.project_name,
    "status": overall_status,
    "pdk_models": {role: {"model": tbl.model, "state": tbl.state, "source": tbl.source} for role, tbl in sorted(liberties.items())},
    "intent_summary": {
      "liquid_rack_count": intent.liquid_rack_count,
      "rack_power_kw": intent.rack_power_kw,
      "total_it_kw": round(intent.total_it_kw, 2),
      "total_liquid_kw": round(intent.total_liquid_kw, 2),
      "copper_max_reach_m": intent.copper_max_reach_m,
      "max_pue": intent.max_pue,
    },
    "fast_loop": {
      "evaluated_count": len(all_candidates),
      "feasible_count": len(feasible),
      "drc_rejected_count": sum(1 for c in all_candidates if c["status"] == "fail"),
      "indeterminate_count": len(indeterminate),
      "pareto_count": len(frontier),
      "shortlist_count": len(shortlist),
      "feasible_points": [
        {
          "candidate_id": c["candidate_id"],
          "capex_musd": c["ppa"]["capex_musd"],
          "pue": c["ppa"]["pue"],
          "footprint_m2": c["ppa"]["footprint_m2"],
          "copper_ratio": c["interconnect"]["copper_ratio"],
          "buffer_tank_m3": c["params"]["buffer_tank_m3"],
          "cdu_topology": c["params"]["cdu_topology"],
          "is_pareto": any(p["candidate_id"] == c["candidate_id"] for p in frontier),
        }
        for c in feasible
      ],
      "pareto_frontier": frontier,
    },
    "slow_loop": {
      "evaluated_count": len(slow_results),
      "signed_off_count": len(signed_off),
      "rejected_by_slow_loop_count": len(rejected_by_slow),
      "results": slow_results,
    },
    "recommended": (
      {
        "candidate_id": recommended["candidate_id"],
        "params": recommended["params"],
        "ppa": recommended["ppa"],
        "interconnect": recommended["interconnect"],
        "pex": recommended["pex"],
      }
      if recommended
      else None
    ),
  }
  report["digest"] = canonical_digest({
    "project_name": intent.project_name,
    "status": overall_status,
    "fast_counts": (len(all_candidates), len(feasible), len(frontier)),
    "recommended": report["recommended"],
  })
  return report


def render_pareto_signoff_svg(report: dict[str, Any], output_path: Path) -> Path:
  """Render a clean vector SVG plot of CAPEX vs PUE with Pareto frontier & slow-loop verdicts."""
  pts = report["fast_loop"]["feasible_points"]
  slow_map = {r["candidate_id"]: r["slow_loop_status"] for r in report["slow_loop"]["results"]}
  rec_id = report["recommended"]["candidate_id"] if report["recommended"] else None

  width, height = 860, 500
  ml, mr, mt, mb = 78, 40, 56, 66
  pw, ph = width - ml - mr, height - mt - mb

  if not pts:
    svg = (
      f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">'
      '<rect width="100%" height="100%" fill="#0f172a"/>'
      '<text x="430" y="250" text-anchor="middle" fill="#e2e8f0" font-family="sans-serif" font-size="16">'
      'No feasible candidates passed static DRC gate.</text></svg>'
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg, encoding="utf-8")
    return output_path

  xs = [p["capex_musd"] for p in pts]
  ys = [p["pue"] for p in pts]
  x_min, x_max = min(xs), max(xs)
  y_min, y_max = min(ys), max(ys)
  dx = max(0.05, (x_max - x_min) * 0.12)
  dy = max(0.005, (y_max - y_min) * 0.15)
  x0, x1 = x_min - dx, x_max + dx
  y0, y1 = y_min - dy, y_max + dy

  def sx(v: float) -> float:
    return ml + (v - x0) / max(1e-9, x1 - x0) * pw

  def sy(v: float) -> float:
    return mt + ph - (v - y0) / max(1e-9, y1 - y0) * ph

  lines: list[str] = [
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">',
    '<rect width="100%" height="100%" fill="#0b1220"/>',
    f'<text x="{ml}" y="28" fill="#f8fafc" font-family="sans-serif" font-size="15" font-weight="500">'
    f'SysDA Dual-Loop Pareto Synthesis: {report["project_name"]} (CAPEX vs PUE)</text>',
    f'<text x="{ml}" y="45" fill="#94a3b8" font-family="sans-serif" font-size="11">'
    f'Evaluated={report["fast_loop"]["evaluated_count"]} | Feasible={report["fast_loop"]["feasible_count"]} | '
    f'Pareto={report["fast_loop"]["pareto_count"]} | Slow-Loop Signed-Off={report["slow_loop"]["signed_off_count"]} | '
    f'Rejected by Slow-Loop={report["slow_loop"]["rejected_by_slow_loop_count"]}</text>',
  ]

  # Grid lines
  for i in range(5):
    gx = ml + i * pw / 4.0
    vx = x0 + i * (x1 - x0) / 4.0
    lines.append(f'<line x1="{gx:.1f}" y1="{mt}" x2="{gx:.1f}" y2="{mt + ph}" stroke="#1e293b" stroke-width="1"/>')
    lines.append(f'<text x="{gx:.1f}" y="{mt + ph + 18}" text-anchor="middle" fill="#94a3b8" font-family="monospace" font-size="10">{vx:.2f} M$</text>')
    gy = mt + i * ph / 4.0
    vy = y1 - i * (y1 - y0) / 4.0
    lines.append(f'<line x1="{ml}" y1="{gy:.1f}" x2="{ml + pw}" y2="{gy:.1f}" stroke="#1e293b" stroke-width="1"/>')
    lines.append(f'<text x="{ml - 8}" y="{gy + 3:.1f}" text-anchor="end" fill="#94a3b8" font-family="monospace" font-size="10">{vy:.3f}</text>')

  lines.append(f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#334155" stroke-width="1.2"/>')
  lines.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 16}" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" font-size="12">Total CAPEX (Million USD)</text>')
  lines.append(f'<text x="20" y="{mt + ph / 2:.1f}" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" font-size="12" transform="rotate(-90 20 {mt + ph / 2:.1f})">Design PUE (Calibrated .lib)</text>')

  # Plot dominated feasible candidates
  for p in pts:
    if not p["is_pareto"]:
      lines.append(f'<circle cx="{sx(p["capex_musd"]):.1f}" cy="{sy(p["pue"]):.1f}" r="3.2" fill="#475569" opacity="0.55"/>')

  # Pareto polyline sorted by CAPEX
  pareto_pts = sorted((p for p in pts if p["is_pareto"]), key=lambda p: p["capex_musd"])
  if len(pareto_pts) >= 2:
    poly = " ".join(f"{sx(p['capex_musd']):.1f},{sy(p['pue']):.1f}" for p in pareto_pts)
    lines.append(f'<polyline points="{poly}" fill="none" stroke="#38bdf8" stroke-width="1.5" stroke-dasharray="4 3"/>')

  # Plot Pareto & slow-loop outcomes
  for p in pareto_pts:
    cid = p["candidate_id"]
    cx, cy = sx(p["capex_musd"]), sy(p["pue"])
    verdict = slow_map.get(cid)
    if cid == rec_id:
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7.5" fill="#22c55e" stroke="#f8fafc" stroke-width="2"/>')
      lines.append(f'<text x="{cx + 10:.1f}" y="{cy - 6:.1f}" fill="#4ade80" font-family="monospace" font-size="10">{cid} WINNER</text>')
    elif verdict == "pass":
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="#10b981" stroke="#0b1220" stroke-width="1.2"/>')
    elif verdict == "fail":
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="#ef4444" stroke="#f8fafc" stroke-width="1.2"/>')
      lines.append(f'<text x="{cx + 8:.1f}" y="{cy + 4:.1f}" fill="#fca5a5" font-family="monospace" font-size="9">{cid} slow-fail</text>')
    else:
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="#38bdf8"/>')

  # Legend
  ly = mt + 14
  lx = ml + pw - 210
  lines.extend([
    f'<rect x="{lx - 10}" y="{ly - 12}" width="212" height="74" rx="4" fill="#0f172a" stroke="#334155"/>',
    f'<circle cx="{lx}" cy="{ly}" r="5" fill="#22c55e" stroke="#f8fafc" stroke-width="1.5"/>'
    f'<text x="{lx + 12}" y="{ly + 3}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Signed-Off Champion (Fast+Slow)</text>',
    f'<circle cx="{lx}" cy="{ly + 16}" r="4.5" fill="#10b981"/>'
    f'<text x="{lx + 12}" y="{ly + 19}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Pareto Pass (Slow-Loop OK)</text>',
    f'<circle cx="{lx}" cy="{ly + 32}" r="4.5" fill="#ef4444"/>'
    f'<text x="{lx + 12}" y="{ly + 35}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Pareto Rejected by Slow-Loop</text>',
    f'<circle cx="{lx}" cy="{ly + 48}" r="3.5" fill="#475569"/>'
    f'<text x="{lx + 12}" y="{ly + 51}" fill="#94a3b8" font-family="sans-serif" font-size="10">Dominated Feasible Candidates</text>',
    "</svg>",
  ])
  output_path.parent.mkdir(parents=True, exist_ok=True)
  output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return output_path


def render_winner_scene_usda(
  intent: AidcSynthesisIntent,
  report: dict[str, Any],
  output_path: Path,
  *,
  routing_output_path: Path | None = None,
) -> Path | None:
  """Generate a deterministic OpenUSD (.usda) 3D scene for the signed-off Pareto champion."""
  rec = report.get("recommended")
  if rec is None:
    return None
  p = rec["params"]
  rows = int(p["row_count"])
  racks_per_row = int(p["racks_per_row"])
  aisle = float(p["aisle_width_m"])
  topo = str(p["cdu_topology"])
  cdu_total = int(p["cdu_total"])

  if intent.obstacles:
    sol = place_and_route_hall(
      hall_length_m=intent.max_length_m,
      hall_width_m=intent.max_width_m,
      liquid_rack_count=intent.liquid_rack_count,
      air_rack_count=intent.air_rack_count,
      rack_width_m=intent.rack_width_m,
      rack_depth_m=intent.rack_depth_m,
      row_count=rows,
      aisle_width_m=aisle,
      cdu_total=cdu_total,
      cdu_topology=topo,
      cdu_width_m=(0.9 if topo == "in-row-distributed" else 1.2),
      tcs_header_dn_mm=int(p["tcs_header_dn_mm"]),
      obstacles=intent.obstacles,
      enable_astar_routing=True,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
      render_pnr_solution_usda(intent.project_name, rec["candidate_id"], sol, float(p["buffer_tank_m3"])),
      encoding="utf-8",
    )
    if routing_output_path is not None:
      write_json(routing_output_path, sol.to_pex_routing_payload(intent.project_name))
    return output_path

  row_pitch = intent.rack_depth_m + aisle
  hall_w = rows * row_pitch + 3.0
  hall_l = racks_per_row * intent.rack_width_m + (3.2 if topo == "end-of-row" else 2.4) + 3.6

  lines = [
    '#usda 1.0',
    '(',
    '  upAxis = "Z"',
    '  metersPerUnit = 1.0',
    f'  doc = "Texsys SysDA Dual-Loop Synthesized Champion: {intent.project_name} ({rec["candidate_id"]})"',
    ')',
    '',
    'def Xform "AidcHall" {',
    '  def Cube "FloorSlab" {',
    '    double size = 1',
    f'    double3 xformOp:translate = ({hall_l / 2:.3f}, {hall_w / 2:.3f}, -0.15)',
    f'    float3 xformOp:scale = ({hall_l:.3f}, {hall_w:.3f}, 0.30)',
    '    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    '    color3f[] primvars:displayColor = [(0.18, 0.22, 0.28)]',
    '  }',
    '  def Xform "Racks" {',
  ]
  placed = 0
  for r in range(rows):
    y = 1.5 + r * row_pitch + 0.5 * intent.rack_depth_m
    for c in range(racks_per_row):
      if placed >= intent.liquid_rack_count:
        break
      x = 1.8 + c * intent.rack_width_m + 0.5 * intent.rack_width_m
      placed += 1
      lines.extend([
        f'    def Cube "Rack_{placed:03d}" {{',
        '      double size = 1',
        f'      double3 xformOp:translate = ({x:.3f}, {y:.3f}, 1.10)',
        f'      float3 xformOp:scale = ({intent.rack_width_m * 0.94:.3f}, {intent.rack_depth_m:.3f}, 2.20)',
        '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
        '      color3f[] primvars:displayColor = [(0.14, 0.52, 0.78)]',
        '    }',
      ])
  lines.append('  }')
  lines.append('  def Xform "CDUs" {')
  for i in range(cdu_total):
    cx = hall_l - 2.2 if topo == "end-of-row" else (1.8 + (i % max(1, racks_per_row)) * 2.4)
    cy = 1.8 + (i + 0.5) * (hall_w - 3.6) / max(1, cdu_total)
    lines.extend([
      f'    def Cube "CDU_{i + 1:02d}" {{',
      '      double size = 1',
      f'      double3 xformOp:translate = ({cx:.3f}, {cy:.3f}, 1.00)',
      '      float3 xformOp:scale = (1.10, 0.85, 2.00)',
      '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
      '      color3f[] primvars:displayColor = [(0.12, 0.72, 0.52)]',
      '    }',
    ])
  lines.append('  }')
  # Buffer tank cylinder
  tank_r = max(0.8, math.sqrt(float(p["buffer_tank_m3"]) / (math.pi * 4.0)))
  lines.extend([
    '  def Cylinder "ThermalBufferTank" {',
    f'    double radius = {tank_r:.3f}',
    '    double height = 4.0',
    f'    double3 xformOp:translate = ({hall_l + tank_r + 1.5:.3f}, {hall_w / 2:.3f}, 2.0)',
    '    uniform token[] xformOpOrder = ["xformOp:translate"]',
    '    color3f[] primvars:displayColor = [(0.88, 0.58, 0.16)]',
    '  }',
    '}',
  ])
  output_path.parent.mkdir(parents=True, exist_ok=True)
  output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return output_path


def write_dual_loop_deliverables(
  intent: AidcSynthesisIntent,
  report: dict[str, Any],
  output_dir: Path,
) -> dict[str, Path]:
  """Persist JSON report, Markdown brief, Pareto SVG, and OpenUSD 3D scene."""
  out = output_dir.expanduser().resolve()
  out.mkdir(parents=True, exist_ok=True)
  json_path = out / "dual-loop-report.json"
  write_json(json_path, report)
  svg_path = render_pareto_signoff_svg(report, out / "pareto-and-signoff.svg")
  routing_path = (out / "recommended-routing.json") if intent.obstacles else None
  usda_path = render_winner_scene_usda(
    intent, report, out / "recommended-layout.usda", routing_output_path=routing_path,
  )

  md_lines = [
    f"# SysDA 双循环综合与签核报告：{intent.project_name}",
    "",
    f"- 总体签核状态：**{report['status']}**",
    f"- 顶层意图：{intent.liquid_rack_count} 台 {intent.rack_power_kw:.1f} kW 液冷柜（总 IT {intent.total_it_kw:.1f} kW / 液冷 {intent.total_liquid_kw:.1f} kW），铜缆直连红线 {intent.copper_max_reach_m:.1f} m，目标 PUE <= {intent.max_pue:.2f}",
    f"- 快循环筛选：评估 **{report['fast_loop']['evaluated_count']}** 组候选 -> 静态 DRC 可行 **{report['fast_loop']['feasible_count']}** 组 -> 帕累托前沿 **{report['fast_loop']['pareto_count']}** 组 -> 进入慢循环 Top **{report['fast_loop']['shortlist_count']}** 组",
    f"- 慢循环灰盒动态签核：通过 **{report['slow_loop']['signed_off_count']}** 组，被慢循环淘汰 **{report['slow_loop']['rejected_by_slow_loop_count']}** 组",
    "",
    "## Top-K 帕累托候选慢循环签核对照",
    "",
    "| 候选编号 | 布置 (行/通道/CDU) | 铜缆占比 | 蓄冷罐 (m³) | FWS (°C) | CAPEX (M$) | PUE | 慢循环结论 | 失败归因 |",
    "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
  ]
  for r in report["slow_loop"]["results"]:
    p = r["params"]
    ppa = r["ppa"]
    ic = r["interconnect"]
    fail_str = "; ".join(r["slow_loop_failures"]) if r["slow_loop_failures"] else "-"
    md_lines.append(
      f"| `{r['candidate_id']}` | {p['row_count']}行 / {p['aisle_width_m']}m / {p['cdu_topology']} | "
      f"{ic['copper_ratio'] * 100:.1f}% | {p['buffer_tank_m3']} | {p['fws_supply_c']} | "
      f"{ppa['capex_musd']:.3f} | {ppa['pue']:.4f} | **{r['slow_loop_status']}** | {fail_str} |"
    )
  if report["recommended"]:
    rec = report["recommended"]
    md_lines.extend([
      "",
      f"## 最终签核推荐方案：`{rec['candidate_id']}`",
      "",
      f"- CAPEX：**{rec['ppa']['capex_musd']:.3f} M$**，设计 PUE：**{rec['ppa']['pue']:.4f}**（冷机 COP {rec['ppa']['chiller_cop']}），占地：**{rec['ppa']['footprint_m2']:.1f} m²**",
      f"- 互连 Timing：铜缆直连 **{rec['interconnect']['copper_ratio'] * 100:.1f}%**（最大路由 {rec['interconnect']['max_link_m']:.2f} m，铜缆 {rec['interconnect']['copper_links']} 条 / 光模块 {rec['interconnect']['optical_links']} 条）",
      f"- PEX 寄生反注：TCS 管网总长 {rec['pex']['tcs_header_len_m']:.1f} m，压降 {rec['pex']['tcs_total_dp_kpa']:.1f} kPa，提取储水热容 {rec['pex']['pex_tcs_holdup_volume_m3']:.2f} m³，母排压降 {rec['pex']['busway_vdrop_pct']:.2f}%",
    ])
  md_path = out / "dual-loop-report.md"
  md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

  artifacts: dict[str, Path] = {"json": json_path, "markdown": md_path, "svg": svg_path}
  if usda_path is not None:
    artifacts["usda"] = usda_path
  if routing_path is not None and routing_path.is_file():
    artifacts["routing_json"] = routing_path
  return artifacts


def get_synthesis_provider() -> Any:
  from texsys.providers import make_provider_namespace
  from texsys_datacenter.cosim import (
    AidcPlantConfig,
    CduGreyBoxSpec,
    DynamicScenario,
    run_aidc_cosim_scenario,
  )
  from texsys_datacenter.pex import run_full_loop_pex
  from texsys_datacenter.pnr import (
    BeamAwareRouteRequest,
    FirePartitionWall,
    StructuralBeam,
    route_beam_aware_3d,
  )

  return make_provider_namespace(
    parse_synthesis_intent=parse_synthesis_intent,
    run_dual_loop_synthesis=run_dual_loop_synthesis,
    write_dual_loop_deliverables=write_dual_loop_deliverables,
    evaluate_candidate=evaluate_candidate,
    run_full_loop_pex=run_full_loop_pex,
    route_beam_aware_3d=route_beam_aware_3d,
    BeamAwareRouteRequest=BeamAwareRouteRequest,
    FirePartitionWall=FirePartitionWall,
    StructuralBeam=StructuralBeam,
    AidcPlantConfig=AidcPlantConfig,
    CduGreyBoxSpec=CduGreyBoxSpec,
    DynamicScenario=DynamicScenario,
    run_aidc_cosim_scenario=run_aidc_cosim_scenario,
  )
