"""Executable compliance evaluator for OCP (ORv3 / ACS Liquid Cooling / DCF) specifications."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.pdk import load_pdk_module
from texsys.project import inspect_project
from texsys.sdl_catalog import read_sdl_catalog
from texsys_ocp_pdk import check_port_compatibility, list_ocp_modules

RULES_DIR = Path(__file__).resolve().parent / "rules"


def load_ruleset() -> tuple[dict[str, dict[str, Any]], str]:
  """Load all OCP clause definitions and compute a canonical digest."""
  registry: dict[str, dict[str, Any]] = {}
  for path in sorted(RULES_DIR.glob("*.json")):
    payload = json.loads(path.read_text(encoding="utf-8"))
    spec_name = str(payload.get("spec", ""))
    revision = str(payload.get("revision", ""))
    domain = str(payload.get("domain", path.stem))
    for rule_id, body in payload.get("rules", {}).items():
      registry[rule_id] = {
        "rule_id": rule_id,
        "domain": domain,
        "spec": spec_name,
        "revision": revision,
        **body,
      }
  return registry, canonical_digest(registry)


def _is_finite(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _relative_file(path: Path, root: Path) -> str:
  try:
    return path.resolve().relative_to(root.resolve()).as_posix()
  except ValueError:
    return path.as_posix()


def _is_ocp_module(entry: str, spec: dict[str, Any]) -> bool:
  if entry.startswith("@ocp-pdk/"):
    return True
  props = spec.get("properties", {})
  if (
    "ocp_base_unit" in spec
    or "ocp_base_unit" in props
    or "ocp_spec" in spec
    or "ocp_compliance_profile" in spec
  ):
    return True
  form_factor = str(props.get("form_factor", ""))
  return "ocp" in form_factor.lower() or "orv3" in form_factor.lower()


def _add_finding(
  findings: list[dict[str, Any]],
  rules: dict[str, dict[str, Any]],
  *,
  rule_id: str,
  status: str,
  file: str,
  obj: str | None,
  message: str,
  measured: Any = None,
  limit: Any = None,
) -> None:
  meta = rules[rule_id]
  findings.append({
    "rule_id": rule_id,
    "spec": meta["spec"],
    "clause": meta["clause"],
    "title": meta["title"],
    "status": status,
    "file": file,
    "object": obj,
    "message": message,
    "measured": measured,
    "limit": limit,
  })


def _evaluate_module(
  *,
  entry: str,
  mod_dir: Path,
  spec: dict[str, Any],
  sdl_doc: dict[str, Any],
  root: Path,
  rules: dict[str, dict[str, Any]],
  findings: list[dict[str, Any]],
  project_pressure_kpa_g: float | None = None,
) -> None:
  rel_spec = _relative_file(mod_dir / "assets" / "specification.json", root)
  props = spec.get("properties", {})
  clearances = spec.get("clearances_m", {})
  root_comp = sdl_doc.get("components", {}).get(sdl_doc.get("root", ""), {})
  params = root_comp.get("behavior", {}).get("parameters", {})

  # OCP-DCF-003: Provenance state governance
  allowed_states = set(rules["OCP-DCF-003"]["limits"]["allowed_states"])
  spec_state = spec.get("state")
  if spec_state not in allowed_states:
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-003", status="indeterminate", file=rel_spec, obj=entry,
      message=f"Module specification state {spec_state!r} must be one of {sorted(allowed_states)}.",
      measured=spec_state, limit=sorted(allowed_states),
    )
  else:
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-003", status="pass", file=rel_spec, obj=entry,
      message=f"Provenance state {spec_state!r} is explicitly declared.",
      measured=spec_state, limit=sorted(allowed_states),
    )

  # OCP-DCF-001: Port compatibility against declared ocp_base_unit
  base_unit = spec.get("ocp_base_unit") or props.get("ocp_base_unit")
  if isinstance(base_unit, str) and base_unit.strip():
    base_slug = base_unit.rstrip("/").split("/")[-1]
    if base_slug not in set(list_ocp_modules()):
      _add_finding(
        findings, rules,
        rule_id="OCP-DCF-001", status="fail", file=rel_spec, obj=entry,
        message=f"Declared ocp_base_unit {base_unit!r} does not resolve in ocp-pdk.",
        measured=base_slug, limit=list(list_ocp_modules()),
      )
    else:
      raw_map = spec.get("ocp_port_map") or props.get("ocp_port_map")
      port_map = {str(k): str(v) for k, v in raw_map.items()} if isinstance(raw_map, dict) and raw_map else None
      compat = check_port_compatibility(base_slug, mod_dir, port_map=port_map)
      if not compat["compatible"]:
        _add_finding(
          findings, rules,
          rule_id="OCP-DCF-001", status="fail", file=rel_spec, obj=entry,
          message=(
            f"Incompatible ports vs OCP base {base_slug}: "
            f"missing={compat['missing_ports']}, mismatched={compat['mismatched_ports']}"
          ),
          measured=compat, limit="compatible=True",
        )
      else:
        _add_finding(
          findings, rules,
          rule_id="OCP-DCF-001", status="pass", file=rel_spec, obj=entry,
          message=f"All ports compatible with OCP base cell {base_slug}.",
          measured=compat["checked_ports"], limit=base_slug,
        )

  is_rack = any(
    k in entry or k in str(props.get("form_factor", "")).lower()
    for k in ("rack", "orv3-frame", "orv3-hpr-frame")
  ) and not any(
    excl in entry or excl in str(props.get("form_factor", "")).lower()
    for excl in ("manifold", "tray", "busbar", "mt-diablo", "disaggregated power rack")
  )

  if is_rack:
    envelope = spec.get("envelope_m")
    if isinstance(envelope, list) and len(envelope) == 3 and _is_finite(envelope[0]):
      width = float(envelope[0])
      target_w = rules["OCP-ORV3-MECH-001"]["limits"]["rack_width_m"]
      tol = rules["OCP-ORV3-MECH-001"]["limits"]["width_tolerance_m"]
      mount_in = props.get("mounting_width_in")
      pitch_m = props.get("unit_pitch_m")
      mech_ok = abs(width - target_w) <= tol
      if mount_in is not None and mount_in != 21:
        mech_ok = False
      if pitch_m is not None and (not _is_finite(pitch_m) or abs(float(pitch_m) - 0.048) > 0.0005):
        mech_ok = False
      _add_finding(
        findings, rules,
        rule_id="OCP-ORV3-MECH-001",
        status="pass" if mech_ok else "fail",
        file=rel_spec, obj=entry,
        message=(
          f"Rack width {width:.3f} m (mount={mount_in}, pitch={pitch_m}) satisfies ORv3 21-inch / 48 mm OU."
          if mech_ok
          else f"Rack mechanical geometry violates ORv3 600 mm / 21-inch / 48 mm OU (width={width}, mount={mount_in}, pitch={pitch_m})."
        ),
        measured={"width_m": width, "mounting_width_in": mount_in, "unit_pitch_m": pitch_m},
        limit={"width_m": target_w, "mounting_width_in": 21, "unit_pitch_m": 0.048},
      )

    mass = spec.get("mass_kg", props.get("max_static_load_kg"))
    if _is_finite(mass):
      mass_val = float(mass)
      max_mass = (
        rules["OCP-ORV3-MECH-002"]["limits"]["hpr_max_mass_kg"]
        if "hpr" in entry or "hpr" in str(props.get("form_factor", "")).lower() or "mgx" in str(props.get("form_factor", "")).lower()
        else rules["OCP-ORV3-MECH-002"]["limits"]["base_max_mass_kg"]
      )
      _add_finding(
        findings, rules,
        rule_id="OCP-ORV3-MECH-002",
        status="pass" if mass_val <= max_mass else "fail",
        file=rel_spec, obj=entry,
        message=(
          f"Rack mass {mass_val:.1f} kg within ORv3 limit {max_mass:.1f} kg."
          if mass_val <= max_mass
          else f"Rack mass {mass_val:.1f} kg exceeds ORv3 limit {max_mass:.1f} kg."
        ),
        measured=mass_val, limit=max_mass,
      )

    front = clearances.get("front_service_m")
    rear = clearances.get("rear_manifold_and_backplane_m", clearances.get("rear_manifold_and_busbar_m", clearances.get("rear_service_m")))
    if _is_finite(front) and _is_finite(rear):
      ok = float(front) >= 1.2 - 1e-6 and float(rear) >= 1.2 - 1e-6
      _add_finding(
        findings, rules,
        rule_id="OCP-ORV3-MECH-003",
        status="pass" if ok else "fail",
        file=rel_spec, obj=entry,
        message=(
          f"Service clearances front={front} m, rear={rear} m meet >= 1.2 m."
          if ok
          else f"Service clearances front={front} m, rear={rear} m below ORv3 1.2 m minimum."
        ),
        measured={"front_m": front, "rear_m": rear}, limit={"min_m": 1.2},
      )

    top_c = clearances.get("top_cable_and_busway_m")
    if _is_finite(top_c):
      ok = float(top_c) >= 0.6 - 1e-6
      _add_finding(
        findings, rules,
        rule_id="OCP-ORV3-MECH-004",
        status="pass" if ok else "fail",
        file=rel_spec, obj=entry,
        message=(
          f"Top overhead clearance {top_c} m >= 0.6 m."
          if ok
          else f"Top overhead clearance {top_c} m < 0.6 m."
        ),
        measured=top_c, limit=0.6,
      )

    dc_v = props.get("internal_dc_bus_v")
    profile_str = str(spec.get("ocp_compliance_profile", "")).lower()
    is_800v = "800v" in profile_str or bool(props.get("supports_800v_hvdc"))
    if _is_finite(dc_v):
      dc_val = float(dc_v)
      if is_800v or dc_val >= 350.0:
        ok_hv = 780.0 <= dc_val <= 820.0
        _add_finding(
          findings, rules,
          rule_id="OCP-MTDIABLO-001",
          status="pass" if ok_hv else "fail",
          file=rel_spec, obj=entry,
          message=(
            f"Internal 800 VDC bus voltage {dc_val} V within [780, 820] V window."
            if ok_hv
            else f"Internal 800 VDC bus voltage {dc_val} V outside [780, 820] V window."
          ),
          measured=dc_val, limit=[780.0, 820.0],
        )
      else:
        max_bus = 54.0 if "54v" in profile_str else 51.0
        ok = 48.0 <= dc_val <= max_bus
        _add_finding(
          findings, rules,
          rule_id="OCP-ORV3-PWR-001",
          status="pass" if ok else "fail",
          file=rel_spec, obj=entry,
          message=(
            f"Internal DC bus voltage {dc_val} V within ORv3 48-{max_bus:g} V window."
            if ok
            else f"Internal DC bus voltage {dc_val} V outside ORv3 48-{max_bus:g} V window."
          ),
          measured=dc_val, limit=[48.0, max_bus],
        )

    shelves = params.get("power_shelf_count", {}).get("value", props.get("power_shelves"))
    shelf_kw = params.get("power_shelf_capacity_kw", {}).get("value")
    rack_kw = params.get("nominal_rack_power_kw", {}).get("value")
    if _is_finite(shelves) and _is_finite(shelf_kw) and _is_finite(rack_kw):
      n_minus_1_kw = (float(shelves) - 1.0) * float(shelf_kw)
      ok = n_minus_1_kw >= float(rack_kw) - 1e-6 and float(shelves) >= 2
      _add_finding(
        findings, rules,
        rule_id="OCP-ORV3-PWR-002",
        status="pass" if ok else "fail",
        file=rel_spec, obj=entry,
        message=(
          f"N+1 power shelf capacity {n_minus_1_kw:.1f} kW covers nominal rack {rack_kw:.1f} kW."
          if ok
          else f"N+1 power shelf capacity {n_minus_1_kw:.1f} kW is below nominal rack {rack_kw:.1f} kW."
        ),
        measured=n_minus_1_kw, limit=float(rack_kw),
      )

    # Liquid cooling rules on liquid-cooled racks
    if "tcs_supply" in root_comp.get("ports", {}) or "tcs_in_a" in root_comp.get("ports", {}):
      t_min = params.get("min_tcs_supply_c", {}).get("value")
      t_max = params.get("max_tcs_supply_c", {}).get("value", params.get("maximum_inlet_temperature", {}).get("value"))
      if _is_finite(t_min) and _is_finite(t_max):
        t_lo, t_hi = float(t_min), float(t_max)
        ok = t_lo <= t_hi and t_lo >= 25.0 and t_hi <= 45.0
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-THM-001",
          status="pass" if ok else "fail",
          file=rel_spec, obj=entry,
          message=(
            f"TCS supply temperature window [{t_min}, {t_max}] degC within [25, 45] degC."
            if ok
            else f"TCS supply temperature window [{t_min}, {t_max}] degC violates [25, 45] degC."
          ),
          measured=[t_min, t_max], limit=[25.0, 45.0],
        )

      leak = props.get("leak_detection")
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-CDU-002",
        status="pass" if isinstance(leak, str) and leak.strip() else "indeterminate",
        file=rel_spec, obj=entry,
        message=(
          f"Leak detection declared: {leak}"
          if isinstance(leak, str) and leak.strip()
          else "Rack liquid leak detection specification is missing."
        ),
        measured=leak, limit="non-empty leak_detection",
      )

  # Coupler / manifold operating vs working pressure rating check
  op_p = props.get("operating_pressure_kpa_g")
  if op_p is None and project_pressure_kpa_g is not None:
    op_p = project_pressure_kpa_g
  work_p = props.get("max_working_pressure_kpa_g", props.get("max_dynamic_pressure_kpa_g"))
  coupler_family = str(props.get("coupler_family", "")).lower()
  if _is_finite(op_p) and _is_finite(work_p):
    op_val, work_val = float(op_p), float(work_p)
    ok = op_val <= work_val
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-HYD-002",
      status="pass" if ok else "fail",
      file=rel_spec, obj=entry,
      message=(
        f"Coupler/manifold operating pressure {op_val} kPa(g) <= working rating {work_val} kPa(g)."
        if ok
        else f"Coupler/manifold operating pressure {op_val} kPa(g) exceeds working rating {work_val} kPa(g)."
      ),
      measured={"operating_kpa_g": op_val, "working_rating_kpa_g": work_val},
      limit=work_val,
    )
  elif _is_finite(work_p):
    work_val = float(work_p)
    if "uqd04-v2" in entry or "uqd04 v2" in coupler_family:
      min_req = 689.0
      limit_desc = ">= 689.0 kPa(g) (OCP UQD v2.0.0 Table 6)"
    elif "bmqc" in entry or "bmqc" in coupler_family:
      min_req = 344.7
      limit_desc = ">= 344.7 kPa(g) (ORv3 BMQC 50 psig)"
    else:
      min_req = 0.0
      limit_desc = "> 0 kPa(g)"
    if work_val < min_req - 1e-6 or (min_req == 0.0 and work_val <= 0.0):
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-HYD-002", status="fail", file=rel_spec, obj=entry,
        message=f"Coupler/manifold working pressure rating {work_val} kPa(g) below {limit_desc}.",
        measured=work_val, limit=limit_desc,
      )
    else:
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-HYD-002", status="indeterminate", file=rel_spec, obj=entry,
        message=f"Component working pressure rating {work_val} kPa(g) meets {limit_desc}, but project operating_pressure_kpa_g demand is missing.",
        measured={"working_rating_kpa_g": work_val}, limit=limit_desc,
      )

  # CDU approach check
  approach = props.get("nominal_approach_k")
  if _is_finite(approach) and ("cdu" in entry or "coolant-distribution" in entry):
    ok = float(approach) <= 5.0
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-CDU-001",
      status="pass" if ok else "fail",
      file=rel_spec, obj=entry,
      message=(
        f"CDU nominal approach {approach} K <= 5.0 K."
        if ok
        else f"CDU nominal approach {approach} K exceeds 5.0 K limit."
      ),
      measured=approach, limit=5.0,
    )

  # ORv3 HPR V2 72 kW shelf ripple & bandwidth governance (evaluate only when measurement evidence is supplied)
  if "measured_ripple_mvpp" in props:
    ripple = props.get("measured_ripple_mvpp")
    bw_mhz = props.get("ripple_measurement_bandwidth_mhz")
    res_load = props.get("steady_resistive_load")
    diff_probe = props.get("differential_probe")
    if (
      not _is_finite(ripple)
      or not _is_finite(bw_mhz)
      or float(bw_mhz) < 20.0 - 1e-9
      or res_load is False
      or diff_probe is False
    ):
      _add_finding(
        findings, rules,
        rule_id="OCP-HPRV2-PWR-001", status="indeterminate", file=rel_spec, obj=entry,
        message=f"HPR V2 ripple check requires >= 20 MHz bandwidth, steady resistive load, and differential probe (got bw={bw_mhz!r} MHz).",
        measured={"ripple_mvpp": ripple, "bandwidth_mhz": bw_mhz},
        limit={"max_ripple_mvpp_exclusive": 500.0, "min_bandwidth_mhz": 20.0},
      )
    else:
      r_val = float(ripple)
      ok = r_val < 500.0
      _add_finding(
        findings, rules,
        rule_id="OCP-HPRV2-PWR-001", status="pass" if ok else "fail", file=rel_spec, obj=entry,
        message=(
          f"HPR V2 output ripple {r_val:.1f} mVpp satisfies < 500 mVpp at {bw_mhz} MHz."
          if ok
          else f"HPR V2 output ripple {r_val:.1f} mVpp violates strict < 500 mVpp limit."
        ),
        measured={"ripple_mvpp": r_val, "bandwidth_mhz": float(bw_mhz)},
        limit={"max_ripple_mvpp_exclusive": 500.0, "min_bandwidth_mhz": 20.0},
      )

  # Mt. Diablo ±400V/800V DC module checks (Table 4 +/-0.5% steady-state band)
  if bool(props.get("supports_800v_hvdc")) or "no_load_diff_v" in props:
    nl_diff = props.get("no_load_diff_v")
    fl_diff = props.get("full_load_diff_v")
    gnd = props.get("grounding_scheme")
    settling_ms = props.get("settling_time_ms")
    if not (_is_finite(nl_diff) and _is_finite(fl_diff) and isinstance(gnd, str) and gnd.strip()):
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-001", status="indeterminate", file=rel_spec, obj=entry,
        message="Mt. Diablo HVDC module requires no_load_diff_v, full_load_diff_v, and grounding_scheme.",
      )
    else:
      ok = abs(float(nl_diff) - 820.0) <= 820.0 * 0.005 + 1e-9 and abs(float(fl_diff) - 800.0) <= 800.0 * 0.005 + 1e-9
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-001", status="pass" if ok else "fail", file=rel_spec, obj=entry,
        message=(
          f"Mt. Diablo no-load {nl_diff} V / full-load {fl_diff} V within Table 4 +/-0.5% band (grounding={gnd})."
          if ok
          else f"Mt. Diablo voltage ({nl_diff} V / {fl_diff} V) outside Table 4 +/-0.5% band (815.9..824.1 V / 796.0..804.0 V)."
        ),
        measured={"no_load_diff_v": float(nl_diff), "full_load_diff_v": float(fl_diff), "grounding_scheme": gnd},
        limit={"no_load_diff_v": [815.9, 824.1], "full_load_diff_v": [796.0, 804.0]},
      )
    if _is_finite(settling_ms):
      s_val = float(settling_ms)
      ok_s = s_val <= 3.0 + 1e-9
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-002", status="pass" if ok_s else "fail", file=rel_spec, obj=entry,
        message=(
          f"Mt. Diablo transient settling {s_val:.2f} ms <= 3.0 ms."
          if ok_s
          else f"Mt. Diablo transient settling {s_val:.2f} ms > 3.0 ms limit."
        ),
        measured=s_val, limit=3.0,
      )

  # Coupler family flow & qualification checks (separate operating_flow_lpm demand vs rated specification)
  if coupler_family in {"uqd04-v2", "orv3-bmqc"}:
    mates = props.get("qualified_mates")
    op_flow = props.get("operating_flow_lpm")
    if not isinstance(mates, list) or not mates:
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-COUPLER-001", status="indeterminate", file=rel_spec, obj=entry,
        message=f"Coupler {entry} missing qualified_mates list.",
      )
    elif coupler_family == "uqd04-v2":
      burst = props.get("min_burst_pressure_kpa_g")
      if not _is_finite(burst) or float(burst) < 2068.0 - 1e-6:
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="fail", file=rel_spec, obj=entry,
          message=f"UQD04 v2 burst rating {burst} kPa(g) < 2068.0 kPa(g) (Table 6).",
        )
      elif not _is_finite(op_flow):
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="indeterminate", file=rel_spec, obj=entry,
          message=f"UQD04 v2 {entry} lacks project operating_flow_lpm demand.",
        )
      else:
        flow_val = float(op_flow)
        sup_max = props.get("supplier_max_flow_lpm")
        max_lim = float(sup_max) if _is_finite(sup_max) else 6.44
        ok_c = flow_val <= max_lim + 1e-9
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="pass" if ok_c else "fail", file=rel_spec, obj=entry,
          message=(
            f"UQD04 v2 flow {flow_val} L/min <= {max_lim} L/min and burst {burst} kPa(g) >= 2068 kPa(g)."
            if ok_c
            else f"UQD04 v2 flow {flow_val} L/min exceeds limit {max_lim} L/min."
          ),
          measured={"flow_lpm": flow_val, "min_burst_kpa_g": burst},
          limit={"rated_flow_lpm": 6.44, "max_flow_lpm": max_lim, "min_burst_kpa_g": 2068.0},
        )
    else:
      if not _is_finite(op_flow):
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="indeterminate", file=rel_spec, obj=entry,
          message=f"ORv3 BMQC {entry} lacks project operating_flow_lpm demand.",
        )
      else:
        flow_val = float(op_flow)
        ok_c = flow_val <= 9.0 + 1e-9
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="pass" if ok_c else "fail", file=rel_spec, obj=entry,
          message=(
            f"ORv3 BMQC flow {flow_val} L/min <= 9.0 L/min (Table 9.8)."
            if ok_c
            else f"ORv3 BMQC flow {flow_val} L/min exceeds 9.0 L/min ceiling."
          ),
          measured={"flow_lpm": flow_val}, limit={"max_flow_lpm": 9.0},
        )

  # Liberty table check if present
  try:
    mod = load_pdk_module(mod_dir)
    if mod.liberty is not None:
      env = mod.liberty.operating_envelope
      coolant = env.get("coolant", env.get("fluid_secondary"))
      if isinstance(coolant, str):
        allowed_coolants = set(rules["OCP-LC-CDU-002"]["limits"]["allowed_coolants"])
        ok = coolant.lower() in allowed_coolants
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-CDU-002",
          status="pass" if ok else "fail",
          file=_relative_file(mod_dir / "assets" / "liberty.json", root),
          obj=entry,
          message=(
            f"Coolant chemistry {coolant!r} is qualified."
            if ok
            else f"Coolant chemistry {coolant!r} is not in {sorted(allowed_coolants)}."
          ),
          measured=coolant, limit=sorted(allowed_coolants),
        )
      if "liquid_cooling_fraction" in env and "air_cooling_fraction" in env:
        lf = float(env["liquid_cooling_fraction"])
        af = float(env["air_cooling_fraction"])
        ok = 0.7 <= lf <= 0.98 and abs((lf + af) - 1.0) <= 0.001
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-THM-002",
          status="pass" if ok else "fail",
          file=_relative_file(mod_dir / "assets" / "liberty.json", root),
          obj=entry,
          message=(
            f"Heat split liquid={lf:.2f} + air={af:.2f} = 1.00."
            if ok
            else f"Heat split liquid={lf:.2f}, air={af:.2f} violates closure/bounds."
          ),
          measured={"liquid": lf, "air": af}, limit={"sum": 1.0, "liquid_range": [0.7, 0.98]},
        )
  except Exception as error:
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-003",
      status="indeterminate",
      file=_relative_file(mod_dir / "assets" / "liberty.json", root),
      obj=entry,
      message=f"Failed to load Liberty operating envelope for {entry}: {error}",
    )


def _evaluate_intent(
  *,
  intent: dict[str, Any],
  file_rel: str,
  rules: dict[str, dict[str, Any]],
  findings: list[dict[str, Any]],
) -> None:
  rack = intent.get("rack", {}) if isinstance(intent.get("rack"), dict) else {}
  site = intent.get("site", {}) if isinstance(intent.get("site"), dict) else {}
  limits = intent.get("limits", {}) if isinstance(intent.get("limits"), dict) else {}
  thermal = intent.get("thermal", {}) if isinstance(intent.get("thermal"), dict) else {}

  # Rack width & mass
  width = rack.get("width_m")
  if width is None:
    _add_finding(
      findings, rules,
      rule_id="OCP-ORV3-MECH-001", status="indeterminate", file=file_rel, obj="rack.width_m",
      message="Missing rack.width_m in project intent/basis; cannot verify ORv3 600 mm width.",
    )
  else:
    w_val = float(width)
    ok = abs(w_val - 0.6) <= 0.005
    _add_finding(
      findings, rules,
      rule_id="OCP-ORV3-MECH-001", status="pass" if ok else "fail", file=file_rel, obj="rack.width_m",
      message=(
        f"Intent rack width {w_val:.3f} m conforms to ORv3 0.600 m."
        if ok
        else f"Intent rack width {w_val:.3f} m deviates from ORv3 0.600 m +/- 0.005 m."
      ),
      measured=w_val, limit=0.6,
    )

  mass = rack.get("mass_kg")
  depth = rack.get("depth_m")
  max_floor = site.get("max_floor_load_kpa")
  if mass is None or depth is None or max_floor is None:
    _add_finding(
      findings, rules,
      rule_id="OCP-ORV3-MECH-002", status="indeterminate", file=file_rel, obj="rack.mass_kg",
      message="Missing rack.mass_kg, rack.depth_m, or site.max_floor_load_kpa for ORv3 load check.",
    )
  else:
    m_val = float(mass)
    w_val = float(width or 0.6)
    d_val = float(depth)
    # Distributed bay load with standard 1.5x aisle allowance (rack footprint * 2.5) + 1.8 kPa floor/MEP
    bay_load_kpa = (m_val * 9.80665 / 1000.0) / max(0.2, w_val * d_val * 2.5) + 1.8
    ok = m_val <= 1800.0 and bay_load_kpa <= float(max_floor)
    _add_finding(
      findings, rules,
      rule_id="OCP-ORV3-MECH-002", status="pass" if ok else "fail", file=file_rel, obj="rack.mass_kg",
      message=(
        f"Rack mass {m_val:.1f} kg (<=1800 kg) and distributed load {bay_load_kpa:.2f} kPa <= {max_floor} kPa."
        if ok
        else f"Rack mass {m_val:.1f} kg or distributed load {bay_load_kpa:.2f} kPa exceeds ORv3/site limit ({max_floor} kPa)."
      ),
      measured={"mass_kg": m_val, "distributed_load_kpa": round(bay_load_kpa, 2)},
      limit={"max_mass_kg": 1800.0, "max_floor_load_kpa": max_floor},
    )

  # TCS supply temperature envelope
  tcs_set = thermal.get("tcs_supply_setpoint_c")
  tcs_max = thermal.get("max_tcs_supply_c")
  if tcs_set is None or tcs_max is None:
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-THM-001", status="indeterminate", file=file_rel, obj="thermal.tcs_supply_setpoint_c",
      message="Missing thermal.tcs_supply_setpoint_c or max_tcs_supply_c; cannot verify 25-45 degC envelope.",
    )
  else:
    t1, t2 = float(tcs_set), float(tcs_max)
    ok = 25.0 <= t1 <= 45.0 and 25.0 <= t2 <= 45.0 and t1 <= t2
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-THM-001", status="pass" if ok else "fail", file=file_rel, obj="thermal",
      message=(
        f"TCS supply setpoint {t1} degC / max {t2} degC within [25, 45] degC."
        if ok
        else f"TCS supply setpoint {t1} degC / max {t2} degC outside OCP [25, 45] degC envelope."
      ),
      measured={"setpoint_c": t1, "max_c": t2}, limit=[25.0, 45.0],
    )

  # TCS hydraulic drop
  max_dp = limits.get("max_tcs_dp_kpa")
  if max_dp is None:
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-HYD-001", status="indeterminate", file=file_rel, obj="limits.max_tcs_dp_kpa",
      message="Missing limits.max_tcs_dp_kpa; cannot verify secondary TCS pressure drop limit.",
    )
  else:
    dp_val = float(max_dp)
    ok = 0.0 < dp_val <= 240.0
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-HYD-001", status="pass" if ok else "fail", file=file_rel, obj="limits.max_tcs_dp_kpa",
      message=(
        f"TCS pressure drop budget {dp_val} kPa <= 240 kPa."
        if ok
        else f"TCS pressure drop budget {dp_val} kPa exceeds OCP 240 kPa ceiling."
      ),
      measured=dp_val, limit=240.0,
    )

  # Busway voltage drop & PUE
  vdrop = limits.get("max_busway_vdrop_pct")
  if vdrop is not None:
    v_val = float(vdrop)
    ok = 0.0 < v_val <= 2.5
    _add_finding(
      findings, rules,
      rule_id="OCP-ORV3-PWR-003", status="pass" if ok else "fail", file=file_rel, obj="limits.max_busway_vdrop_pct",
      message=(
        f"Busway voltage drop limit {v_val}% <= 2.5%."
        if ok
        else f"Busway voltage drop limit {v_val}% exceeds OCP 2.5%."
      ),
      measured=v_val, limit=2.5,
    )

  pue = limits.get("max_pue")
  if pue is None:
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-002", status="indeterminate", file=file_rel, obj="limits.max_pue",
      message="Missing limits.max_pue; cannot verify OCP DCF facility PUE envelope.",
    )
  else:
    p_val = float(pue)
    ok = 1.0 < p_val <= 1.35
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-002", status="pass" if ok else "fail", file=file_rel, obj="limits.max_pue",
      message=(
        f"Facility PUE target {p_val} <= 1.35."
        if ok
        else f"Facility PUE target {p_val} outside (1.0, 1.35]."
      ),
      measured=p_val, limit=1.35,
    )

  # Liquid cooling fraction & CDU N+1 sizing
  liq_racks = intent.get("liquid_rack_count")
  rack_kw = intent.get("rack_power_kw")
  liq_frac = intent.get("liquid_cooling_fraction")
  cdu_kw = thermal.get("cdu_rated_kw")
  if _is_finite(liq_racks) and _is_finite(rack_kw) and _is_finite(liq_frac):
    lf = float(liq_frac)
    ok_lf = 0.7 <= lf <= 0.98
    _add_finding(
      findings, rules,
      rule_id="OCP-LC-THM-002", status="pass" if ok_lf else "fail", file=file_rel, obj="liquid_cooling_fraction",
      message=(
        f"Liquid cooling fraction {lf:.2f} within [0.70, 0.98]; residual air fraction {1.0 - lf:.2f}."
        if ok_lf
        else f"Liquid cooling fraction {lf:.2f} outside OCP direct-to-chip range [0.70, 0.98]."
      ),
      measured=lf, limit=[0.7, 0.98],
    )
    if _is_finite(cdu_kw) and float(cdu_kw) > 0:
      total_liq = float(liq_racks) * float(rack_kw) * lf
      n_active = max(1, math.ceil(total_liq / float(cdu_kw)))
      n_required = n_active + 1
      installed_cdu = thermal.get("installed_cdu_count", thermal.get("cdu_count"))
      if installed_cdu is None:
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-CDU-001", status="indeterminate", file=file_rel, obj="thermal.cdu_count",
          message=(
            f"Total liquid load {total_liq:.1f} kW requires {n_required}x {float(cdu_kw):.0f} kW CDUs (N+1), "
            f"but thermal.cdu_count / installed_cdu_count is missing."
          ),
          measured={"total_liquid_kw": total_liq, "installed_cdu_count": None},
          limit={"required_cdu_total_n_plus_1": n_required, "cdu_rated_kw": float(cdu_kw)},
        )
      else:
        inst_val = int(installed_cdu)
        ok_cdu = inst_val >= n_required and (inst_val - 1) * float(cdu_kw) >= total_liq - 1e-6
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-CDU-001", status="pass" if ok_cdu else "fail", file=file_rel, obj="thermal.cdu_count",
          message=(
            f"Installed {inst_val}x {float(cdu_kw):.0f} kW CDUs cover {total_liq:.1f} kW with N+1 ({n_required} required)."
            if ok_cdu
            else f"Installed {inst_val}x {float(cdu_kw):.0f} kW CDUs insufficient for N+1 on {total_liq:.1f} kW ({n_required} required)."
          ),
          measured={"total_liquid_kw": total_liq, "installed_cdu_count": inst_val},
          limit={"required_cdu_total_n_plus_1": n_required, "cdu_rated_kw": float(cdu_kw)},
        )

  # Optional extended OCP 2025-2026 & NVIDIA sections in intent/basis
  hpr_v2 = intent.get("power_shelf_hpr_v2")
  if isinstance(hpr_v2, dict):
    ripple = hpr_v2.get("measured_ripple_mvpp")
    bw = hpr_v2.get("measurement_bandwidth_mhz")
    res_load = hpr_v2.get("steady_resistive_load")
    bw_lim = hpr_v2.get("bw_limiter_20mhz_enabled")
    diff_probe = hpr_v2.get("differential_probe")
    if (
      not _is_finite(ripple)
      or not _is_finite(bw)
      or float(bw) < 20.0 - 1e-9
      or res_load is not True
      or bw_lim is not True
      or diff_probe is not True
    ):
      _add_finding(
        findings, rules,
        rule_id="OCP-HPRV2-PWR-001", status="indeterminate", file=file_rel, obj="power_shelf_hpr_v2",
        message="ORv3 HPR V2 ripple requires measured_ripple_mvpp, measurement_bandwidth_mhz >= 20.0, bw_limiter_20mhz_enabled=true, differential_probe=true, and steady_resistive_load=true.",
        measured=hpr_v2, limit={"max_ripple_mvpp_exclusive": 500.0, "min_bandwidth_mhz": 20.0},
      )
    else:
      ok = float(ripple) < 500.0
      _add_finding(
        findings, rules,
        rule_id="OCP-HPRV2-PWR-001", status="pass" if ok else "fail", file=file_rel, obj="power_shelf_hpr_v2",
        message=(
          f"ORv3 HPR V2 ripple {float(ripple):.1f} mVpp < 500 mVpp at {bw} MHz."
          if ok
          else f"ORv3 HPR V2 ripple {float(ripple):.1f} mVpp >= 500 mVpp ceiling."
        ),
        measured={"ripple_mvpp": float(ripple), "bandwidth_mhz": float(bw)},
        limit={"max_ripple_mvpp_exclusive": 500.0, "min_bandwidth_mhz": 20.0},
      )

  hvdc = intent.get("mt_diablo_hvdc")
  if isinstance(hvdc, dict):
    nl_com = hvdc.get("no_load_rail_to_com_v")
    fl_com = hvdc.get("full_load_rail_to_com_v")
    nl_diff = hvdc.get("no_load_diff_v")
    fl_diff = hvdc.get("full_load_diff_v")
    gnd = hvdc.get("grounding_scheme")
    if not (_is_finite(nl_com) and _is_finite(fl_com) and _is_finite(nl_diff) and _is_finite(fl_diff) and isinstance(gnd, str) and gnd.strip()):
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-001", status="indeterminate", file=file_rel, obj="mt_diablo_hvdc",
        message="Mt. Diablo HVDC requires no_load/full_load rail-to-COM and differential voltages plus grounding_scheme.",
      )
    else:
      # OCP Mt. Diablo v1.0.0 Table 4 +/-0.5% steady-state band
      nl_tol = 410.0 * 0.005
      fl_tol = 400.0 * 0.005
      ok_v = (
        abs(float(nl_com) - 410.0) <= nl_tol + 1e-9
        and abs(float(fl_com) - 400.0) <= fl_tol + 1e-9
        and abs(float(nl_diff) - 820.0) <= 2.0 * nl_tol + 1e-9
        and abs(float(fl_diff) - 800.0) <= 2.0 * fl_tol + 1e-9
      )
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-001", status="pass" if ok_v else "fail", file=file_rel, obj="mt_diablo_hvdc",
        message=(
          f"Mt. Diablo bipolar rails ({nl_com}/{fl_com} V COM, {nl_diff}/{fl_diff} V diff) within Table 4 +/-0.5%."
          if ok_v
          else f"Mt. Diablo bipolar rails ({nl_com}/{fl_com} V COM, {nl_diff}/{fl_diff} V diff) violate Table 4 +/-0.5% band (796..804 V full-load, 815.9..824.1 V no-load)."
        ),
        measured=hvdc, limit={"no_load_diff_v": [815.9, 824.1], "full_load_diff_v": [796.0, 804.0]},
      )
    settling = hvdc.get("settling_time_ms")
    hold_ratio = hvdc.get("capacitive_holdup_ratio")
    if not (_is_finite(settling) and _is_finite(hold_ratio)):
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-002", status="indeterminate", file=file_rel, obj="mt_diablo_hvdc.settling_time_ms",
        message="Mt. Diablo transient check requires settling_time_ms and capacitive_holdup_ratio.",
      )
    else:
      ok_t = float(settling) <= 3.0 + 1e-9 and float(hold_ratio) >= 1.0 - 1e-9
      _add_finding(
        findings, rules,
        rule_id="OCP-MTDIABLO-002", status="pass" if ok_t else "fail", file=file_rel, obj="mt_diablo_hvdc",
        message=(
          f"Mt. Diablo settling {settling} ms <= 3.0 ms and hold-up ratio {hold_ratio} >= 1.0."
          if ok_t
          else f"Mt. Diablo settling {settling} ms or hold-up ratio {hold_ratio} violates §7.3.3."
        ),
        measured={"settling_time_ms": float(settling), "capacitive_holdup_ratio": float(hold_ratio)},
        limit={"max_settling_time_ms": 3.0, "min_hold_up_ratio": 1.0},
      )

  edpp_blk = intent.get("nvidia_edpp")
  if isinstance(edpp_blk, dict):
    edpp_kw = edpp_blk.get("peak_edpp_power_kw")
    bus_kw = edpp_blk.get("busway_provision_kw")
    fw_ver = edpp_blk.get("smoothing_firmware")
    obs_ramp = edpp_blk.get("observed_ramp_verified")
    if not (_is_finite(edpp_kw) and _is_finite(bus_kw) and isinstance(fw_ver, str) and fw_ver.strip() and obs_ramp is True):
      _add_finding(
        findings, rules,
        rule_id="OCP-NV-EDPP-001", status="indeterminate", file=file_rel, obj="nvidia_edpp",
        message="NVIDIA EDPp provisioning requires peak_edpp_power_kw, busway_provision_kw, smoothing_firmware, and observed_ramp_verified=true.",
      )
    else:
      ok_e = float(bus_kw) >= float(edpp_kw) - 1e-6
      _add_finding(
        findings, rules,
        rule_id="OCP-NV-EDPP-001", status="pass" if ok_e else "fail", file=file_rel, obj="nvidia_edpp",
        message=(
          f"Busway provision {bus_kw} kW >= rack EDPp {edpp_kw} kW (fw={fw_ver})."
          if ok_e
          else f"Busway provision {bus_kw} kW < rack EDPp {edpp_kw} kW."
        ),
        measured={"busway_provision_kw": float(bus_kw), "peak_edpp_power_kw": float(edpp_kw)},
        limit={"min_ratio": 1.0},
      )

  couplers_raw = intent.get("couplers") if isinstance(intent.get("couplers"), list) else (
    [intent["coupler"]] if isinstance(intent.get("coupler"), dict) else []
  )
  for c_idx, cpl in enumerate(couplers_raw):
    if not isinstance(cpl, dict):
      continue
    fam = str(cpl.get("family", "")).lower()
    flow = cpl.get("operating_flow_lpm")
    press = cpl.get("operating_pressure_kpa_g")
    mate_ok = cpl.get("mate_qualified")
    c_obj = str(cpl.get("id") or f"couplers[{c_idx}]")
    if mate_ok is not True or not (_is_finite(flow) and _is_finite(press)) or fam not in {"uqd04-v2", "orv3-bmqc"}:
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-COUPLER-001", status="indeterminate", file=file_rel, obj=c_obj,
        message=f"Coupler {c_obj} requires family (uqd04-v2/orv3-bmqc), operating_flow_lpm, operating_pressure_kpa_g, and mate_qualified=true.",
      )
    else:
      rated_f = 6.44 if fam == "uqd04-v2" else 9.0
      sup_max_f = cpl.get("supplier_max_flow_lpm")
      max_f = float(sup_max_f) if (fam == "uqd04-v2" and _is_finite(sup_max_f)) else rated_f
      comp_max_p = cpl.get("component_max_working_kpa_g")
      default_max_p = 689.0 if fam == "uqd04-v2" else 344.7
      max_p = min(default_max_p, float(comp_max_p)) if _is_finite(comp_max_p) else default_max_p
      if fam == "uqd04-v2" and float(flow) > rated_f + 1e-9 and not _is_finite(sup_max_f):
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="indeterminate", file=file_rel, obj=c_obj,
          message=f"Coupler {c_obj} (uqd04-v2) flow {flow} L/min exceeds Table 6 rated 6.44 L/min without explicit supplier_max_flow_lpm.",
        )
      else:
        ok_cp = float(flow) <= max_f + 1e-9 and float(press) <= max_p + 1e-9
        _add_finding(
          findings, rules,
          rule_id="OCP-LC-COUPLER-001", status="pass" if ok_cp else "fail", file=file_rel, obj=c_obj,
          message=(
            f"Coupler {c_obj} ({fam}) {flow} L/min <= {max_f} L/min and {press} kPa(g) <= {max_p} kPa(g)."
            if ok_cp
            else f"Coupler {c_obj} ({fam}) exceeds qualification limits (flow={flow}/{max_f}, p={press}/{max_p})."
          ),
          measured={"flow_lpm": float(flow), "pressure_kpa_g": float(press)},
          limit={"rated_flow_lpm": rated_f, "max_flow_lpm": max_f, "max_pressure_kpa_g": max_p},
        )

  chem = intent.get("coolant_chemistry")
  if isinstance(chem, dict):
    fluid = str(chem.get("fluid", "")).lower()
    ph = chem.get("ph")
    cl_ppm = chem.get("chloride_ppm")
    cond = chem.get("conductivity_us_cm")
    pg_pct = chem.get("pg_vol_pct")
    if not (_is_finite(ph) and _is_finite(cl_ppm) and _is_finite(cond) and ("pg" not in fluid or _is_finite(pg_pct))):
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-CHEM-001", status="indeterminate", file=file_rel, obj="coolant_chemistry",
        message="Coolant chemistry requires ph, chloride_ppm, conductivity_us_cm (and pg_vol_pct for glycol).",
      )
    else:
      max_cond = 2500.0 if "pg" in fluid else 100.0
      ok_ch = (
        8.0 <= float(ph) <= 10.5
        and float(cl_ppm) < 25.0
        and float(cond) <= max_cond
        and ("pg" not in fluid or 24.5 <= float(pg_pct) <= 29.5)
      )
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-CHEM-001", status="pass" if ok_ch else "fail", file=file_rel, obj="coolant_chemistry",
        message=(
          f"Coolant chemistry ({fluid}) meets OCP Table 4 bounds (pH={ph}, Cl={cl_ppm} ppm, cond={cond} uS/cm)."
          if ok_ch
          else f"Coolant chemistry ({fluid}) violates OCP Table 4 bounds (pH={ph}, Cl={cl_ppm} ppm, cond={cond} uS/cm, pg={pg_pct}%)."
        ),
        measured=chem,
        limit={"ph": [8.0, 10.5], "chloride_ppm_lt": 25.0, "pg_vol_pct": [24.5, 29.5]},
      )

  flush = intent.get("commissioning_flush")
  if isinstance(flush, dict):
    vols = flush.get("circulation_volumes")
    ntu = flush.get("turbidity_ntu")
    fresh = flush.get("sampled_after_last_rework")
    if not (_is_finite(vols) and _is_finite(ntu)) or fresh is not True:
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-FLUSH-001", status="indeterminate", file=file_rel, obj="commissioning_flush",
        message="Pre-commissioning flush requires circulation_volumes, turbidity_ntu, and sampled_after_last_rework=true.",
      )
    else:
      ok_fl = float(vols) >= 8.0 and float(ntu) < 5.0
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-FLUSH-001", status="pass" if ok_fl else "fail", file=file_rel, obj="commissioning_flush",
        message=(
          f"TCS flushing {vols} volumes >= 8 and turbidity {ntu} NTU < 5 NTU."
          if ok_fl
          else f"TCS flushing ({vols} volumes, {ntu} NTU) violates Table 8 / §4.4.1."
        ),
        measured={"circulation_volumes": float(vols), "turbidity_ntu": float(ntu)},
        limit={"min_volumes": 8.0, "max_turbidity_ntu_lt": 5.0},
      )

  two_phase = intent.get("two_phase_cooling")
  if isinstance(two_phase, dict):
    q_flux = two_phase.get("heat_flux_w_cm2")
    chf_lim = two_phase.get("qualified_chf_w_cm2")
    res_frac = two_phase.get("required_reserve_fraction", 0.2)
    map_cov = two_phase.get("map_covered")
    if map_cov is not True or not (_is_finite(q_flux) and _is_finite(chf_lim) and _is_finite(res_frac)):
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-TWOPHASE-001", status="indeterminate", file=file_rel, obj="two_phase_cooling",
        message="Two-phase cooling requires map_covered=true, heat_flux_w_cm2, and qualified_chf_w_cm2.",
      )
    else:
      ceiling = float(chf_lim) * (1.0 - float(res_frac))
      ok_2p = float(q_flux) <= ceiling + 1e-9
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-TWOPHASE-001", status="pass" if ok_2p else "fail", file=file_rel, obj="two_phase_cooling",
        message=(
          f"Two-phase heat flux {q_flux} W/cm2 <= CHF reserve ceiling {ceiling:.2f} W/cm2."
          if ok_2p
          else f"Two-phase heat flux {q_flux} W/cm2 > CHF reserve ceiling {ceiling:.2f} W/cm2."
        ),
        measured=float(q_flux), limit=ceiling,
      )

  ocp_ready = intent.get("ocp_ready")
  if isinstance(ocp_ready, dict):
    dh = ocp_ready.get("door_clear_height_m")
    dw = ocp_ready.get("door_clear_width_m")
    dock = ocp_ready.get("dock_capacity_kg")
    aligned = ocp_ready.get("meter_boundary_aligned")
    if not (_is_finite(dh) and _is_finite(dw) and _is_finite(dock)) or aligned is not True:
      _add_finding(
        findings, rules,
        rule_id="OCP-DCF-004", status="indeterminate", file=file_rel, obj="ocp_ready",
        message="OCP Ready check requires door_clear_height_m, door_clear_width_m, dock_capacity_kg, and meter_boundary_aligned=true.",
      )
    else:
      ok_r = float(dh) >= 2.6 - 1e-6 and float(dw) >= 1.2 - 1e-6 and float(dock) >= 2500.0 - 1e-6
      _add_finding(
        findings, rules,
        rule_id="OCP-DCF-004", status="pass" if ok_r else "fail", file=file_rel, obj="ocp_ready",
        message=(
          f"OCP Ready logistics & aligned metering verified (door {dw}x{dh} m, dock {dock} kg)."
          if ok_r
          else f"OCP Ready logistics criteria violated (door {dw}x{dh} m, dock {dock} kg)."
        ),
        measured=ocp_ready, limit={"min_height_m": 2.6, "min_width_m": 1.2, "min_dock_kg": 2500.0},
      )


_OCP_COMPLIANCE_PROFILES: dict[str, tuple[str, ...]] = {
  "orv3-hpr-v2": ("OCP-HPRV2-PWR-001",),
  "mt-diablo-hvdc": ("OCP-MTDIABLO-001", "OCP-MTDIABLO-002"),
  "nvidia-edpp": ("OCP-NV-EDPP-001",),
  "acs-liquid-cooling-v2": (
    "OCP-LC-COUPLER-001",
    "OCP-LC-CHEM-001",
    "OCP-LC-FLUSH-001",
    "OCP-LC-TWOPHASE-001",
  ),
  "ocp-ready-dcf": ("OCP-DCF-004",),
}


def _resolve_pdk_module_dir(root: Path, ref: str) -> Path | None:
  ref_path = Path(ref)
  candidates = [root / ref_path]
  for anc in root.parents:
    candidates.append(anc / ref_path)
  candidates.append(Path(__file__).resolve().parents[4] / ref_path)
  for cand in candidates:
    if cand.is_dir():
      return cand.resolve()
  return None


def evaluate_project_ocp_compliance(root: Path) -> dict[str, Any]:
  """Evaluate all applicable OCP rules against a TexSys project or package."""
  root = Path(root).expanduser().resolve()
  rules, ruleset_digest = load_ruleset()
  project = inspect_project(root)
  source_dir = root / (project.source if project else "src")

  findings: list[dict[str, Any]] = []
  evaluated_modules: list[str] = []
  seen_modules: set[str] = set()
  declared_required_rules: list[tuple[str, str]] = []

  project_pressure_kpa_g: float | None = None
  rack_geom_path = source_dir / "rack_geometry.json"
  if rack_geom_path.is_file():
    geom = json.loads(rack_geom_path.read_text(encoding="utf-8"))
    if isinstance(geom, dict):
      raw_p = geom.get("max_pressure_kpa_g")
      if not _is_finite(raw_p) and isinstance(geom.get("cdu"), dict):
        raw_p = geom["cdu"].get("nominal_supply_pressure_kpa_g")
      if _is_finite(raw_p):
        project_pressure_kpa_g = float(raw_p)

  local_imports: set[str] = set()
  if source_dir.is_dir():
    for sdl_file in source_dir.rglob("*.sdl.json"):
      try:
        local_doc = json.loads(sdl_file.read_text(encoding="utf-8"))
      except Exception:
        continue
      if isinstance(local_doc, dict) and isinstance(local_doc.get("imports"), dict):
        for imp_ref in local_doc["imports"].values():
          if isinstance(imp_ref, str) and imp_ref.strip():
            local_imports.add(imp_ref.strip())

    catalog = read_sdl_catalog(source_dir, root)
    for entry, _manifest in sorted(catalog.modules.items()):
      if entry.startswith("@") and not any(
        imp == entry or imp.startswith(entry + "/") for imp in local_imports
      ):
        continue
      sdl_doc = catalog.documents.get(entry)
      sdl_path = catalog.files.get(entry)
      if sdl_doc is None or sdl_path is None:
        continue
      mod_dir = sdl_path.parent
      spec_path = mod_dir / "assets" / "specification.json"
      if not spec_path.is_file():
        continue
      spec = json.loads(spec_path.read_text(encoding="utf-8"))
      if not _is_ocp_module(entry, spec):
        continue
      seen_modules.add(entry)
      seen_modules.add(mod_dir.name)
      evaluated_modules.append(entry)
      _evaluate_module(
        entry=entry,
        mod_dir=mod_dir,
        spec=spec,
        sdl_doc=sdl_doc,
        root=root,
        rules=rules,
        findings=findings,
        project_pressure_kpa_g=project_pressure_kpa_g,
      )

  # Inspect aidc.intent.json or ocp-basis.json if present
  for rel_name in ("aidc.intent.json", "ocp-basis.json"):
    candidate = source_dir / rel_name
    if candidate.is_file():
      file_rel = _relative_file(candidate, root)
      payload = json.loads(candidate.read_text(encoding="utf-8"))
      _evaluate_intent(
        intent=payload,
        file_rel=file_rel,
        rules=rules,
        findings=findings,
      )

      pdk_map = payload.get("pdk")
      if isinstance(pdk_map, dict):
        for _role_name, ref in sorted(pdk_map.items()):
          if not isinstance(ref, str) or not ref.strip():
            continue
          mod_dir = _resolve_pdk_module_dir(root, ref.strip())
          if mod_dir is None or mod_dir.name in seen_modules:
            continue
          spec_path = mod_dir / "assets" / "specification.json"
          sdl_path = mod_dir / f"{mod_dir.name}.sdl.json"
          if not spec_path.is_file() or not sdl_path.is_file():
            continue
          spec = json.loads(spec_path.read_text(encoding="utf-8"))
          if not _is_ocp_module(mod_dir.name, spec):
            continue
          sdl_doc = json.loads(sdl_path.read_text(encoding="utf-8"))
          seen_modules.add(mod_dir.name)
          evaluated_modules.append(mod_dir.name)
          _evaluate_module(
            entry=mod_dir.name,
            mod_dir=mod_dir,
            spec=spec,
            sdl_doc=sdl_doc,
            root=root,
            rules=rules,
            findings=findings,
          )

      profiles = payload.get("compliance_profiles")
      if isinstance(profiles, list):
        for prof in profiles:
          if not isinstance(prof, str) or prof not in _OCP_COMPLIANCE_PROFILES:
            _add_finding(
              findings, rules,
              rule_id="OCP-DCF-003",
              status="indeterminate",
              file=file_rel,
              obj="compliance_profiles",
              message=f"Unknown compliance profile {prof!r}; expected one of {sorted(_OCP_COMPLIANCE_PROFILES)}.",
              measured=prof,
              limit=sorted(_OCP_COMPLIANCE_PROFILES),
            )
          else:
            for req_rule in _OCP_COMPLIANCE_PROFILES[prof]:
              declared_required_rules.append((req_rule, file_rel))

      app_rules = payload.get("applicable_rules")
      if isinstance(app_rules, list):
        for req_rule in app_rules:
          if not isinstance(req_rule, str) or req_rule not in rules:
            _add_finding(
              findings, rules,
              rule_id="OCP-DCF-003",
              status="indeterminate",
              file=file_rel,
              obj="applicable_rules",
              message=f"Unknown rule ID {req_rule!r} declared in applicable_rules.",
              measured=req_rule,
            )
          else:
            declared_required_rules.append((req_rule, file_rel))

  # Inspect rack_geometry.json (e.g., tray hot-swap multiphysics)
  rack_geom_path = source_dir / "rack_geometry.json"
  if rack_geom_path.is_file():
    geom = json.loads(rack_geom_path.read_text(encoding="utf-8"))
    if isinstance(geom, dict) and _is_finite(geom.get("max_pressure_kpa_g")):
      p_val = float(geom["max_pressure_kpa_g"])
      ok = p_val <= 450.0
      _add_finding(
        findings, rules,
        rule_id="OCP-LC-HYD-002", status="pass" if ok else "fail",
        file=_relative_file(rack_geom_path, root), obj="max_pressure_kpa_g",
        message=(
          f"Transient coupler pressure bound {p_val} kPa(g) <= 450 kPa(g)."
          if ok
          else f"Transient coupler pressure bound {p_val} kPa(g) exceeds 450 kPa(g)."
        ),
        measured=p_val, limit=450.0,
      )

  evaluated_rule_ids = {f["rule_id"] for f in findings}
  for req_rule, file_rel in declared_required_rules:
    if req_rule in evaluated_rule_ids:
      continue
    _add_finding(
      findings, rules,
      rule_id=req_rule,
      status="indeterminate",
      file=file_rel,
      obj="compliance_profiles",
      message=f"Required rule {req_rule} declared by compliance_profiles/applicable_rules has no substantiating evidence.",
    )
    evaluated_rule_ids.add(req_rule)

  if not findings:
    _add_finding(
      findings, rules,
      rule_id="OCP-DCF-003",
      status="indeterminate",
      file="texsys.toml",
      obj=None,
      message="No OCP PDK modules, src/aidc.intent.json, or src/ocp-basis.json found to substantiate OCP compliance.",
    )

  counts = {
    "pass": sum(1 for f in findings if f["status"] == "pass"),
    "fail": sum(1 for f in findings if f["status"] == "fail"),
    "indeterminate": sum(1 for f in findings if f["status"] == "indeterminate"),
  }
  if counts["fail"] > 0:
    overall = "fail"
  elif counts["indeterminate"] > 0:
    overall = "indeterminate"
  else:
    overall = "pass"

  return {
    "schema_version": 1,
    "standard_package": "ocp-standards",
    "version": "0.1.0",
    "ruleset_digest": ruleset_digest,
    "status": overall,
    "evaluated_modules": evaluated_modules,
    "counts": counts,
    "findings": findings,
  }
