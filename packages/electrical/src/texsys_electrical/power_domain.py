"""Power Domain & Electrical Ancillaries solver (pandapower + TCC + IEEE 1584 + OCCT IFC4X3 + SimReady)."""

from __future__ import annotations

import math
import warnings
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pandapower as pp
import pandapower.shortcircuit as sc

from texsys.asset_tiers import evaluate_tolerance_chain, inspect_three_tier_module
from texsys.evidence import canonical_digest, write_json
from texsys.formal import _load_json
from texsys.dependencies import lock_project
from texsys.project import ProjectError
from .power_projection import load_study
from texsys.geometry import REPRESENTATION_ENGINEERING_BREP, validate_engineering_provenance
from texsys.providers import make_provider_namespace
from texsys.simready_adapter import export_simready_scene_bundle
from texsys_electrical.em_fem_ngsolve import (
  run_l3_em_thermal_fem,
  solver_available as ngsolve_available,
)
from texsys_electrical.protection import (
  Breaker,
  CircuitSection,
  FaultSource,
  Impedance,
  SourceCondition,
  check_radial_fault,
)


ELECTRICAL_CATEGORY_TO_IFC: dict[str, tuple[str, str | None, str]] = {
  "mv-switchgear": ("IfcElectricDistributionBoard", "SWITCHBOARD", "Pset_DistributionBoardOccurrence"),
  "lv-switchboard": ("IfcElectricDistributionBoard", "SWITCHBOARD", "Pset_DistributionBoardOccurrence"),
  "oil-transformer": ("IfcTransformer", "VOLTAGE", "Pset_TransformerOccurrence"),
  "dry-transformer": ("IfcTransformer", "VOLTAGE", "Pset_TransformerOccurrence"),
  "cable-tray": ("IfcCableCarrierSegment", "CABLELADDERSEGMENT", "Texsys_Power"),
  "power-cable": ("IfcCableSegment", "CABLESEGMENT", "Texsys_Power"),
  "busbar": ("IfcCableSegment", "BUSBARSEGMENT", "Texsys_Power"),
  "busbar-joint": ("IfcCableSegment", "CONDUCTORSEGMENT", "Texsys_Power"),
  "breaker-acb": ("IfcProtectiveDevice", "CIRCUITBREAKER", "Texsys_Power"),
  "breaker-mcb": ("IfcProtectiveDevice", "CIRCUITBREAKER", "Texsys_Power"),
  "arc-quencher": ("IfcProtectiveDevice", "ANTI_ARCING_DEVICE", "Texsys_Power"),
  "quick-connector": ("IfcSwitchingDevice", "SWITCHDISCONNECTOR", "Texsys_Power"),
  "insulation-firestop": ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Power"),
  "pebble-bed": ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Power"),
  "oil-containment": ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Power"),
  "power-shelf": ("IfcElectricDistributionBoard", "DISTRIBUTIONBOARD", "Texsys_Power"),
  "gpu-rack": ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Power"),
}


def _is_finite_num(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _req_num(
  obj: dict[str, Any],
  key: str,
  target: str,
  unresolved: list[dict[str, Any]],
  *,
  positive: bool = False,
  nonneg: bool = False,
  default: float | None = None,
) -> float | None:
  val = obj.get(key)
  if val is None and default is not None:
    val = default
  if not _is_finite_num(val):
    unresolved.append({"reason": "missing-or-nonfinite", "target": f"{target}.{key}", "message": f"{target}.{key} must be a finite number."})
    return None
  num = float(val)
  if positive and num <= 0.0:
    unresolved.append({"reason": "non-positive", "target": f"{target}.{key}", "message": f"{target}.{key} must be > 0 (got {num})."})
    return None
  if nonneg and num < 0.0:
    unresolved.append({"reason": "negative", "target": f"{target}.{key}", "message": f"{target}.{key} must be >= 0 (got {num})."})
    return None
  return num


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str) -> None:
  violations.append({"rule": rule, "domain": "POWER", "target": target, "message": message})


def _guid(seed: str) -> str:
  import ifcopenshell.guid

  return ifcopenshell.guid.compress(uuid5(NAMESPACE_URL, f"texsys-power:{seed}").hex)


def _discover_pdk_catalog(project_root: Path) -> dict[str, Path]:
  """Resolve the project's verified PDK closure plus project-owned overlays."""
  catalog: dict[str, Path] = {}
  locked = lock_project(project_root, check=True)
  search_roots = [pkg.root / "src/library/modules" for pkg in locked.packages]
  search_roots.append(project_root / "pdk-overlays")
  for base in search_roots:
    if not base.is_dir():
      continue
    for mod_dir in sorted(base.iterdir()):
      if mod_dir.is_dir() and (mod_dir / "module.toml").is_file():
        if mod_dir.name in catalog and base != project_root / "pdk-overlays":
          raise ProjectError(f"Ambiguous PDK slug {mod_dir.name}")
        catalog[mod_dir.name] = mod_dir
  return catalog


def _load_module_bundle(mod_dir: Path) -> dict[str, Any]:
  """Load SSOT specification, behavior, engineering geometry, simulation, liberty, and tcc."""
  assets = mod_dir / "assets"
  out: dict[str, Any] = {
    "slug": mod_dir.name,
    "module_dir": str(mod_dir),
    "tier_audit": inspect_three_tier_module(mod_dir),
    "specification": _load_json((assets / "specification.json").read_text(encoding="utf-8")) if (assets / "specification.json").is_file() else {},
    "behavior": _load_json((assets / "behavior.json").read_text(encoding="utf-8")) if (assets / "behavior.json").is_file() else {},
    "geometry_engineering": _load_json((assets / "geometry_engineering.json").read_text(encoding="utf-8")) if (assets / "geometry_engineering.json").is_file() else {},
    "simulation": _load_json((assets / "simulation.json").read_text(encoding="utf-8")) if (assets / "simulation.json").is_file() else {},
    "tcc": _load_json((assets / "tcc.json").read_text(encoding="utf-8")) if (assets / "tcc.json").is_file() else None,
    "liberty": _load_json((assets / "liberty.json").read_text(encoding="utf-8")) if (assets / "liberty.json").is_file() else None,
  }
  return out


def _collect_referenced_slugs(study: dict[str, Any]) -> list[str]:
  slugs: set[str] = set()
  for section in ("transformers", "branches", "cable_trays", "loads", "insulation_barriers"):
    for row in study.get(section, []) or []:
      if isinstance(row, dict) and row.get("module_slug"):
        slugs.add(str(row["module_slug"]))
      if isinstance(row, dict) and row.get("lap_joint_slug"):
        slugs.add(str(row["lap_joint_slug"]))
      if isinstance(row, dict) and row.get("quick_connector_slug"):
        slugs.add(str(row["quick_connector_slug"]))
  prot = study.get("protection_coordination") or {}
  for sec in prot.get("sections", []) or []:
    if isinstance(sec, dict) and sec.get("breaker_slug"):
      slugs.add(str(sec["breaker_slug"]))
  for scen in study.get("arc_flash_scenarios", []) or []:
    if isinstance(scen, dict) and scen.get("arc_quencher_slug"):
      slugs.add(str(scen["arc_quencher_slug"]))
  for cont in study.get("substation_containment", []) or []:
    if isinstance(cont, dict):
      if cont.get("pebble_bed_slug"):
        slugs.add(str(cont["pebble_bed_slug"]))
      if cont.get("oil_trench_slug"):
        slugs.add(str(cont["oil_trench_slug"]))
      for fs in cont.get("firestop_slugs", []) or []:
        slugs.add(str(fs))
  pulse = study.get("dc_bus_pulse") or {}
  if pulse.get("module_slug"):
    slugs.add(str(pulse["module_slug"]))
  layout = study.get("geometry_layout") or {}
  for ent in layout.get("entities", []) or []:
    if isinstance(ent, dict) and ent.get("module_slug"):
      slugs.add(str(ent["module_slug"]))
  return sorted(slugs)


def _bilinear_interp(axes: list[dict[str, Any]], values: list[list[float]], x_val: float, y_val: float) -> float:
  """Deterministic clamped bilinear interpolation on calibrated 2D Liberty tables."""
  xs = [float(v) for v in axes[0]["values"]]
  ys = [float(v) for v in axes[1]["values"]]
  x = min(max(x_val, xs[0]), xs[-1])
  y = min(max(y_val, ys[0]), ys[-1])
  ix = max(0, min(len(xs) - 2, next((i for i in range(len(xs) - 1) if xs[i] <= x <= xs[i + 1]), len(xs) - 2)))
  iy = max(0, min(len(ys) - 2, next((j for j in range(len(ys) - 1) if ys[j] <= y <= ys[j + 1]), len(ys) - 2)))
  tx = 0.0 if xs[ix + 1] == xs[ix] else (x - xs[ix]) / (xs[ix + 1] - xs[ix])
  ty = 0.0 if ys[iy + 1] == ys[iy] else (y - ys[iy]) / (ys[iy + 1] - ys[iy])
  q11 = float(values[ix][iy])
  q12 = float(values[ix][iy + 1])
  q21 = float(values[ix + 1][iy])
  q22 = float(values[ix + 1][iy + 1])
  return (1 - tx) * ((1 - ty) * q11 + ty * q12) + tx * ((1 - ty) * q21 + ty * q22)


def network_input_issues(study: dict) -> list[str]:
  problems = []
  inventory = {}
  for section in ("cable_trays", "branches", "buses", "transformers", "loads"):
    keys = [row.get("id") for row in study.get(section, [])]
    if any(not isinstance(key, str) or not key.strip() for key in keys) or len(set(keys)) != len(keys):
      problems.append(f"{section}: invalid or duplicate identity")
    inventory[section] = set(keys)
  for br in study.get("branches", []):
    key = br.get("id")
    n = br.get("parallel_runs", 1)
    if type(n) is not int or n < 1 or not _is_finite_num(br.get("length_m")) or br["length_m"] <= 0:
      problems.append(f"{key}: require positive length_m and integer parallel_runs")
    if br.get("kind", "cable") == "cable" and (study.get("cable_trays") or "tray_id" in br):
      if br.get("tray_id") not in inventory["cable_trays"]:
        problems.append(f"{key}: missing or unknown tray_id {br.get('tray_id')}")
  for tray in study.get("cable_trays", []):
    area = tray.get("usable_area_mm2", 84000)
    limit = tray.get("max_fill_ratio", 0.40)
    if not _is_finite_num(area) or area <= 0 or not _is_finite_num(limit) or not 0 < limit <= 1:
      problems.append(f"{tray.get('id')}: invalid tray area or fill limit")
  return problems


def _evaluate_pandapower_network(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  """Build and run pandapower AC load flow + IEC 60909 max/min short-circuit checks."""
  issues = network_input_issues(study)
  if issues:
    unresolved.extend({"reason": "invalid-network-reference", "target": "network", "message": m} for m in issues)
    return {"status": "indeterminate"}
  grid_cfg = study.get("utility_grid")
  buses_cfg = study.get("buses") or []
  trafos_cfg = study.get("transformers") or []
  branches_cfg = study.get("branches") or []
  loads_cfg = study.get("loads") or []
  trays_cfg = {str(t["id"]): t for t in (study.get("cable_trays") or []) if isinstance(t, dict) and t.get("id")}
  ambient_c = float(study.get("ambient_c", 35.0))

  if not isinstance(grid_cfg, dict) or not buses_cfg:
    unresolved.append({"reason": "missing-network", "target": "utility_grid", "message": "utility_grid and buses are required."})
    return {"status": "indeterminate"}

  net = pp.create_empty_network(sn_mva=10.0)
  bus_map: dict[str, int] = {}
  bus_vn: dict[str, float] = {}
  for row in buses_cfg:
    bid = str(row["id"])
    vn_kv = _req_num(row, "vn_kv", f"buses[{bid}]", unresolved, positive=True)
    if vn_kv is None:
      continue
    bus_map[bid] = int(pp.create_bus(net, vn_kv=vn_kv, name=bid))
    bus_vn[bid] = vn_kv

  slack_bus = str(grid_cfg.get("slack_bus") or buses_cfg[0]["id"])
  if slack_bus not in bus_map:
    unresolved.append({"reason": "invalid-slack-bus", "target": slack_bus, "message": f"Slack bus '{slack_bus}' not found."})
    return {"status": "indeterminate"}

  s_sc_max = float(grid_cfg.get("s_sc_max_mva", 350.0))
  s_sc_min = float(grid_cfg.get("s_sc_min_mva", 200.0))
  rx_max = float(grid_cfg.get("rx_max", 0.1))
  rx_min = float(grid_cfg.get("rx_min", 0.12))
  pp.create_ext_grid(
    net,
    bus=bus_map[slack_bus],
    vm_pu=float(grid_cfg.get("vm_pu", 1.0)),
    s_sc_max_mva=s_sc_max,
    s_sc_min_mva=s_sc_min,
    rx_max=rx_max,
    rx_min=rx_min,
  )

  trafo_indices: list[tuple[dict[str, Any], int]] = []
  for tr in trafos_cfg:
    tid = str(tr["id"])
    hv_id, lv_id = str(tr["hv_bus"]), str(tr["lv_bus"])
    if hv_id not in bus_map or lv_id not in bus_map:
      unresolved.append({"reason": "missing-trafo-bus", "target": tid, "message": f"Transformer {tid} references unknown bus."})
      continue
    mod_beh = (pdk.get(str(tr.get("module_slug", "")), {}) or {}).get("behavior", {})
    sn_mva = float(tr.get("sn_kva", mod_beh.get("sn_kva", 2500.0))) / 1000.0
    vk_pct = float(tr.get("uk_pct", mod_beh.get("uk_pct", 6.0)))
    pk_kw = float(tr.get("pk_kw", mod_beh.get("pk_kw", 22.0)))
    pfe_kw = float(tr.get("pfe_kw", mod_beh.get("p0_kw", 2.4)))
    vkr_pct = (pk_kw / (sn_mva * 1000.0)) * 100.0
    tidx = int(
      pp.create_transformer_from_parameters(
        net,
        hv_bus=bus_map[hv_id],
        lv_bus=bus_map[lv_id],
        sn_mva=sn_mva,
        vn_hv_kv=float(tr.get("vn_hv_kv", bus_vn[hv_id])),
        vn_lv_kv=float(tr.get("vn_lv_kv", bus_vn[lv_id])),
        vkr_percent=vkr_pct,
        vk_percent=vk_pct,
        pfe_kw=pfe_kw,
        i0_percent=float(tr.get("i0_percent", 0.5)),
        vector_group=str(tr.get("vector_group", "Dyn")),
        shift_degree=330,
        vk0_percent=vk_pct,
        vkr0_percent=vkr_pct,
        mag0_percent=100.0,
        mag0_rx=0.1,
        si0_hv_partial=0.9,
        name=tid,
      )
    )
    trafo_indices.append((tr, tidx))

  line_records: list[tuple[dict[str, Any], int]] = []
  for br in branches_cfg:
    brid = str(br["id"])
    fbus, tbus = str(br["from_bus"]), str(br["to_bus"])
    if fbus not in bus_map or tbus not in bus_map:
      unresolved.append({"reason": "missing-branch-bus", "target": brid, "message": f"Branch {brid} references unknown bus."})
      continue
    slug = str(br.get("module_slug", ""))
    mod = pdk.get(slug, {})
    beh = mod.get("behavior", {})
    spec_props = (mod.get("specification") or {}).get("properties", {})
    parallel_runs = max(1, int(br.get("parallel_runs", 1)))
    length_km = float(br.get("length_m", 20.0)) / 1000.0
    r_ohm_km = float(br.get("r_ohm_per_km", beh.get("r_ohm_per_km", beh.get("r_mohm_per_m", 0.095))))
    x_ohm_km = float(br.get("x_ohm_per_km", beh.get("x_ohm_per_km", beh.get("x_mohm_per_m", 0.080))))
    base_amp = float(br.get("base_ampacity_a", beh.get("base_ampacity_a", beh.get("rated_a", spec_props.get("rated_a", 525.0)))))
    max_i_ka = (base_amp * parallel_runs) / 1000.0
    lidx = int(
      pp.create_line_from_parameters(
        net,
        from_bus=bus_map[fbus],
        to_bus=bus_map[tbus],
        length_km=length_km,
        r_ohm_per_km=r_ohm_km / parallel_runs,
        x_ohm_per_km=x_ohm_km / parallel_runs,
        c_nf_per_km=float(br.get("c_nf_per_km", 280.0)) * parallel_runs,
        max_i_ka=max_i_ka,
        endtemp_degree=250.0,
        name=brid,
      )
    )
    line_records.append((br, lidx))

  total_load_kw = 0.0
  for ld in loads_cfg:
    bid = str(ld["bus"])
    if bid not in bus_map:
      unresolved.append({"reason": "missing-load-bus", "target": str(ld.get("id", bid)), "message": f"Load bus {bid} missing."})
      continue
    p_kw = float(ld.get("p_kw", 0.0))
    pf = min(1.0, max(0.5, float(ld.get("pf", 0.95))))
    q_kvar = p_kw * math.tan(math.acos(pf))
    total_load_kw += p_kw
    pp.create_load(net, bus=bus_map[bid], p_mw=p_kw / 1000.0, q_mvar=q_kvar / 1000.0, name=str(ld["id"]))

  with warnings.catch_warnings():
    warnings.filterwarnings("ignore", category=FutureWarning, module="pandapower")
    pp.runpp(net, numba=False)
    sc.calc_sc(net, case="max", fault="3ph", ip=True, ith=True)
    max_sc_df = net.res_bus_sc.copy()
    sc.calc_sc(net, case="min", fault="3ph", ip=True, ith=True)
    min_sc_df = net.res_bus_sc.copy()

  bus_results: dict[str, Any] = {}
  for row in buses_cfg:
    bid = str(row["id"])
    bidx = bus_map[bid]
    vm_pu = round(float(net.res_bus.at[bidx, "vm_pu"]), 5)
    vmin = float(row.get("vmin_pu", 0.95))
    vmax = float(row.get("vmax_pu", 1.05))
    ikss_max = round(float(max_sc_df.at[bidx, "ikss_ka"]), 4)
    ip_max = round(float(max_sc_df.at[bidx, "ip_ka"]), 4)
    ikss_min = round(float(min_sc_df.at[bidx, "ikss_ka"]), 4)
    bus_results[bid] = {
      "vn_kv": bus_vn[bid],
      "vm_pu": vm_pu,
      "vmin_pu": vmin,
      "vmax_pu": vmax,
      "ikss_max_ka": ikss_max,
      "ip_max_ka": ip_max,
      "ikss_min_ka": ikss_min,
    }
    if vm_pu < vmin or vm_pu > vmax:
      _add_violation(
        violations,
        "PWR-VDROP-001",
        bid,
        f"Bus {bid} voltage {vm_pu:.4f} pu outside permitted range [{vmin:.3f}, {vmax:.3f}] pu.",
      )
    sw_slug = str(row.get("switchgear_slug", ""))
    if sw_slug and sw_slug in pdk:
      sw_beh = pdk[sw_slug]["behavior"]
      icu_ka = float(row.get("icu_ka", sw_beh.get("icu_ka", sw_beh.get("icw_1s_ka", 1e9))))
      ip_rated_ka = float(row.get("ip_ka", sw_beh.get("ip_ka", 1e9)))
      if ikss_max > icu_ka:
        _add_violation(
          violations,
          "PWR-SC-ICU-001",
          bid,
          f"Bus {bid} 3-ph short-circuit Ik''={ikss_max:.2f} kA exceeds switchgear Icu/Icw={icu_ka:.2f} kA.",
        )
      if ip_max > ip_rated_ka:
        _add_violation(
          violations,
          "PWR-SC-ICU-001",
          bid,
          f"Bus {bid} peak short-circuit ip={ip_max:.2f} kA exceeds rated ip={ip_rated_ka:.2f} kA.",
        )

  trafo_results: dict[str, Any] = {}
  total_losses_mw = 0.0
  for tr, tidx in trafo_indices:
    tid = str(tr["id"])
    loading = round(float(net.res_trafo.at[tidx, "loading_percent"]), 3)
    pl_mw = float(net.res_trafo.at[tidx, "pl_mw"])
    total_losses_mw += pl_mw
    max_loading = float(tr.get("max_loading_pct", 100.0))
    trafo_results[tid] = {"loading_percent": loading, "losses_kw": round(pl_mw * 1000.0, 3)}
    if loading > max_loading:
      _add_violation(
        violations,
        "PWR-VDROP-001",
        tid,
        f"Transformer {tid} loading {loading:.2f}% exceeds limit {max_loading:.1f}%.",
      )

  tray_fill_mm2: dict[str, float] = {tid: 0.0 for tid in trays_cfg}
  branch_results: dict[str, Any] = {}
  for br, lidx in line_records:
    brid = str(br["id"])
    kind = str(br.get("kind", "cable"))
    slug = str(br.get("module_slug", ""))
    mod = pdk.get(slug, {})
    beh = mod.get("behavior", {})
    spec_props = (mod.get("specification") or {}).get("properties", {})
    lib = mod.get("liberty")

    i_actual_a = round(float(net.res_line.at[lidx, "i_ka"]) * 1000.0, 2)
    pl_mw = float(net.res_line.at[lidx, "pl_mw"])
    total_losses_mw += pl_mw
    parallel_runs = max(1, int(br.get("parallel_runs", 1)))
    base_amp = float(br.get("base_ampacity_a", beh.get("base_ampacity_a", beh.get("rated_a", spec_props.get("rated_a", 525.0)))))
    derating = float(br.get("derating_factor", 1.0))
    if lib and kind == "cable" and "derating_factor" in (lib.get("outputs") or {}) and "derating_factor" not in br:
      grouping = int(br.get("tray_grouping_layers", 2))
      derating = _bilinear_interp(lib["axes"], lib["outputs"]["derating_factor"]["values"], float(ambient_c), float(grouping))
    allowed_a = round(base_amp * parallel_runs * derating, 2)

    rec: dict[str, Any] = {"kind": kind, "current_a": i_actual_a, "allowed_a": allowed_a, "losses_kw": round(pl_mw * 1000.0, 3)}

    if kind == "cable":
      if i_actual_a > allowed_a:
        _add_violation(
          violations,
          "PWR-CABLE-AMPACITY-001",
          brid,
          f"Cable {brid} load current {i_actual_a:.1f} A exceeds derated ampacity {allowed_a:.1f} A.",
        )
      od_mm = float(br.get("outer_diameter_mm", spec_props.get("outer_diameter_mm", 48.0)))
      bend_factor = float(br.get("min_bend_radius_factor", beh.get("min_bend_radius_factor", 12.0)))
      req_bend_mm = round(bend_factor * od_mm, 2)
      actual_bend_mm = float(br.get("actual_bend_radius_mm", req_bend_mm))
      rec["required_bend_radius_mm"] = req_bend_mm
      rec["actual_bend_radius_mm"] = actual_bend_mm
      if actual_bend_mm < req_bend_mm - 1e-6:
        _add_violation(
          violations,
          "PWR-CABLE-BEND-001",
          brid,
          f"Cable {brid} bend radius {actual_bend_mm:.1f} mm < required {req_bend_mm:.1f} mm ({bend_factor:.1f}x OD).",
        )
      # Adiabatic thermal short-circuit withstand at sending bus
      sec_mm2 = float(br.get("section_mm2", beh.get("section_mm2", 240.0)))
      k_th = float(br.get("k_thermal", beh.get("k_thermal", 143.0)))
      clear_s = float(br.get("fault_clear_s", 0.2))
      i_th_limit_ka = round((k_th * sec_mm2 * parallel_runs) / (1000.0 * math.sqrt(max(clear_s, 0.001))), 3)
      bus_ik = bus_results[str(br["from_bus"])]["ikss_max_ka"]
      rec["adiabatic_ith_ka"] = i_th_limit_ka
      if bus_ik > i_th_limit_ka:
        _add_violation(
          violations,
          "PWR-SC-ICU-001",
          brid,
          f"Cable {brid} adiabatic short-circuit capacity {i_th_limit_ka:.2f} kA < fault Ik''={bus_ik:.2f} kA.",
        )
      tray_id = str(br.get("tray_id", ""))
      if tray_id in tray_fill_mm2:
        tray_fill_mm2[tray_id] += parallel_runs * math.pi * ((od_mm / 2.0) ** 2)

    elif kind == "busbar":
      load_frac = min(1.5, max(0.0, i_actual_a / max(allowed_a, 1.0)))
      temp_rise_k = 0.0
      if lib and "temp_rise_k" in (lib.get("outputs") or {}):
        temp_rise_k = _bilinear_interp(lib["axes"], lib["outputs"]["temp_rise_k"]["values"], load_frac, ambient_c)
      else:
        temp_rise_k = 60.0 * (load_frac ** 1.8)
      lap_slug = str(br.get("lap_joint_slug", ""))
      lap_count = int(br.get("lap_joint_count", 0))
      lap_delta_k = 0.0
      if lap_count > 0:
        lap_beh = (pdk.get(lap_slug, {}) or {}).get("behavior", {})
        r_uohm = float(br.get("lap_contact_uohm", lap_beh.get("contact_resistance_uohm", 4.2)))
        w_joint = (i_actual_a ** 2) * (r_uohm * 1e-6)
        lap_delta_k = min(20.0, w_joint * 0.25)
      total_rise_k = round(temp_rise_k + lap_delta_k, 2)
      max_rise_k = float(br.get("max_temp_rise_k", spec_props.get("max_temp_rise_k", 65.0)))
      rec["temp_rise_k"] = total_rise_k
      rec["max_temp_rise_k"] = max_rise_k
      if total_rise_k > max_rise_k or (ambient_c + total_rise_k) > 105.0:
        _add_violation(
          violations,
          "PWR-BUSBAR-THERMAL-001",
          brid,
          f"Busbar {brid} temperature rise {total_rise_k:.1f} K (T={ambient_c + total_rise_k:.1f} C) exceeds {max_rise_k:.1f} K / 105 C.",
        )

    branch_results[brid] = rec

  tray_results: dict[str, Any] = {}
  for tid, tray in trays_cfg.items():
    tmod = pdk.get(str(tray.get("module_slug", "")), {})
    tprops = (tmod.get("specification") or {}).get("properties", {})
    usable_mm2 = float(tray.get("usable_area_mm2", tprops.get("usable_area_mm2", 84000.0)))
    max_fill = float(tray.get("max_fill_ratio", tprops.get("max_fill_ratio", 0.40)))
    raw_fill = tray_fill_mm2[tid] / usable_mm2
    fill_ratio = round(raw_fill, 4)
    tray_results[tid] = {"cable_area_mm2": round(tray_fill_mm2[tid], 1), "usable_area_mm2": usable_mm2, "fill_ratio": fill_ratio, "max_fill_ratio": max_fill}
    if raw_fill > max_fill:
      _add_violation(
        violations,
        "PWR-TRAY-FILL-001",
        tid,
        f"Cable tray {tid} fill ratio {fill_ratio:.3f} exceeds NEC/GB limit {max_fill:.2f}.",
      )

  return {
    "status": "evaluated",
    "buses": bus_results,
    "transformers": trafo_results,
    "branches": branch_results,
    "trays": tray_results,
    "total_load_kw": round(total_load_kw, 2),
    "total_losses_kw": round(total_losses_mw * 1000.0, 2),
  }


def _evaluate_tcc_protection(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  """Run radial time-current selectivity verification via texsys_electrical.protection."""
  cfg = study.get("protection_coordination")
  if not isinstance(cfg, dict):
    unresolved.append({"reason": "missing-protection", "target": "protection_coordination", "message": "Missing protection_coordination spec."})
    return {"status": "indeterminate"}

  src_kv = float(cfg.get("source_kv", 10.0))
  fault_kv = float(cfg.get("fault_kv", 0.4))
  z_max = cfg.get("source_z_max_ohm") or {"r": 0.008, "x": 0.08}
  z_min = cfg.get("source_z_min_ohm") or {"r": 0.015, "x": 0.14}
  fault_source = FaultSource(
    voltage_kv=src_kv,
    minimum=SourceCondition(impedance=Impedance(float(z_min["r"]), float(z_min["x"])), voltage_factor=float(cfg.get("c_min", 0.95))),
    maximum=SourceCondition(impedance=Impedance(float(z_max["r"]), float(z_max["x"])), voltage_factor=float(cfg.get("c_max", 1.1))),
  )
  sections_list: list[CircuitSection] = []
  for row in cfg.get("sections", []) or []:
    slug = str(row.get("breaker_slug", ""))
    tcc_doc = (pdk.get(slug, {}) or {}).get("tcc")
    if not isinstance(tcc_doc, dict):
      unresolved.append({"reason": "missing-tcc-curve", "target": str(row.get("name", slug)), "message": f"Breaker {slug} missing assets/tcc.json."})
      continue
    curve_tuples = tuple((float(pt[0]), float(pt[1]), float(pt[2])) for pt in tcc_doc["curve"])
    brk = Breaker(
      voltage_kv=float(row.get("breaker_voltage_kv", tcc_doc["voltage_kv"])),
      interrupt_ka=float(row.get("breaker_interrupt_ka", tcc_doc["interrupt_ka"])),
      curve=curve_tuples,
    )
    sections_list.append(
      CircuitSection(
        identity=str(row["name"]),
        reference_kv=float(row.get("reference_kv", fault_kv)),
        impedance=Impedance(float(row.get("r_ohm", 0.0)), float(row.get("x_ohm", 0.0))),
        breaker=brk,
      )
    )
  if len(sections_list) < 2:
    unresolved.append({"reason": "insufficient-sections", "target": "protection_coordination", "message": "At least 2 circuit sections needed for TCC selectivity."})
    return {"status": "indeterminate"}

  res = check_radial_fault(
    fault_source,
    fault_kv,
    tuple(sections_list),
    primary_max_clear_s=float(cfg.get("primary_max_clear_s", 0.1)),
    backup_max_clear_s=float(cfg.get("backup_max_clear_s", 0.5)),
    grading_s=float(cfg.get("grading_s", 0.12)),
  )
  if res["status"] != "pass":
    failed_checks = [k for k, v in res.get("checks", {}).items() if not v]
    _add_violation(
      violations,
      "PWR-TCC-SELECTIVITY-001",
      "protection_coordination",
      f"Radial TCC selectivity / clearing failed ({', '.join(failed_checks)}); grading={res.get('grading')}.",
    )
  return res


def _evaluate_arc_flash_scenarios(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
  """Compute IEEE 1584 AC and Ammerman 800V DC arc-flash incident energy (cal/cm^2)."""
  results: list[dict[str, Any]] = []
  for scen in study.get("arc_flash_scenarios", []) or []:
    sid = str(scen["id"])
    voltage_v = float(scen["voltage_v"])
    i_bf_ka = float(scen["bolted_fault_ka"])
    dist_mm = max(150.0, float(scen.get("working_distance_mm", 455.0)))
    max_cal = float(scen.get("max_incident_cal_cm2", 8.0))
    quencher_slug = str(scen.get("arc_quencher_slug", ""))
    quencher_active = bool(scen.get("arc_quencher_active", False))
    clear_s = float(scen.get("electrode_clear_time_s", 0.12))
    if quencher_active and quencher_slug in pdk:
      q_beh = pdk[quencher_slug].get("behavior", {})
      clear_s = min(clear_s, float(q_beh.get("clear_time_s", 0.0035)))

    system_kind = str(scen.get("system_kind", "ac")).lower()
    if system_kind == "dc":
      # Ammerman maximum-power DC arc model: P_arc_max = 0.25 * V_sys * I_bf
      p_arc_mw = 0.25 * (voltage_v / 1000.0) * i_bf_ka
      e_j_cm2 = (p_arc_mw * 1e6 * clear_s) / (4.0 * math.pi * ((dist_mm / 10.0) ** 2))
      enclosure_mult = float(scen.get("enclosure_multiplier", 2.0))
      incident_cal_cm2 = round((e_j_cm2 * enclosure_mult) / 4.184, 3)
    else:
      # Simplified IEEE 1584-2018 empirical approximation calibrated for VCB/HCB LV/MV
      gap_mm = float(scen.get("gap_mm", 32.0))
      kv = voltage_v / 1000.0
      i_arc_ka = 0.62 * i_bf_ka * (kv / max(kv, 0.4)) * ((32.0 / max(gap_mm, 13.0)) ** 0.08)
      e_j_cm2 = 3.8 * (i_arc_ka ** 1.08) * (clear_s / 0.2) * ((610.0 / dist_mm) ** 1.473)
      incident_cal_cm2 = round(e_j_cm2 / 4.184, 3)

    row = {
      "id": sid,
      "system_kind": system_kind,
      "voltage_v": voltage_v,
      "bolted_fault_ka": i_bf_ka,
      "clear_time_s": round(clear_s, 5),
      "arc_quencher_active": quencher_active,
      "incident_energy_cal_cm2": incident_cal_cm2,
      "max_incident_cal_cm2": max_cal,
    }
    results.append(row)
    if incident_cal_cm2 > max_cal:
      _add_violation(
        violations,
        "PWR-ARC-FLASH-001",
        sid,
        f"Arc-flash incident energy {incident_cal_cm2:.2f} cal/cm^2 (t={clear_s:.4f}s) exceeds threshold {max_cal:.2f} cal/cm^2.",
      )
  return results


def _evaluate_gpu_pulse_transient(
  study: dict[str, Any],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Discrete RLC + droop transient simulation for GPU AI training step-load pulse."""
  cfg = study.get("dc_bus_pulse")
  if not isinstance(cfg, dict):
    return {"status": "skipped"}

  v_nom = float(cfg.get("bus_nominal_v", 800.0))
  p_step_w = float(cfg.get("load_step_kw", 250.0)) * 1000.0
  slew_s = max(1e-4, float(cfg.get("slew_ms", 2.0)) / 1000.0)
  l_h = float(cfg.get("inductance_uh", 4.0)) * 1e-6
  c_f = float(cfg.get("capacitance_mf", 18.0)) * 1e-3
  r_esr = float(cfg.get("source_esr_mohm", 8.0)) * 1e-3
  min_v = float(cfg.get("min_bus_v", v_nom * 0.94))
  max_v = float(cfg.get("max_bus_v", v_nom * 1.06))
  n_shelves = max(1, int(cfg.get("shelf_count", 1)))

  i_step_total = p_step_w / v_nom
  di_dt = (i_step_total / n_shelves) / slew_s
  dt = 0.0001
  steps = max(20, int(0.02 / dt))
  i_src = 0.0
  v_cap = v_nom
  v_min_seen = v_nom
  v_max_seen = v_nom
  tau_src = 0.0025

  for k in range(steps):
    t = k * dt
    i_load = i_step_total * min(1.0, t / slew_s)
    # Power shelf droop regulator tracks i_load with response tau_src
    i_src += ((i_load - i_src) / tau_src) * dt
    v_cap += ((i_src - i_load) / max(c_f, 1e-6)) * dt
    dv_ind = -l_h * di_dt if t <= slew_s else 0.0
    v_bus = v_cap - (i_load * r_esr) + dv_ind * 0.05
    v_min_seen = min(v_min_seen, v_bus)
    v_max_seen = max(v_max_seen, v_bus)

  v_min_seen = round(v_min_seen, 2)
  v_max_seen = round(v_max_seen, 2)
  if v_min_seen < min_v:
    _add_violation(
      violations,
      "PWR-GPU-PULSE-001",
      "dc_bus_pulse",
      f"GPU sync pulse transient voltage droop Vmin={v_min_seen:.2f} V < min allowable {min_v:.2f} V.",
    )
  if v_max_seen > max_v:
    _add_violation(
      violations,
      "PWR-GPU-PULSE-001",
      "dc_bus_pulse",
      f"GPU sync pulse overshoot Vmax={v_max_seen:.2f} V > max allowable {max_v:.2f} V.",
    )
  return {
    "bus_nominal_v": v_nom,
    "load_step_kw": float(cfg.get("load_step_kw", 250.0)),
    "v_min_transient_v": v_min_seen,
    "v_max_transient_v": v_max_seen,
    "min_bus_v": min_v,
    "max_bus_v": max_v,
  }


def _evaluate_containment_and_insulation(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Verify oil-transformer pebble bed, oil containment trench, and insulation/firestop barriers."""
  cont_rows: list[dict[str, Any]] = []
  for row in study.get("substation_containment", []) or []:
    tid = str(row["transformer_id"])
    pb_props = ((pdk.get(str(row.get("pebble_bed_slug", "")), {}) or {}).get("specification") or {}).get("properties", {})
    tr_props = ((pdk.get(str(row.get("oil_trench_slug", "")), {}) or {}).get("specification") or {}).get("properties", {})

    thk_mm = float(row.get("pebble_bed_thickness_mm", pb_props.get("bed_thickness_mm", 260.0)))
    d_min = float(row.get("pebble_d_min_mm", pb_props.get("pebble_diameter_min_mm", 50.0)))
    d_max = float(row.get("pebble_d_max_mm", pb_props.get("pebble_diameter_max_mm", 80.0)))
    porosity = float(row.get("pebble_void_porosity", pb_props.get("void_porosity", 0.42)))
    if thk_mm < 250.0 or d_min < 50.0 or d_max > 80.0 or porosity < 0.35:
      _add_violation(
        violations,
        "PWR-OIL-PEBBLE-001",
        tid,
        f"Transformer {tid} pebble bed (h={thk_mm}mm, d={d_min}-{d_max}mm, porosity={porosity:.2f}) fails GB 50059/NFPA 850 (>=250mm, 50-80mm, porosity>=0.35).",
      )

    oil_m3 = float(row.get("oil_volume_m3", 1.45))
    trench_m3 = float(row.get("trench_effective_volume_m3", tr_props.get("effective_volume_m3", 2.1)))
    req_m3 = round(oil_m3 * 1.1, 3)
    drain_dn = float(row.get("oil_drain_pipe_dn_mm", 150.0))
    if trench_m3 < req_m3 or drain_dn < 150.0:
      _add_violation(
        violations,
        "PWR-OIL-CONTAINMENT-001",
        tid,
        f"Oil trench for {tid} volume {trench_m3:.2f} m3 (DN{drain_dn:.0f}) < required {req_m3:.2f} m3 (110% of {oil_m3:.2f} m3 oil) or DN150.",
      )
    cont_rows.append({"transformer_id": tid, "pebble_thickness_mm": thk_mm, "oil_volume_m3": oil_m3, "trench_volume_m3": trench_m3, "required_volume_m3": req_m3})

  ins_rows: list[dict[str, Any]] = []
  for bar in study.get("insulation_barriers", []) or []:
    bid = str(bar["id"])
    mod = pdk.get(str(bar.get("module_slug", "")), {})
    beh = mod.get("behavior", {})
    props = (mod.get("specification") or {}).get("properties", {})
    req_kv = float(bar.get("required_voltage_kv", 10.0))
    rated_kv = float(bar.get("actual_voltage_kv", beh.get("voltage_kv", 12.0)))
    req_fire = float(bar.get("required_fire_hours", 3.0))
    act_fire = float(bar.get("actual_fire_hours", props.get("fire_rating_hours", 3.0)))
    req_creep = float(bar.get("required_creepage_mm", 180.0))
    act_creep = float(bar.get("actual_creepage_mm", props.get("creepage_mm", 220.0)))
    if rated_kv < req_kv or act_fire < req_fire or act_creep < req_creep:
      _add_violation(
        violations,
        "PWR-BUSBAR-THERMAL-001",
        bid,
        f"Insulation/firestop {bid} ({rated_kv}kV, {act_fire}h, {act_creep}mm creepage) below required ({req_kv}kV, {req_fire}h, {req_creep}mm).",
      )
    ins_rows.append({"id": bid, "voltage_kv": rated_kv, "fire_hours": act_fire, "creepage_mm": act_creep})

  return {"containment": cont_rows, "insulation_barriers": ins_rows}


def _evaluate_tolerances_and_geometry(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  input_digest: str,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> tuple[dict[str, Any], Any | None, dict[str, float]]:
  """Validate engineering B-rep, tolerance chains, IFC4X3 creation, and OCCT clash detection."""
  import ifcopenshell
  import ifcopenshell.api
  import ifcopenshell.geom
  import ifcopenshell.util.shape

  tol_reports: list[dict[str, Any]] = []
  seen_chains: set[str] = set()
  for slug, bundle in sorted(pdk.items()):
    for chain in (bundle.get("geometry_engineering") or {}).get("tolerances", []) or []:
      cid = f"{slug}:{chain['chain_id']}"
      seen_chains.add(cid)
      res = evaluate_tolerance_chain(chain)
      tol_reports.append({"id": cid, "status": res["status"], "worst_case_margin_mm": res.get("worst_case_margin_mm")})
      if res["status"] != "pass":
        _add_violation(
          violations,
          "PWR-TOLERANCE-001",
          cid,
          f"PDK tolerance stack-up '{cid}' failed: {res.get('reason')}.",
        )

  layout = study.get("geometry_layout") or {}
  entities = layout.get("entities") or []
  if not entities:
    unresolved.append({"reason": "missing-geometry-layout", "target": "geometry_layout.entities", "message": "geometry_layout.entities is empty."})
    return {"status": "indeterminate", "tolerances": tol_reports, "collisions": []}, None, {}

  f = ifcopenshell.file(schema="IFC4X3")
  proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name=str(study.get("project_name", "AIDC-Power-Substation")))
  proj.GlobalId = _guid("project")
  ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METRE"})
  ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
  body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
  site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Substation-Site")
  site.GlobalId = _guid("site")
  bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="AIDC-Power-House")
  bldg.GlobalId = _guid("building")
  storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Substation-L01")
  storey.GlobalId = _guid("storey")
  ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[storey], relating_object=bldg)

  products_by_id: dict[str, Any] = {}
  guid_to_id: dict[str, str] = {}

  for idx, ent in enumerate(entities):
    eid = str(ent.get("id", f"elem_{idx}"))
    rep = str(ent.get("representation", REPRESENTATION_ENGINEERING_BREP))
    prov_err = validate_engineering_provenance(rep, "power_geometry", "IfcOpenShell-OCCT")
    if prov_err is not None:
      _add_violation(violations, "PWR-GEO-BREP-001", eid, f"{eid}: invalid engineering B-rep ({prov_err.error_code}): {prov_err.diagnostics}")
      continue
    if ent.get("tolerance_chain"):
      override = dict(ent["tolerance_chain"])
      res = evaluate_tolerance_chain(override)
      cid = f"{eid}:{override.get('chain_id', 'override')}"
      tol_reports.append({"id": cid, "status": res["status"], "worst_case_margin_mm": res.get("worst_case_margin_mm")})
      if res["status"] != "pass":
        _add_violation(violations, "PWR-TOLERANCE-001", cid, f"Tolerance stack-up '{cid}' failed: {res.get('reason')}.")

    origin = ent.get("origin_m")
    size = ent.get("size_m")
    if not (isinstance(origin, list) and isinstance(size, list) and len(origin) == 3 and len(size) == 3):
      unresolved.append({"reason": "invalid-geometry-bounds", "target": eid, "message": f"{eid} requires 3D origin_m and size_m."})
      continue
    ox, oy, oz = (float(v) for v in origin)
    dx, dy, dz = (float(v) for v in size)
    cat = str(ent.get("category", "power-equipment"))
    ifc_cls, predef, pset_name = ELECTRICAL_CATEGORY_TO_IFC.get(cat, ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Power"))
    prod = ifcopenshell.api.run("root.create_entity", f, ifc_class=ifc_cls, name=eid, predefined_type=predef)
    guid = _guid(f"prod:{eid}")
    prod.GlobalId = guid
    if predef == "USERDEFINED":
      prod.ObjectType = cat.upper().replace("-", "_")
    ifcopenshell.api.run("spatial.assign_container", f, products=[prod], relating_structure=storey)

    prof = f.create_entity(
      "IfcRectangleProfileDef",
      ProfileType="AREA",
      XDim=dx,
      YDim=dy,
      Position=f.create_entity("IfcAxis2Placement2D", Location=f.create_entity("IfcCartesianPoint", Coordinates=(dx / 2.0, dy / 2.0))),
    )
    solid = f.create_entity(
      "IfcExtrudedAreaSolid",
      SweptArea=prof,
      Position=f.create_entity(
        "IfcAxis2Placement3D",
        Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        Axis=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        RefDirection=f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)),
      ),
      ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
      Depth=dz,
    )
    rep_shape = f.create_entity("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
    prod.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep_shape])
    ifcopenshell.api.run(
      "geometry.edit_object_placement",
      f,
      product=prod,
      matrix=[[1, 0, 0, ox], [0, 1, 0, oy], [0, 0, 1, oz], [0, 0, 0, 1]],
    )
    pset = ifcopenshell.api.run("pset.add_pset", f, product=prod, name=pset_name)
    ifcopenshell.api.run("pset.edit_pset", f, pset=pset, properties={"TexsysModule": str(ent.get("module_slug", "")), "Category": cat, "InputDigest": input_digest[:16]})
    products_by_id[eid] = prod
    guid_to_id[guid] = eid

  allowed_pairs = {frozenset((str(p[0]), str(p[1]))) for p in (layout.get("allowed_contact_pairs") or []) if isinstance(p, list) and len(p) == 2}
  settings = ifcopenshell.geom.settings()
  tree = ifcopenshell.geom.tree()
  occt_volumes: dict[str, float] = {}
  iterator = ifcopenshell.geom.iterator(settings, f, 1)
  if iterator.initialize():
    while True:
      elem = iterator.get()
      tree.add_element(elem)
      eid = guid_to_id.get(elem.guid)
      if eid is not None:
        occt_volumes[eid] = round(float(ifcopenshell.util.shape.get_volume(elem.geometry)), 6)
      if not iterator.next():
        break

  all_prods = list(products_by_id.values())
  seen_clashes: set[tuple[str, str]] = set()
  collisions: list[dict[str, Any]] = []
  if len(all_prods) >= 2:
    for clash in tree.clash_intersection_many(all_prods, all_prods, tolerance=0.001, check_all=True):
      id_a = guid_to_id.get(clash.a.get_argument(0), clash.a.get_argument(0))
      id_b = guid_to_id.get(clash.b.get_argument(0), clash.b.get_argument(0))
      if id_a == id_b:
        continue
      pair_key = (min(id_a, id_b), max(id_a, id_b))
      if pair_key in seen_clashes or frozenset(pair_key) in allowed_pairs:
        continue
      seen_clashes.add(pair_key)
      dist = round(float(clash.distance), 5)
      collisions.append({"a": pair_key[0], "b": pair_key[1], "penetration_m": dist})
      _add_violation(
        violations,
        "PWR-OCCT-CLASH-001",
        f"{pair_key[0]}<->{pair_key[1]}",
        f"OCCT 3D clash between {pair_key[0]} and {pair_key[1]} (penetration={dist:.4f} m).",
      )

  return {"status": "evaluated", "geometry_engine": "IfcOpenShell-OCCT", "tolerances": tol_reports, "collisions": collisions}, f, occt_volumes


def _evaluate_power_internal(
  project_root: Path,
  *,
  study_file: str = "src/power.study.json",
  run_l3_em_fem: bool = True,
  l3_output_dir: Path | None = None,
) -> tuple[dict[str, Any], Any | None, dict[str, float], dict[str, dict[str, Any]]]:
  root = project_root.expanduser().resolve()
  study_path = root / study_file
  if not study_path.is_file():
    return {
      "schema_version": 1,
      "engineering_gate_status": "error",
      "l3_em_fem_status": "indeterminate",
      "violations": [],
      "unresolved": [{"reason": "missing-study-file", "target": study_file, "message": f"Study file not found: {study_file}"}],
    }, None, {}, {}

  try:
    catalog = _discover_pdk_catalog(root)
    study = load_study(root, study_file)
    issues = network_input_issues(study)
    if issues:
      raise ValueError("; ".join(issues))
  except (ValueError, KeyError, TypeError, ProjectError, OSError) as error:
    return {
      "schema_version": 1, "engineering_gate_status": "indeterminate",
      "l3_em_fem_status": "indeterminate", "violations": [],
      "unresolved": [{"reason": "inconsistent-power-input", "target": study_file, "message": str(error)}],
    }, None, {}, {}
  referenced = _collect_referenced_slugs(study)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  pdk_bundles: dict[str, dict[str, Any]] = {}
  pdk_digest_payload: dict[str, Any] = {}

  for slug in referenced:
    if slug not in catalog:
      unresolved.append({"reason": "missing-pdk-module", "target": slug, "message": f"Referenced PDK module '{slug}' not found in catalog."})
      continue
    bundle = _load_module_bundle(catalog[slug])
    pdk_bundles[slug] = bundle
    tier = bundle["tier_audit"]
    spec_state = str((bundle.get("specification") or {}).get("state", "calibrated-reference"))
    if not tier.get("three_tier_complete") or spec_state == "uncalibrated":
      _add_violation(
        violations,
        "PWR-PDK-TIER-001",
        slug,
        f"PDK module '{slug}' failed three-tier/calibration gate (complete={tier.get('three_tier_complete')}, state={spec_state}).",
      )
    pdk_digest_payload[slug] = {
      "spec": bundle["specification"],
      "behavior": bundle["behavior"],
      "eng": bundle["geometry_engineering"],
      "tcc": bundle["tcc"],
      "liberty": bundle["liberty"],
    }

  if "sdl_digest" in study:
    # A valid instance reference can still denote the wrong type of equipment.
    for section in ("transformers", "branches", "cable_trays"):
      for row in study.get(section, []):
        bundle = pdk_bundles.get(row["module_slug"], {})
        properties = bundle.get("specification", {}).get("properties", {})
        behavior = bundle.get("behavior", {})
        category = properties.get("category", behavior.get("category"))
        if section == "transformers":
          valid = category in {"oil-transformer", "dry-transformer"} or "rated_apparent_kva" in behavior.get("parameters", {})
        elif section == "cable_trays":
          valid = category == "cable-tray"
        else:
          expected = {"cable": "power-cable", "busbar": "busbar"}.get(row["kind"])
          valid = expected is not None and category == expected
        if not valid:
          unresolved.append({"target": row["id"], "reason": "invalid-equipment-binding", "message": row["module_slug"]})
  if unresolved:
    return {"schema_version": 1, "engineering_gate_status": "indeterminate",
            "l3_em_fem_status": "indeterminate", "violations": violations, "unresolved": unresolved}, None, {}, {}

  input_digest = canonical_digest({"study": study, "pdk": pdk_digest_payload})
  net_res = _evaluate_pandapower_network(study, pdk_bundles, violations, unresolved)
  tcc_res = _evaluate_tcc_protection(study, pdk_bundles, violations, unresolved)
  arc_res = _evaluate_arc_flash_scenarios(study, pdk_bundles, violations)
  pulse_res = _evaluate_gpu_pulse_transient(study, violations)
  cont_res = _evaluate_containment_and_insulation(study, pdk_bundles, violations)
  geo_res, ifc_file, occt_volumes = _evaluate_tolerances_and_geometry(study, pdk_bundles, input_digest, violations, unresolved)

  if run_l3_em_fem and ngsolve_available() and net_res.get("status") == "evaluated":
    l3_res = run_l3_em_thermal_fem(study, net_res, output_dir=l3_output_dir)
    l3_status = str(l3_res["status"])
    violations.extend(l3_res.get("violations", []))
  else:
    l3_status = "indeterminate"
    l3_res = {"status": "indeterminate", "reason": "external-em-thermal-fem-not-executed"}

  if unresolved:
    gate = "indeterminate"
  elif violations:
    gate = "fail"
  else:
    gate = "pass"

  report = {
    "schema_version": 1,
    "project_name": str(study.get("project_name", root.name)),
    "study_file": study_file,
    "study_digest": canonical_digest(study),
    "input_digest": input_digest,
    "engineering_gate_status": gate,
    "l3_em_fem_status": l3_status,
    "referenced_modules": referenced,
    "violations": violations,
    "unresolved": unresolved,
    "checks": {
      "network_pandapower": net_res,
      "protection_tcc": tcc_res,
      "arc_flash": arc_res,
      "gpu_pulse_transient": pulse_res,
      "containment_and_insulation": cont_res,
      "geometry_and_tolerances": geo_res,
      "l3_em_thermal_fem": l3_res,
    },
    "summary": {
      "total_load_kw": net_res.get("total_load_kw", 0.0),
      "total_losses_kw": net_res.get("total_losses_kw", 0.0),
      "pue_electrical_overhead": round(1.0 + (float(net_res.get("total_losses_kw", 0.0)) / max(float(net_res.get("total_load_kw", 1.0)), 1.0)), 4),
      "violation_count": len(violations),
      "unresolved_count": len(unresolved),
      "occt_entity_count": len(occt_volumes),
    },
  }
  return report, ifc_file, occt_volumes, pdk_bundles


def evaluate_power_project(
  project_root: Path,
  *,
  study_file: str = "src/power.study.json",
  run_l3_em_fem: bool = True,
) -> dict[str, Any]:
  """Evaluate an AIDC power & electrical ancillaries study across pandapower, TCC, arc-flash, pulse, containment, OCCT, and NGSolve L3 EM-FEM."""
  report, _, _, _ = _evaluate_power_internal(project_root, study_file=study_file, run_l3_em_fem=run_l3_em_fem)
  return report


def _build_power_bom(study: dict[str, Any], pdk: dict[str, dict[str, Any]]) -> dict[str, Any]:
  """Aggregate substation equipment and electrical ancillary BOM strictly from SSOT + study."""
  issues = network_input_issues(study)
  if issues:
    raise ValueError("; ".join(issues))
  counts: dict[str, int] = {}
  metres: dict[str, float] = {}
  for section in ("transformers", "branches", "cable_trays"):
    for row in study.get(section, []) or []:
      slug = str(row.get("module_slug", ""))
      if slug:
        qty = int(row.get("parallel_runs", 1))
        counts[slug] = counts.get(slug, 0) + qty
        if section == "branches":
          metres[slug] = metres.get(slug, 0.0) + qty * row["length_m"]
      if row.get("lap_joint_slug") and int(row.get("lap_joint_count", 0)) > 0:
        ls = str(row["lap_joint_slug"])
        counts[ls] = counts.get(ls, 0) + int(row["lap_joint_count"])
      if row.get("quick_connector_slug") and int(row.get("quick_connector_count", 0)) > 0:
        qs = str(row["quick_connector_slug"])
        counts[qs] = counts.get(qs, 0) + int(row["quick_connector_count"])
  for row in study.get("buses", []) or []:
    slug = str(row.get("switchgear_slug", ""))
    if slug:
      counts[slug] = counts.get(slug, 0) + 1
  for sec in (study.get("protection_coordination") or {}).get("sections", []) or []:
    slug = str(sec.get("breaker_slug", ""))
    if slug:
      counts[slug] = counts.get(slug, 0) + 1
  for scen in study.get("arc_flash_scenarios", []) or []:
    if scen.get("arc_quencher_active") and scen.get("arc_quencher_slug"):
      qs = str(scen["arc_quencher_slug"])
      counts[qs] = counts.get(qs, 0) + 1
  for cont in study.get("substation_containment", []) or []:
    for key in ("pebble_bed_slug", "oil_trench_slug"):
      if cont.get(key):
        counts[str(cont[key])] = counts.get(str(cont[key]), 0) + 1
    for fs in cont.get("firestop_slugs", []) or []:
      counts[str(fs)] = counts.get(str(fs), 0) + 1
  for ent in (study.get("geometry_layout") or {}).get("entities", []) or []:
    slug = str(ent.get("module_slug", ""))
    if slug and slug not in counts:
      counts[slug] = 1

  items: list[dict[str, Any]] = []
  total_mass_kg = 0.0
  total_oil_m3 = 0.0
  for slug, qty in sorted(counts.items()):
    spec = (pdk.get(slug, {}) or {}).get("specification", {})
    unit_mass = float(spec.get("mass_kg", 0.0))
    dimensions = {}
    multiplier = qty
    if slug in metres:
      dimensions.update(total_length_m=metres[slug])
      basis = (spec.get("properties") or {}).get("mass_reference_length_m")
      if basis is not None:
        if not _is_finite_num(basis) or basis <= 0:
          raise ValueError(f"{slug}: invalid mass reference length")
        multiplier = metres[slug] / basis
        dimensions.update(mass_reference_length_m=basis, mass_basis="length")
      else:
        dimensions.update(mass_basis="module")
    line_mass = round(unit_mass * multiplier, 2)
    total_mass_kg += line_mass
    oil_v = float((spec.get("properties") or {}).get("oil_volume_m3", 0.0))
    total_oil_m3 += oil_v * qty
    items.append(
      {
        "module_slug": slug,
        "vendor": str(spec.get("vendor", "")),
        "model_number": str(spec.get("model_number", "")),
        "quantity": qty,
        **dimensions,
        "unit_mass_kg": unit_mass,
        "total_mass_kg": line_mass,
      }
    )
  return {"schema_version": 1, "total_mass_kg": round(total_mass_kg, 2), "total_transformer_oil_m3": round(total_oil_m3, 3), "items": items}


def build_power_project(
  project_root: Path,
  *,
  study_file: str = "src/power.study.json",
  output_dir: str = "build/power",
  run_l3_em_fem: bool = True,
) -> dict[str, Any]:
  """Evaluate power study and emit report, BOM, IFC4X3 (EXPRESS+OCCT), SimReady scene USD, and NGSolve L3 EM-FEM deliverables."""
  import ifcopenshell.validate

  root = project_root.expanduser().resolve()
  out_path = root / output_dir
  report, ifc_file, occt_volumes, pdk_bundles = _evaluate_power_internal(
    root,
    study_file=study_file,
    run_l3_em_fem=run_l3_em_fem,
    l3_output_dir=out_path,
  )
  if report.get("engineering_gate_status") == "error" or ifc_file is None:
    return report

  study = load_study(root, study_file)
  if canonical_digest(study) != report["study_digest"]:
    raise ProjectError("Power study changed between analysis and export.")
  out_path.mkdir(parents=True, exist_ok=True)

  ifc_path = out_path / "power.ifc"
  ifc_file.write(str(ifc_path))

  logger = ifcopenshell.validate.json_logger()
  ifcopenshell.validate.validate(str(ifc_path), logger, express_rules=True)
  express_errors = [
    {k: (str(v) if k == "instance" else v) for k, v in stmt.items()} if isinstance(stmt, dict) else str(stmt)
    for stmt in logger.statements
  ]
  ifc_val = {
    "schema": "IFC4X3",
    "ifc_path": str(ifc_path),
    "entity_count": len(occt_volumes),
    "express_valid": len(express_errors) == 0,
    "express_errors": express_errors,
    "occt_volumes_m3": occt_volumes,
  }
  if not ifc_val["express_valid"]:
    report["engineering_gate_status"] = "fail"
    report["violations"].append({"rule": "PWR-IFC-001", "domain": "POWER", "target": "power.ifc", "message": f"IFC4X3 EXPRESS validation errors: {express_errors}"})

  # Export whole-substation SimReady OpenUSD scene bundle
  equipment_rows: list[dict[str, Any]] = []
  busbar_rows: list[dict[str, Any]] = []
  hanger_rows: list[dict[str, Any]] = []
  conn_points: list[dict[str, Any]] = []

  for ent in (study.get("geometry_layout") or {}).get("entities", []) or []:
    eid = str(ent["id"])
    cat = str(ent.get("category", "equipment"))
    slug = str(ent.get("module_slug", ""))
    spec = (pdk_bundles.get(slug, {}) or {}).get("specification", {})
    ox, oy, oz = (float(v) for v in ent["origin_m"])
    dx, dy, dz = (float(v) for v in ent["size_m"])
    row = {
      "id": eid,
      "origin_m": [ox, oy, oz],
      "size_m": [dx, dy, dz],
      "category": cat,
      "identity": f"{slug}/{eid}" if slug else eid,
      "manufacturer": str(spec.get("vendor", "TexSys-Electrical-PDK")),
      "model_number": str(spec.get("model_number", slug)),
      "mass_kg": float(spec.get("mass_kg", 0.0)),
    }
    if cat in {"busbar", "busbar-joint", "cable-tray", "power-cable"}:
      busbar_rows.append(row)
    elif cat in {"pebble-bed", "oil-containment", "insulation-firestop"}:
      hanger_rows.append(row)
    else:
      equipment_rows.append(row)
    conn_points.append(
      {
        "id": f"{eid}_center_datum",
        "position_m": [round(ox + dx / 2.0, 4), round(oy + dy / 2.0, 4), round(oz + dz / 2.0, 4)],
        "normal": [0.0, 0.0, 1.0],
        "connection_type": cat,
        "identity": row["identity"],
      }
    )

  simready_path = out_path / "power.simready.usda"
  export_simready_scene_bundle(
    {
      "project_name": report["project_name"],
      "project_id": report["project_name"],
      "source_digests": {"power_study_digest": report["input_digest"]},
      "equipment": equipment_rows,
      "busbars": busbar_rows,
      "hangers": hanger_rows,
      "connection_points": conn_points,
    },
    simready_path,
  )

  bom = _build_power_bom(study, pdk_bundles)
  bom["input_digest"] = report["input_digest"]
  l3_check = report["checks"]["l3_em_thermal_fem"]
  vtk_rel = None
  if (out_path / "em_thermal_fields.vtu").is_file():
    vtk_rel = (out_path / "em_thermal_fields.vtu").relative_to(root).as_posix()

  em_handoff = {
    "schema_version": 1,
    "status": report["l3_em_fem_status"],
    "solver": l3_check.get("solver"),
    "solver_version": l3_check.get("solver_version"),
    "reason": l3_check.get("reason") if report["l3_em_fem_status"] == "indeterminate" else None,
    "input_digest": report["input_digest"],
    "ifc4x3_coordination": ifc_path.relative_to(root).as_posix(),
    "simready_scene": simready_path.relative_to(root).as_posix(),
    "vtk_field_file": vtk_rel,
    "results": l3_check if report["l3_em_fem_status"] != "indeterminate" else None,
    "constitutive_packages": [
      "T2 Copper non-linear resistivity rho(T) + skin/proximity depth @ 50Hz/60Hz",
      "800V DC busbar Lorentz peak electrodynamic force (I_p = 143-187 kA)",
      "IEC 60076-7 ONAN transformer winding hot-spot thermal network",
      "Intumescent firestop UL 1479 / GB 23864 endothermic expansion boundary",
    ],
  }

  report["ifc_validation"] = ifc_val
  artifacts = {
    "report": (out_path / "power.report.json").relative_to(root).as_posix(),
    "bom": (out_path / "power.bom.json").relative_to(root).as_posix(),
    "ifc": ifc_path.relative_to(root).as_posix(),
    "simready_usd": simready_path.relative_to(root).as_posix(),
    "em_thermal_handoff": (out_path / "em-thermal-handoff.json").relative_to(root).as_posix(),
  }
  if vtk_rel is not None:
    artifacts["em_thermal_fields_vtu"] = vtk_rel
  report["artifacts"] = artifacts

  write_json(out_path / "power.report.json", report)
  write_json(out_path / "power.bom.json", bom)
  write_json(out_path / "em-thermal-handoff.json", em_handoff)
  return report


def get_power_provider() -> Any:
  """Return the Power Domain evaluation & IFC4X3/OCCT/SimReady builder capability provider."""
  return make_provider_namespace(
    evaluate_power_project=evaluate_power_project,
    build_power_project=build_power_project,
  )
