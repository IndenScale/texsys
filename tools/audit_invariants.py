"""核查不变量的实际代码归属和可执行反例，分开记录项目、声明和试验范围。"""

from __future__ import annotations

import argparse
import ast
from copy import deepcopy
from dataclasses import asdict, dataclass
from functools import lru_cache
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.package_runtime import load_project_packages, runtime_status

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "spec/standards/invariants-registry.json"
INDUSTRIAL = "colossus2-aidc-industrial"
SIX_DOMAIN = "aidc-6domain-signoff"
ROW = "aidc-row-study"
HALL = "steel-hall-simready-shell"
CONTAINER = "aidc-container-iso40"
REFERENCE = "datacenter-reference-design"
HYBRID = "datacenter-hybrid-unit"
AIR = "aidc-thermal-cooling"
PROJECTS = (INDUSTRIAL, SIX_DOMAIN, ROW, HALL, CONTAINER, REFERENCE, HYBRID)


def _module_file(module: str) -> Path:
  package, *parts = module.split(".")
  if not parts or any(not part.isidentifier() for part in (package, *parts)):
    raise ValueError(f"Invalid module: {module}")
  root = ROOT if package == "texsys" else ROOT / "packages" / package.removeprefix("texsys_").replace("_", "-")
  return root / "src" / package / Path(*parts).with_suffix(".py")


def locate(registry: dict) -> list[dict]:
  """Only attest to the presence of an exact literal, never infer execution from it."""
  @lru_cache
  def source(module):
    file = _module_file(module)
    literals = {}
    if file.is_file() and file.resolve() == file:
      for node in ast.walk(ast.parse(file.read_bytes())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
          literals.setdefault(node.value, []).append(node.lineno)
    return {"path": file.relative_to(ROOT).as_posix(), "sha256": file_digest(file) if literals else None}, literals

  records = []
  for item in registry["invariants"]:
    solver = item["solver_mapping"]
    rules = item["rule_ids"]
    keys = rules or item.get("result_fields", [])
    overrides = solver.get("rule_modules", {})
    if not keys or (rules and item.get("result_fields")) or set(overrides) - set(rules) or len(set(keys)) != len(keys):
      raise ValueError(f"Invalid rule mapping for {item['id']}")
    for key in keys:
      module = overrides.get(key, solver["module"])
      metadata, literals = source(module)
      records.append({
        "invariant": item["id"], "severity": item["fmea"]["severity"], "scope": item["review_scope"],
        "kind": "rule" if rules else "result-field", "key": key, "module": module, **metadata,
        "lines": sorted(literals.get(key, [])),
      })
  return records


@dataclass(frozen=True)
class Probe:
  rule: str
  path: str
  value: object
  target: str
  missing_reason: str = "missing-or-nonfinite"
  missing_target: str | None = None
  missing_path: str | None = None
  missing_replacement: tuple = ()
  invariant: str | None = None
  message_contains: str = ""


def _run_probe(base, fn, probe):
  """Run three actual evaluations. A different violation or a generic rejection is insufficient."""
  runs = {}
  for case in ("normal", "fault", "missing"):
    sample = deepcopy(base)
    if case != "normal":
      path = (probe.missing_path if case == "missing" else None) or probe.path
      *parents, key = path.split("/")
      node = sample
      for name in parents:
        node = node[int(name)] if isinstance(node, list) else node[name]
      if case == "fault":
        node[key] = probe.value
      elif probe.missing_replacement:
        node[key], = probe.missing_replacement
      else:
        del node[key]
    digest = canonical_digest(sample)
    result = fn(sample)
    if case == "normal":
      matches = result["status"] == "pass" and not result["violations"] and not result.get("unresolved")
    elif case == "fault":
      matches = result["status"] == "fail" and any(
        v["rule"] == probe.rule and v.get("target", v.get("domain")) == probe.target and v.get("message")
        and probe.message_contains in v["message"]
        for v in result["violations"]
      )
    else:
      target = probe.missing_target or probe.target
      matches = result["status"] == "indeterminate" and not result.get("violations") and any(
        d.get("reason", d.get("code")) == probe.missing_reason and d.get("target", d.get("field")) == target
        for d in (result.get("unresolved") or result.get("diagnostics") or [])
      )
    runs[case] = {"input_digest": digest, "matches": bool(matches), "result": result}
  changed = len({r["input_digest"] for r in runs.values()}) == 3
  return {**asdict(probe), "normal_input": base, "runs": runs,
          "matches": changed and all(r["matches"] for r in runs.values())}


def _industrial(add, read):
  from texsys_fire_protection import fire_lightning_domain as fire
  from texsys_structure import seismic_nvh_fem as nvh

  study = read("fire_lightning.json")
  gas = study["gas_suppression"]
  target = f"gas_suppression[{gas['zone_id']}]"
  for rule, key, value in (
    ("CONC", "design_conc_pct", 4.0), ("NOAEL", "design_conc_pct", 11.0),
    ("MASS", "installed_agent_mass_kg", 2000), ("DISCHARGE", "discharge_time_s", 15.0),
    ("VENT", "provided_vent_area_m2", 0.01),
  ):
    add(gas, fire.evaluate_gas_suppression,
        Probe("FIRE-GAS-" + rule, key, value, target, missing_target=f"{target}.{key}"))
  spd = study["spd_coordination"]
  a, b, c = (s["stage_id"] for s in spd["stages"])
  for rule, index, key, value, target in (
    ("RATING", 0, "i_imp_ka", 10.0, f"spd[{a}]"),
    ("DECOUPLE", 0, "cable_to_next_m", 1.0, f"spd_link[{a}->{b}]"),
    ("UP-MARGIN", 2, "up_kv", 1.8, f"spd[{c}]"),
  ):
    stage = spd["stages"][index]["stage_id"]
    add(spd, fire.evaluate_spd_coordination, Probe(
      "LGT-SPD-" + rule, f"stages/{index}/{key}", value, target,
      missing_target=f"spd_coordination.stages[{stage}].{key}",
    ))
  grid = study["grounding_grid"]
  target = f"grounding_grid[{grid['grid_id']}]"
  # Deliberately synthetic stress values. No site fault-level or material claim.
  for rule, key, value in (
    ("GRID-RG", "soil_resistivity_ohm_m", 400), ("TOUCH-VOLTAGE", "grid_fault_current_a", 90000),
    ("STEP-VOLTAGE", "grid_fault_current_a", 500000),
  ):
    add(grid, fire.evaluate_grounding_grid,
        Probe("GND-" + rule, key, value, target, missing_target=f"{target}.{key}"))
  study = read("seismic_nvh.study.json")
  add(study["corner_casting_l3_fem"], nvh.run_corner_casting_l3_fem,
      Probe("FEM-CORNER-CASTING-VM", "lifting_load_kn", 1400, "STRUCTURAL-L3-FEM",
            "MISSING_INPUT", "lifting_load_kn"))
  for section, fn, domain, cases in (
    ("transport_shock_3g", nvh.check_transport_shock_3g, "TRANSPORT-SHOCK-3G", [
      ("SHOCK-3G-BOLT-UTIL", "bolt_stress_area_mm2", 40),
      ("SHOCK-3G-RACKING", "gross_mass_kg", 38000),
      ("SHOCK-3G-OVERTURN", "cg_height_m", 20),
    ]),
    ("seismic_spectrum", nvh.check_seismic_response_spectrum, "SEISMIC-SPECTRUM", [
      ("SEIS-BASE-SHEAR", "seismic_weight_kn", 1200),
      ("SEIS-DRIFT-LIMIT", "lateral_stiffness_kn_m", 1000),
      ("SEIS-ANCHOR-UTIL", "anchor_capacity_kn", 20),
    ]),
    ("vibration_acoustic_nvh", nvh.check_vibration_and_acoustic_nvh, "NVH-VIBRATION-ACOUSTIC", [
      ("NVH-RESONANCE-BAND", "operating_rpm", 190),
      ("NVH-ISOLATION-EFF", "static_deflection_mm", 1),
      ("NVH-BOUNDARY-SPL", "boundary_distance_m", 1),
    ]),
  ):
    for rule, key, value in cases:
      add(study[section], fn, Probe(rule, key, value, domain, "MISSING_INPUT", key))
  _industrial_physics(add, read)


def _study_solver(project, name, evaluate, filename_parameter):
  """Cache only identical inputs, inside a single verified project activation."""
  root = ROOT / "examples" / project
  work = root / "build"
  work.mkdir(exist_ok=True)
  solved = {}

  def solve(data):
    key = canonical_digest(data)
    if key not in solved:
      with tempfile.TemporaryDirectory(dir=work, prefix="fmea-") as tmp:
        path = Path(tmp) / name
        write_json(path, data)
        result = evaluate(root, **{filename_parameter: path.relative_to(root).as_posix()})
        if filename_parameter in result:
          result[filename_parameter] = f"synthetic/{key}/{name}"
        if "project_root" in result:
          result["project_root"] = root.relative_to(ROOT).as_posix()
        if result.get("source_digests", {}).get("study", key) != key:
          raise RuntimeError(f"{name}: stale solver input")
        if "engineering_gate_status" in result:
          result["status"] = result["engineering_gate_status"]
        solved[key] = result
    return solved[key]
  return solve


def _ifc_trial(add, path, source, schedule, evaluator, rule):
  """Change just one serialized extrusion. The candidate remains valid IFC4X3."""
  import ifcopenshell

  doc = ifcopenshell.open(str(path))
  member = min(doc.by_type("IfcElement"), key=lambda el: el.Name)
  solid = member.Representation.Representations[0].Items[0]
  previous = float(solid.Depth)
  solid.Depth = previous + 0.020
  changed = path.parent / "inconsistent" / path.name
  changed.parent.mkdir()
  doc.write(str(changed))
  paths = {file_digest(path): path, file_digest(changed): changed, None: path.parent / "absent" / path.name}
  base = {"source_digest": source, "schedule": schedule, "artifact": file_digest(path),
          "trial": {"member": member.Name, "depth_m": previous, "increase_m": 0.020}}

  def solve(sample):
    result = evaluator(paths[sample["artifact"]], sample["source_digest"], sample["schedule"])
    if result.get("artifact_digest") != sample["artifact"]:
      raise ValueError("Mismatched IFC bytes.")
    if sample["artifact"] == file_digest(changed):
      if result["express_valid"] is not True or not any(
        d.get("member") == member.Name and d["reason"] == "ifc-envelope-drift" for d in result["violations"]
      ):
        raise ValueError("Expected a dimension mismatch in an EXPRESS-valid file.")
    return result

  add(base, solve, Probe(rule, "artifact", file_digest(changed), path.name, "missing-ifc-projection",
                         missing_replacement=(None,), message_contains="serialized envelope differs"), evaluator)


def _hall_projection(add):
  from pxr import Gf, Usd
  from texsys_structure import steel_hall_simready as hall
  root = ROOT / "examples" / HALL
  report, spec, meshes, parts, cps, bom = hall._evaluate_steel_hall_core(root)
  source = report["input_digest"]
  with tempfile.TemporaryDirectory(dir=root / "build", prefix="projection-") as tmp:
    out = Path(tmp)
    stem = report["hall_id"]
    path = out / (stem + ".ifc")
    hall._export_hall_ifc4x3(path, stem, source, parts)
    _ifc_trial(add, path, source, hall.hall_ifc_basis(parts), hall.review_hall_ifc, "HALL-IFC-001")
    files = hall._write_simready_hall_package(out, stem, spec, meshes, parts, cps, report["structural_verification"], bom)
    original = Path(files["root_usd"])
    changed = out / "moved" / original.name
    absent = out / "incomplete" / original.name
    cp_file = Path(files["connection_points_usd"]).name
    for dest in (changed, absent):
      shutil.copytree(original.parent, dest.parent, ignore=shutil.ignore_patterns(cp_file) if dest == absent else None)
    stage = Usd.Stage.Open(str(changed.parent / cp_file))
    basis = hall.hall_stage_basis(spec, cps, bom)
    member = sorted(basis["interfaces"])[0]
    attr = stage.GetPrimAtPath("/World/ConnectionPoints/" + member).GetAttribute("xformOp:translate")
    attr.Set(attr.Get() + Gf.Vec3d(0, 0, 0.020))
    stage.Save()
    del stage

    def key(scene):
      return canonical_digest({f.relative_to(scene.parent).as_posix(): file_digest(f)
                               for f in scene.parent.rglob("*") if f.is_file()})

    artifacts = {key(p): p for p in (original, changed, absent)}
    base = {"source_digest": source, "interfaces": basis, "files": key(original),
            "trial": {"member": member, "displacement_m": [0, 0, 0.020], "missing_layer": cp_file}}

    def solve(data):
      path = artifacts[data["files"]]
      result = hall.review_hall_stage(path, data["source_digest"], data["interfaces"])
      if key(path) != data["files"] or (path != absent and result["artifact_digest"] != data["files"]):
        raise ValueError("Stage changed during audit.")
      return result

    add(base, solve, Probe("HALL-SIMREADY-001", "files", key(changed), original.name, "missing-stage-layer",
                            missing_replacement=(key(absent),), message_contains=member + ": wrong interface"),
        hall.review_hall_stage)


def _container_projection(add):
  from texsys_structure import container_shell_simready as container
  root = ROOT / "examples" / CONTAINER
  report, _, _, _, parts, model, _ = container._evaluate_container_internal(root)
  with tempfile.TemporaryDirectory(dir=root / "build", prefix="projection-") as tmp:
    path = Path(tmp) / "container.ifc"
    model.write(str(path))
    _ifc_trial(add, path, report["input_digest"], container.container_ifc_basis(parts),
               container.review_container_ifc, "CNT-IFC-001")


def _hall(add, read):
  from texsys_structure.steel_hall_simready import evaluate_steel_hall, verify_portal_equilibrium

  name = "steel-hall.spec.json"
  spec = read(name)
  solve = _study_solver(HALL, name, evaluate_steel_hall, "spec_file")
  _hall_projection(add)
  # Replay one missing or zeroed reaction from this exact P-Delta solution.
  balance = solve(spec)["structural_verification"]["equilibrium_input"]
  add(balance, verify_portal_equilibrium,
      Probe("HALL-STEEL-003", "reactions_kn/N_RB", 0, "portal_frame", "missing-portal-equilibrium-basis",
            message_contains="Vertical equilibrium error"))
  for rule, target, key, value in (
    ("HALL-STEEL-001", "portal_column", "wind_kpa", 8),
    ("HALL-STEEL-002", "portal_rafter", "e_gpa", 20),
    ("HALL-PURLIN-001", "roof_purlin", "snow_load_kpa", 7),
    ("HALL-FIRE-001", "fireproofing", "fire_coating_thickness_mm", 1),
  ):
    add(spec, solve, Probe(rule, "loads_and_fire/" + key, value, target, "missing-parameter",
                           "loads_and_fire." + key), evaluate_steel_hall)


def _container(add, read):
  from texsys_structure.container_shell_simready import evaluate_container_shell

  name = "container.spec.json"
  spec = read(name)
  solve = _study_solver(CONTAINER, name, evaluate_container_shell, "spec_file")
  _container_projection(add)
  missing = "missing-or-invalid-container-input"
  for probe in (
    Probe("CNT-STRUCT-PYNITE-001", "shell/stack_tiers", 30, "container_frame", missing, missing_path="shell/preset"),
    Probe("CNT-FIRE-001", "shell/fire_rating_hours", 5, "rockwool_fire_lining", missing),
  ):
    add(spec, solve, probe, evaluate_container_shell)
  occupied = deepcopy(spec)
  occupied["fitout"]["extra_equipment"] = [{
    "id": "PROBE-EQUIPMENT", "origin_m": [2.91, 0.25, 0.45], "size_m": [0.05, 0.05, 0.05], "mass_kg": 1,
  }]
  extra = "fitout/extra_equipment/0/"
  for probe in (
    Probe("CNT-WEIGHT-001", extra + "mass_kg", 50000, "container_mass", missing, "PROBE-EQUIPMENT"),
    Probe("CNT-CLEARANCE-001", extra + "origin_m", [-1, 0.25, 0.45], "PROBE-EQUIPMENT", missing),
    Probe("CNT-OCCT-CLASH-001", extra + "origin_m", [0.28, 0.25, 0.45],
          "FIT_CDU_2MW<->PROBE-EQUIPMENT", missing, "PROBE-EQUIPMENT"),
  ):
    add(occupied, solve, probe, evaluate_container_shell)


def _industrial_physics(add, read):
  """Solve the complete study, including mandatory local FEM, with each changed input."""
  from texsys.locked_assets import locked_module, locked_package_roots
  from texsys_electrical import power_domain as power
  from texsys_hvac import thermal_domain as thermal

  def full_study(name, evaluate, probes, fem):
    base = read(name)
    solve = _study_solver(INDUSTRIAL, name, evaluate, "study_file")
    for probe in probes:
      add(base, solve, probe, fem if "-L3-" in probe.rule else evaluate)

  roots = locked_package_roots(ROOT / "examples" / INDUSTRIAL)
  for name, package, eid, prefix, evaluate in (
    ("power.study.json", "electrical", "BUSBAR_MAIN", "PWR", power.evaluate_power_project),
    ("thermal.study.json", "hvac-equipment", "CDU_2MW_1", "THM", thermal.evaluate_thermal_project),
  ):
    study = read(name)
    entities = study["geometry_layout"]["entities"]
    (index, item), = [(i, el) for i, el in enumerate(entities) if el["id"] == eid]
    ref = f"@{package}/{item['module_slug']}"
    path = locked_module(roots, ref) / "assets/geometry_engineering.json"
    geometry = json.loads(path.read_text())
    chain, = geometry["tolerances"]
    if "tolerance_chain" in item:
      raise ValueError(f"Unexpected existing instance constraints for {eid}")
    item["tolerance_chain"] = chain
    item["tolerance_trial_source"] = {"reference": ref, "geometry_digest": canonical_digest(geometry)}
    path = f"geometry_layout/entities/{index}/tolerance_chain/compensation/plus_mm"
    target = f"{eid}:{chain['chain_id']}"
    solve = _study_solver(INDUSTRIAL, name, evaluate, "study_file")
    add(study, solve, Probe(f"{prefix}-TOLERANCE-001", path, 1.0, target, "missing-tolerance-basis",
                            message_contains="exceeds compensation"), evaluate)

  bus = "C2_BUSBAR_FEEDER_1"
  cable = "C2_FEEDER_CABLE_1"
  full_study("power.study.json", power.evaluate_power_project, (
    Probe("PWR-L3-LORENTZ-001", "l3_em_fem/support_span_m", 0.35, bus,
          "missing-or-invalid-support_span_m", "l3_em_thermal_fem"),
    Probe("PWR-L3-THERMAL-001", "l3_em_fem/max_busbar_hotspot_c", 50, bus,
          "missing-or-invalid-max_busbar_hotspot_c", "l3_em_thermal_fem"),
    Probe("PWR-L3-TX-HOTSPOT-001", "l3_em_fem/max_tx_hotspot_c", 40, "C2_TX_OIL_2500",
          "missing-or-invalid-max_tx_hotspot_c", "l3_em_thermal_fem"),
    Probe("PWR-SC-ICU-001", "utility_grid/s_sc_max_mva", 900, "BUS_MV_10KV",
          "missing-network", "utility_grid", "utility_grid", message_contains="short-circuit"),
    Probe("PWR-VDROP-001", "utility_grid/vm_pu", 0.9, "BUS_MV_10KV",
          "missing-network", "utility_grid", "utility_grid", message_contains="voltage"),
    Probe("PWR-CABLE-AMPACITY-001", "branches/0/parallel_runs", 2, cable, "missing-evidence", "parallel_runs"),
    Probe("PWR-CABLE-BEND-001", "branches/0/actual_bend_radius_mm", 50, cable, "missing-evidence"),
    Probe("PWR-TRAY-FILL-001", "cable_trays/0/usable_area_mm2", 9000, "C2_TRAY_LADDER_1", "missing-evidence"),
    Probe("PWR-BUSBAR-THERMAL-001", "branches/1/max_temp_rise_k", 25, bus, "missing-evidence"),
    Probe("PWR-OIL-PEBBLE-001", "substation_containment/0/pebble_bed_thickness_mm", 100,
          "C2_TX_OIL_2500", "missing-evidence"),
    Probe("PWR-OIL-CONTAINMENT-001", "substation_containment/0/oil_volume_m3", 3,
          "C2_TX_OIL_2500", "missing-evidence"),
    Probe("PWR-TCC-SELECTIVITY-001", "protection_coordination/grading_s", 4.0, "protection_coordination",
          "missing-tcc-curve", "BRANCH_MCB", "protection_coordination/sections/1/breaker_slug"),
    Probe("PWR-ARC-FLASH-001", "arc_flash_scenarios/1/bolted_fault_ka", 100, "C2_ARC_800V_DC_RACK",
          "missing-evidence", "bolted_fault_ka"),
    Probe("PWR-GPU-PULSE-001", "dc_bus_pulse/capacitance_mf", 10, "dc_bus_pulse",
          "missing-evidence", "capacitance_mf"),
    Probe("PWR-OCCT-CLASH-001", "geometry_layout/entities/1/origin_m", [0.1, 0.1, 0.3],
          "TX_OIL_PEBBLE<->TX_OIL_TRENCH", "missing-geometry-layout", "geometry_layout.entities",
          "geometry_layout/entities"),
  ), power.run_l3_em_thermal_fem)
  full_study("thermal.study.json", thermal.evaluate_thermal_project, (
    Probe("THM-L3-CHF-001", "l3_coldplate_fem/chf_limit_w_cm2", 40, "coldplate_cht",
          "missing-evidence", "chf_limit_w_cm2"),
    Probe("THM-L3-THERMAL-STRESS-001", "l3_coldplate_fem/max_thermal_stress_mpa", 30, "coldplate_cht",
          "missing-or-invalid-max_thermal_stress_mpa", "coldplate_fem"),
    Probe("THM-HYDRAULIC-001", "coolant_loops/tcs_pump_head_bar", 0.5, "tcs_hydraulics",
          "missing-evidence", "tcs_pump_head_bar"),
    Probe("THM-MALDIST-001", "coolant_loops/manifold_header_dn_mm", 15, "rack_manifold_18u",
          "missing-evidence", "manifold_header_dn_mm"),
    Probe("THM-NPSH-001", "coolant_loops/tcs_static_precharge_bar", -0.6, "cdu_pump", "missing-evidence"),
    Probe("THM-DEWPOINT-001", "coolant_loops/tcs_supply_c", 12, "tcs_loop", "missing-evidence"),
    Probe("THM-FREEZE-001", "environment/outdoor_winter_min_c", -30, "fws_loop", "missing-evidence"),
    Probe("THM-GALVANIC-001", "tcs_wetted_materials", ["aluminum"], "tcs_wetted_materials",
          "missing-evidence", missing_path="equipment_refs/coldplate_slug"),
    Probe("THM-WATERHAMMER-001", "water_hammer/valve_closure_s", 0.05, "water_hammer_moc",
          "missing-evidence", "valve_closure_s"),
    Probe("THM-JUNCTION-001", "l3_coldplate_fem/die_width_mm", 8, "gpu_junction_chain",
          "missing-evidence", "die_width_mm"),
    Probe("THM-TRANSIENT-001", "transient_fault/buffer_volume_m3", 0.05, "buffer_ride_through",
          "missing-evidence", "buffer_volume_m3"),
    Probe("THM-AIR-BALANCE-001", "it_load/total_it_kw", 6000, "room_air_crah", "missing-evidence", "total_it_kw"),
    Probe("THM-OCCT-CLASH-001", "geometry_layout/entities/1/origin_m", [1.0, 0.4, 0],
          "CDU_2MW_1<->FILTER_25UM_1", "missing-geometry-layout", "geometry_layout.entities",
          "geometry_layout/entities"),
  ), thermal.run_l3_coldplate_fem)


def _six_domain(add, read):
  from texsys_domain_rc import aidc_safety_rc
  from texsys_domain_rc.eeo_interconnect import eeo_interconnect_study
  from texsys_domain_rc.eeo_power_integrity import eeo_power_integrity_study
  from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study
  from texsys_domain_rc.grc_extended import grc_routing_and_service_study
  from texsys_domain_rc.signoff_checks import signoff_readiness_study
  from texsys_domain_rc.src_dynamics_and_piping import src_dynamics_and_piping_study
  from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study
  from texsys_domain_rc.tsrc_sequence import tsrc_sequence_study
  from texsys_ocp_standards import evaluator as ocp

  rules, rules_digest = ocp.load_ruleset()

  def intent_check(data):
    findings = []
    ocp._evaluate_intent(intent=data, file_rel="src/aidc.intent.json", rules=rules, findings=findings)
    selected, = [item for item in findings if item["rule_id"] == probe.rule and item["object"] == probe.target]
    # The intent evaluator emits individual verdicts, including explicit pass.
    result = {"status": selected["status"], "finding": selected, "rules_digest": rules_digest,
              "violations": [], "unresolved": [], "scope": "intent-finding-only"}
    if selected["status"] == "fail":
      result["violations"].append({"rule": selected["rule_id"], "target": selected["object"],
                                   "message": selected["message"]})
    if selected["status"] == "indeterminate":
      result["unresolved"].append({"reason": selected["message"], "target": selected["object"]})
    return result

  for probe in (
    Probe("OCP-LC-HYD-001", "limits/max_tcs_dp_kpa", 300, "limits.max_tcs_dp_kpa",
          "Missing limits.max_tcs_dp_kpa; cannot verify secondary TCS pressure drop limit."),
    Probe("OCP-NV-EDPP-001", "nvidia_edpp/peak_edpp_power_kw", 320, "nvidia_edpp",
          "NVIDIA EDPp provisioning requires peak_edpp_power_kw, busway_provision_kw, smoothing_firmware, and observed_ramp_verified=true."),
    Probe("OCP-LC-CHEM-001", "coolant_chemistry/chloride_ppm", 50, "coolant_chemistry",
          "Coolant chemistry requires ph, chloride_ppm, conductivity_us_cm (and pg_vol_pct for glycol)."),
  ):
    add(read("aidc.intent.json"), intent_check, probe, ocp._evaluate_intent)

  def sequence(data):
    return tsrc_sequence_study(data["system"], data["procedures"])

  def thermal(data):
    return trc_thermal_envelope_study(data["thermal"], frc_liquid_cooling_study(data["fluid"]))

  # Consume only literal input from the tests shipped by the locked package.
  # Never import or evaluate the test module, and never claim a real UL test.
  path = Path(aidc_safety_rc.__file__).resolve().parents[2] / "tests/test_aidc_safety_rc.py"
  fixtures = [n for n in ast.parse(path.read_bytes()).body
              if isinstance(n, ast.FunctionDef) and n.name == "_sample_safety_input"]
  fixture, = fixtures
  statement, = fixture.body
  if not isinstance(statement, ast.Return):
    raise ValueError("Safety regression fixture must be a literal")
  safety = ast.literal_eval(statement.value)
  safety["battery_zones"][0]["ul9540a_test_ref"] = "synthetic-regression-only"
  for rule, section, key, value, reason in (
    ("EEO-ARC-001", "electrical_nodes", "incident_energy_cal_cm2", 12, "missing-arc-flash-basis"),
    ("EEO-DCINT-002", "electrical_nodes", "dc_interrupt_ka", 15, "missing-dc-interrupt-rating"),
    ("FIRE-BAT-001", "battery_zones", "exhaust_flow_m3_h", 60, "missing-battery-vent-data"),
    ("FIRE-ROOM-002", "gas_suppression_zones", "installed_vent_area_m2", 0.01, "missing-pressure-vent-data"),
    ("SRC-WHEEL-002", "heavy_rack_transits", "slab_punching_limit_kn", 4, "missing-heavy-transit-data"),
    ("GRC-TRANSIT-001", "heavy_rack_transits", "min_clear_height_m", 2, "missing-heavy-transit-data"),
  ):
    add(safety, aidc_safety_rc.aidc_safety_study,
        Probe(rule, f"{section}/0/{key}", value, safety[section][0]["id"], reason))

  def links(data):
    return eeo_interconnect_study(data["catalog"], data["topology"])

  # Explicit synthetic route surveys on two existing links. Keep the complete
  # amended normal input in the report, including the independent ELS.
  topology = read("eeo-topology.json")
  a, b = topology["links"][:2]
  a.update(srlg_ids=["test-A"], srlg_complete=True)
  b.update(srlg_ids=["test-B"], srlg_complete=True)
  a["segments"][0]["tray_ids"] = ["tray-A"]
  b["segments"][0]["tray_ids"] = ["tray-B"]
  b["cpo_engine"]["els_id"] = "test-source-B"
  topology["rail_isolation_groups"] = [{"id": "test-rails", "links": [a["id"], b["id"]]}]
  topology["srlg_diverse_pairs"] = [{"id": "test-pair", "link_a": a["id"], "link_b": b["id"]}]
  for probe in (
    Probe("EEO-SRLG-VIOLATION", "topology/links/1/srlg_ids", ["test-A"],
          "test-pair", "incomplete-srlg-inventory", missing_path="topology/links/1/srlg_complete"),
    Probe("EEO-RAIL-SHARED-TRAY", "topology/links/1/segments/0/tray_ids", ["tray-A"],
          "test-rails", "missing-rail-link", missing_path="topology/rail_isolation_groups/0/links",
          missing_replacement=([a["id"], "absent-link"],)),
  ):
    add({"catalog": read("eeo-catalog.json"), "topology": topology}, links, probe, eeo_interconnect_study)
  add(read("grc-study.json"), grc_routing_and_service_study, Probe(
    "GRC-SERVICE-ENV-001", "obstacles/0/min_m", [1.5, 1, 0], "CDU-01-FX-SERVICE",
    "incomplete-obstacle-inventory", "service_envelopes", "obstacles_complete",
  ))
  control = {"system": read("tsrc-system.json"), "procedures": read("tsrc-procedures.json")}
  recovery = "procedures/recovery_cases/0/"
  battery = "BATT-RIDE-THROUGH"
  for probe in (
    Probe("TSRC-GENSET-STEP-001", "procedures/genset_step_cases/0/freq_drop_pct", 18,
          "GENSET1-G2-STEP", "missing-genset-step-metrics"),
    Probe("TSRC-COLDSTART-DEADLINE", "system/boot_nodes/2/startup_s", 50, "cold-start-dag",
          "missing-startup-duration", "CDU-PUMP-1"),
    Probe("TSRC-COLDSTART-INRUSH", "system/boot_nodes/2/peak_inrush_kw", 800, "B2",
          "missing-inrush-data", "CDU-PUMP-1"),
    Probe("TSRC-COLDSTART-DEADLOCK", "system/boot_nodes/0/prerequisites", ["CDU-PUMP-1"],
          "cold-start-dag", "missing-boot-prerequisite", "GENSET-1", missing_replacement=(["absent-node"],)),
    Probe("TSRC-LOTO-VIOLATION", "procedures/op_sequences/0/steps/0/set_state/loto_engaged", False,
          "BMQC-BRANCH-SWAP:swap_coupler", "missing-loto-state", missing_replacement=(None,)),
    Probe("TSRC-OPS-UNSAFE-STATE", "procedures/op_sequences/0/steps/0/set_state/valve_open", True,
          "BMQC-BRANCH-SWAP:engage_loto", "missing-forbidden-states", "forbidden_states",
          "system/forbidden_states", message_contains="UNSAFE-LOTO"),
    Probe("TSRC-RECOVERY-GAP", recovery + "hold_up_s", 40, battery, "missing-recovery-timing"),
    Probe("TSRC-INTERLOCK-ORDER", recovery + "events/agent_released", 6, battery, "missing-interlock-event"),
    Probe("TSRC-INTERLOCK-CLOCK-AMBIGUITY", recovery + "clock_uncertainty_s", 3, battery,
          "missing-interlock-event", missing_path=recovery + "events/damper_closed"),
    Probe("TSRC-FAILSAFE-MISCONFIG", "system/actuators/TCS-ISOL-VALVE/fail_position", "FC",
          "TCS-ISOL-VALVE", "missing-fail-safe-position"),
  ):
    add(control, sequence, probe, tsrc_sequence_study)
  signoff = read("signoff-readiness.json")
  for probe in (
    Probe("FIRE-ROOM-NEG-002", "clean_agent_enclosures/0/hold_time_min", 5, "CLEAN-AGENT-VAULT1", "missing-hold-time",
          invariant="INV-FIR-001", message_contains="hold"),
    Probe("FIRE-ROOM-NEG-002", "clean_agent_enclosures/0/peak_negative_pressure_pa", -400,
          "CLEAN-AGENT-VAULT1", "missing-negative-pressure-relief", invariant="INV-FIR-002", message_contains="negative"),
    Probe("TOPO-AVAIL-001", "topology_redundancy/0/edges/2/capacity_kw", 50,
          "HALL1-2N-POWER", "missing-edge-capacity"),
    Probe("IST-COVERAGE-002", "ist_matrices/0/executed_cells/0/passed", False, "HALL1-L5-IST", "pending-ist-cell-verdict"),
  ):
    add(signoff, signoff_readiness_study, probe)
  fluid = read("frc-study.json")
  for probe in (
    Probe("FRC-FILT-FOUL-001", "coolant_loops/0/filter_rating_um", 80, "TCS-LOOP-A", "unqualified-microchannel-filtration"),
    Probe("FRC-MATCOMP-001", "coolant_loops/0/chloride_ppm", 40, "TCS-LOOP-A", "missing-coolant-chemistry"),
    Probe("FRC-BOIL-002", "coldplates_and_pumps/0/plate_outlet_temp_c", 125,
          "RACK01-CP-PUMP", "incomplete-coldplate-subcooling-inputs"),
    Probe("FRC-NPSH-001", "coldplates_and_pumps/0/pump_suction_abs_kpa", 30,
          "RACK01-CP-PUMP", "incomplete-pump-npsh-inputs"),
    Probe("FRC-COUPLER-BRANCH-001", "branch_manifolds/0/liquid_heat_kw", 160,
          "RACK01-BMQC-MANIFOLD", "missing-branch-thermal-flow"),
    Probe("FRC-TRC-DEW-001", "exposed_surfaces/0/surface_temp_c", 5, "TCS-RETURN-PIPE", "missing-condensation-params"),
  ):
    add(fluid, frc_liquid_cooling_study, probe)
  for probe in (
    Probe("TRC-TWOPHASE-CHF-001", "thermal/two_phase_plates/0/heat_flux_w_cm2", 150, "FUTURE-2P-EVAP", "missing-chf-flux-bounds"),
    Probe("TRC-HOTSPOT-001", "thermal/hotspot_devices/0/r_tim_k_w", 0.03, "RUBIN-GPU-PKG", "missing-hotspot-resistance-chain"),
    Probe("TRC-RECIRC-ROM-001", "thermal/thermal_zones/0/shi", 0.3, "HALL1-A1-H1", "missing-recirculation-basis"),
    Probe("TRC-ENERGY-BALANCE-001", "thermal/energy_boundaries/0/electrical_input_kw", 150,
          "RACK01-120KW-BALANCE", "missing-energy-balance-terms"),
  ):
    add({"thermal": read("trc-study.json"), "fluid": fluid}, thermal, probe, trc_thermal_envelope_study)
  for file, fn, cases in (
    ("src-study.json", src_dynamics_and_piping_study, [
      ("SRC-SEISMIC-ANCHOR-001", "seismic_anchors/0/anchor_shear_capacity_kn", 1, "missing-anchor-capacity"),
      ("SRC-VIB-ISO-001", "rotating_equipment/0/operating_freq_hz", 8, "missing-vibration-params"),
      ("SRC-FSI-HAMMER-001", "water_hammer_events/0/support_dynamic_rating_kn", 30, "missing-fsi-hammer-params"),
      ("SRC-THERMEXP-003", "pipe_thermal_runs/0/anchor_capacity_kn", 10, "missing-pipe-thermexp-params"),
    ]),
    ("grc-study.json", grc_routing_and_service_study, [
      ("GRC-TRAY-FILL-001", "pathway_trays/0/usable_area_mm2", 2000, "missing-tray-capacity"),
      ("GRC-CABLE-BEND-001", "cable_routes/0/min_bend_radius_installed_m", 0.3, "missing-bend-radius-limit"),
      ("GRC-TRANSIT-ROT-002", "rotated_transits/0/opening_clear_width_m", 0.4, "missing-rotated-transit-dims"),
      ("GRC-LIVEEXP-003", "live_expansion_zones/0/dust_barrier_verified", False, "missing-live-expansion-survey"),
    ]),
    ("eeo-power-integrity.json", eeo_power_integrity_study, [
      ("EEO-PI-DROOP-001", "pi_buses/0/step_current_a", 4000, "missing-pi-droop-params"),
      ("EEO-HVDC-800V-001", "hvdc_800v_racks/0/settling_time_ms", 5, "missing-hvdc-800v-basis"),
      ("EEO-HPRV2-RIPPLE-001", "hprv2_shelves/0/measured_ripple_mvpp", 2000, "invalid-ripple-measurement-bw"),
    ]),
  ):
    study = read(file)
    for rule, path, value, reason in cases:
      target = study[path.split("/")[0]][0]["id"]
      add(study, fn, Probe(rule, path, value, target, reason))


def _attestation_trial(add, design):
  """Exercise the admission boundary with a real locked DC solve under a synthetic result protocol."""
  from texsys.derivation import external_solver_value_digest
  from texsys_domain_rc.derived_pipeline import review_attestation
  from texsys_domain_rc.network_solvers import solve_electrical_network

  root = ROOT / "examples" / ROW
  net = design["electrical_network"]
  result = solve_electrical_network(**{k: net[k] for k in ("buses", "branches", "sources", "loads")})
  source, = net["sources"]
  bus = source["bus_id"]
  field = f"pi_buses[{bus}].branch_resistance_ohm"
  value = result["buses"][bus]["thevenin_r_ohm"]
  if not result["converged"] or value != source["r_thevenin_ohm"]:
    raise RuntimeError("Source impedance reference mismatch")
  document = {
    "schema_version": 1, "kind": "texsys.external-solver-result", "field_path": field, "unit": "Ohm",
    "input_digest": canonical_digest(design), "value": value, "producer": "synthetic:dc-source-impedance",
    "solver_version": file_digest(Path(solve_electrical_network.__code__.co_filename)),
    "residual": result["fixed_point_residual_v"], "converged": result["converged"],
    "lock_digest": file_digest(root / "texsys.lock"), "project_digest": file_digest(root / "texsys.toml"),
  }
  work = root / "build"
  work.mkdir(exist_ok=True)
  with tempfile.TemporaryDirectory(dir=work, prefix="attestation-") as tmp:
    file = Path(tmp) / "transfer.json"
    write_json(file, document)
    relative = file.relative_to(root).as_posix()
    base = {"source": document, "claim": value}

    def solve(data):
      observation = data.get("claim")
      path = relative if observation is not None else relative + ".absent"
      claim = value if observation is None else observation
      envelope = {**data["source"], "value": claim, "source": path, "source_path": path, "source_digest": file_digest(file),
                  "value_digest": external_solver_value_digest(field, claim, "Ohm")}
      check = review_attestation(field, "Ohm", document["input_digest"], envelope, root)
      check["source_digest"] = envelope["source_digest"]
      return check

    add(base, solve, Probe("TRUST-EXTERNAL-ATTESTATION-001", "claim", value * 2, field,
                           "missing-external-solver-source", message_contains="result value differs"), review_attestation)


def _source_trials(add, design, assembly):
  """Admit only the selected project source and a single, correctly bound BOM claim."""
  from texsys.locked_assets import locked_module, locked_package_roots
  from texsys.pdk import load_pdk_module
  from texsys_datacenter.judge_adapter import DatacenterJudgeProvider
  from texsys_domain_rc.derived_pipeline import review_wetted_material

  sys.path.insert(0, str(ROOT))
  from tools.aidc_families import wetted_source
  project = ROOT / "examples" / ROW
  provider = DatacenterJudgeProvider()
  selected = provider.find_design_document(project, "src")
  if not selected or selected.document != design:
    raise RuntimeError("Design selection changed")

  def source(data):
    return provider.assess_design_source(project, design, data)

  add(selected.metadata, source,
      Probe("JUDGE-SOURCE-AUTHORITY-001", "document_digest", canonical_digest({}), selected.metadata["path"],
            "missing-source-metadata", message_contains="current project selection"), provider.assess_design_source)
  ref = assembly["families"]["coldplate"]
  module = load_pdk_module(locked_module(locked_package_roots(project), ref))
  claim = wetted_source(module, ref)
  target = "coldplate.wetted_material"

  def material(data):
    return review_wetted_material("coldplate", ref, module, data)

  # The injected claim is always a copy, never a modification of the PDK or an installed material.
  for rule, field, value, text in (
      ("TRUST-PDK-LOCK-001", "value", "synthetic-substitution", "differs from the locked specification"),
      ("TRUST-COMPATIBILITY-DEFAULT-001", "producer", "compatibility-default", "Compatibility default"),
      ("TRUST-EXPLICIT-OVERRIDE-001", "producer", "design-input:explicit-override", "Explicit design override"),
      ("TRUST-SIMREADY-UNCALIBRATED-001", "state", "uncalibrated-reference", "Uncalibrated component"),
      ("MISSING-DERIVATION-CHAIN", "source_digest", canonical_digest({}), "does not resolve"),
  ):
    add(claim, material, Probe(rule, field, value, target, "missing-material-evidence", message_contains=text),
        review_wetted_material)


def _row(add, read):
  from texsys_datacenter.synthesis import evaluate_floor_patch, row_floor_trial
  from texsys.locked_assets import locked_package_roots
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

  def verify(data):
    # This is a compatibility-mode rule regression only. Keep the policy warnings.
    result = compile_and_verify_derived_design(data, base_dir=ROOT / "examples" / ROW, strict_derived=False)
    if result["design_digest"] != canonical_digest(data):
      raise RuntimeError("Stale derived design")
    return result

  design = read("derived-design.json")
  _attestation_trial(add, design)
  explicit = deepcopy(design)
  cabinet = explicit["placements"][0]
  cabinet["representation"] = "engineering_brep"
  add(explicit, verify, Probe("BREP-PROVENANCE-MISMATCH", "placements/0/representation", "promo_mesh",
                              cabinet["id"], "missing-geometry-provenance", missing_replacement=(None,),
                              message_contains="promo_mesh"), compile_and_verify_derived_design)
  assembly = read("assembly.json")
  _source_trials(add, design, assembly)
  floor = row_floor_trial(design, assembly, locked_package_roots(ROOT / "examples" / ROW))
  patch = floor["patches"][assembly["cdu_placement_id"]]["input"]
  add(patch, evaluate_floor_patch, Probe("DRC-FLOOR-LOAD", "limit_kpa", 5, patch["id"],
                                        "missing-or-invalid-floor-basis", message_contains="distributed pressure"))
  trial = {**design, "moc_hotswap": read("tray-reference.json")}
  add(trial, verify,
      Probe("FRC-MOC-SURGE-001", "moc_hotswap/tank_precharge_kpa", 100.0, "moc_hotswap",
            "missing-moc-precharge", message_contains="MOC-cavitation-underpressure"),
      compile_and_verify_derived_design)
  for probe in (
    Probe("EEO-BRANCH-AMPACITY-001", "electrical_network/branches/0/ampacity_a", 4000,
          "DC-BUS-1", "missing-or-invalid-ampacity", message_contains="exceeds"),
    Probe("GRC-BVH-3D-CLASH", "placements/1/origin_m", [3.2, 2, 0], "NVL-ROW1-01 <-> NVL-ROW1-02",
          "missing-rack-placement", "SU1-RK02", "placements", message_contains="penetration"),
    Probe("GRC-RACK-PLACEMENT-001", "racks/1/placement_id", "NVL-ROW1-01", "SU1-RK02",
          "missing-rack-placement", missing_replacement=("ABSENT",), message_contains="Conflicting placement"),
    Probe("FRC-RACK-SUPPLY-001", "hydraulic_network/pipes/3/diameter_mm", 10,
          "BR-POD1", "missing-hydraulic-pipe-id", "SU1-RK01", "racks/0/hydraulic_pipe_id",
          message_contains="cannot supply SU1-RK01"),
  ):
    add(design, verify, probe, compile_and_verify_derived_design)


def _target(name, target, artifact):
  """Resolve the immutable receipt of the actual locked build, never a pre-existing output by name."""
  from texsys.project_operations import run_project_operation

  root = ROOT / "examples" / name
  outcome = run_project_operation(root, "build", {"targets": [target]})
  if outcome["status"] != "pass":
    raise RuntimeError(f"{target}: reference build failed")
  receipt = json.loads(Path(outcome["report"]).read_text())
  item, = [a for a in receipt["artifacts"] if a["path"] == artifact and a["target"] == target]
  path = root / item["stored_path"]
  if (not item["complete"] or item["partial"] or not path.resolve().is_relative_to(root / "build" / "runs")
      or path.resolve() != path or file_digest(path) != item["digest"]):
    raise RuntimeError(f"{target}: unverified or partial source")
  return json.loads(path.read_text()), item["digest"]


def _foundations(add, read):
  from texsys_datacenter_reference.lateral_study import evaluate_pad_actions

  case, pad = "seismic/x+1/ecc+1/y+1", "P-1-A"
  data, digest = _target(REFERENCE, "dcr:lateral-study", "build/datacenter-reference/spatial/lateral-study.json")
  basis = data["cases"][case]["foundations"][pad]["contact_basis"]
  if (basis["size_m"] != read("structure.json")["pad"]["overrides_m"][pad][:2]
      or basis["soil_friction_coefficient"] != read("lateral-actions.json")["soil_friction_coefficient"]
      or basis["bearing_limit_kpa"] != read("structure-loads.json")["bearing_limit_kpa"]):
    raise RuntimeError("Lateral study does not match the current design")
  for rule, key, fault, message in (
    ("AIDC_LATERAL_BEARING", "bearing_limit_kpa", 50, "bearing demand/capacity"),
    ("AIDC_LATERAL_SLIDING", "soil_friction_coefficient", 0.15, "sliding demand/capacity"),
    ("AIDC_LATERAL_CONTACT", "normal_low_kn", 30, "overturned"),
  ):
    add({**basis, "case": case, "source_digest": digest}, evaluate_pad_actions,
        Probe(rule, key, fault, pad, "missing-or-invalid-pad-basis", message_contains=message))


def _egress(add, read):
  from texsys_fire_protection.egress import EgressLink, evaluate_egress

  data, digest = _target(HYBRID, "datacenter:egress-study", "build/datacenter/egress-study.json")
  if data["invalid_links"] or data["cases"]["normal"]["status"] != "pass":
    raise RuntimeError("Reference egress network has invalid openings")
  cfg = read("egress.study.json")
  occupants = {key: row["occupants"] for key, row in data["cases"]["normal"]["origins"].items()}
  graph = {key: {k: v for k, v in row.items() if k != "points_m"} for key, row in data["links"].items()}

  def verify(sample):
    links = {k: EgressLink(**v) for k, v in sample["links"].items()}
    return evaluate_egress(links, sample["occupants"], sample["exits"], sample["minimum_width"], sample["people_per_m"],
                           closed_links=set(sample["closed_links"]), closed_exits=set(sample["closed_exits"]),
                           width_overrides=sample["width_overrides"], max_access_m=sample.get("max_access_m"),
                           min_exits=sample.get("min_exits"), max_common_access_m=sample.get("max_common_access_m"))

  for case, probe in (
    ("normal", Probe("EGR-EXIT-ACCESS-001", "closed_links", ["L03/StairDoor-East"], "L03/Cooling",
                     "missing-egress-basis", "min_exits", "min_exits", message_contains="1 eligible exits")),
    ("normal", Probe("EGR-COMMON-ACCESS-001", "max_common_access_m", 8, "L01/Cooling",
                     "missing-egress-basis", "max_common_access_m", message_contains="8.65 m exceeds")),
    ("normal", Probe("EGR-CLEAR-WIDTH-001", "width_overrides", {"Discharge-East": 1.0}, "Discharge-East",
                     "missing-egress-basis", "minimum_width.discharge", "minimum_width/discharge",
                     message_contains="clear width")),
    ("west-exit-out", Probe("EGR-SHARED-CAPACITY-001", "width_overrides", {"Discharge-East": 1.2}, "egress-network",
                            "missing-egress-basis", "people_per_m.discharge", "people_per_m/discharge",
                            message_contains="68 occupants unassigned")),
  ):
    row = cfg["cases"][case]
    basis = {"case": case, "source_digest": digest, "links": graph, "occupants": occupants, "exits": data["exits"],
             "minimum_width": cfg["minimum_width_m"], "people_per_m": cfg["people_per_m"],
             "closed_links": row["closed_links"], "closed_exits": row["closed_exits"], "width_overrides": {},
             "max_access_m": row["max_access_m"], "max_common_access_m": cfg["max_common_access_m"],
             "min_exits": row["min_exits"]}
    add(basis, verify, probe, evaluate_egress)


def _air(add, read, directory):
  from texsys_hvac import airflow_cfd_openfoam as cfd

  study = read("thermal.study.json")
  cfg = study["l3_airflow_cfd"]
  it = study["it_load"]
  # This case is a two-rack numerical verification slice of the reference study.
  # Reject drift rather than silently changing the intended single-variable fault.
  if (it["total_it_kw"], it["rack_count"], it["liquid_cooling_fraction"],
      cfg["supply_temp_c"], cfg["supply_velocity_m_s"], cfg["max_rack_inlet_c"]) != (1600, 12, .85, 20, 1.25, 27):
    raise ValueError("thermal reference boundary changed, requalify duct controls")
  base = {"it_load": it, "l3_airflow_cfd": cfg}
  heat = round(2000 * it["total_it_kw"] * (1 - it["liquid_cooling_fraction"]) / it["rack_count"], 1)

  def run(sample):
    state = {20: "normal", 26: "fault", None: "missing"}[sample["l3_airflow_cfd"].get("supply_temp_c")]
    case = directory / state
    case.mkdir()
    result = cfd.run_hotspot_verification(sample, {"bay_air_heat_w": heat}, output_dir=case)
    for record in [result, *result.get("mesh_study", [])]:
      if record.get("vtk_files"):
        record["vtk_files"] = [Path(p).relative_to(directory).as_posix() for p in record["vtk_files"]
                               if Path(p).is_file()]
    if result.get("status") in {"pass", "fail"}:
      grids = result["mesh_study"]
      mixed = heat / (1.18 * 1005.0 * 1.4 * 1.2 * cfg["supply_velocity_m_s"])
      for r, grid in enumerate(grids, 1):
        rise = grid["outlet_flux_weighted_k"] - (grid["supply_temp_c"] + 273.15)
        preheat = [v - grid["supply_temp_c"] for v in grid["rack_inlet_probes_c"]]
        grid["bulk_reference"] = {"rise_k": mixed, "preheat_k": mixed / 12,
                                  "mixed_difference_k": rise - mixed,
                                  "probe_differences_k": [v - mixed / 12 for v in preheat]}
        if (len(grids) != 3 or not grid["converged"] or grid["mesh_cells"] != 504*r**3
            or grid["boundary_flux"]["heated_cells"] != 336*r**3 or len(grid["boundary_flux"]["matching_probe_cells"]) != 5
            or abs(rise - mixed) >= .01 * mixed or any(abs(v - mixed / 12) >= .5 for v in preheat)):
          raise ValueError(f"{state} grid {r} is not a verified duct solution")
    return result

  add(base, run, Probe("THM-L3-CFD-HOTSPOT-001", "l3_airflow_cfd/supply_temp_c", 26.0, "verification_duct",
                       missing_reason="unbound-or-invalid-cfd-boundary", message_contains="max rack inlet"),
      cfd.run_hotspot_verification)


def _project(name: str, air_evidence: Path | None = None) -> dict:
  root = ROOT / "examples" / name
  sources = {"texsys.lock": file_digest(root / "texsys.lock"), "texsys.toml": file_digest(root / "texsys.toml")}
  required = {AIR: {"texsys_hvac"}, INDUSTRIAL: {"texsys_fire_protection", "texsys_structure", "texsys_electrical", "texsys_hvac"},
              SIX_DOMAIN: {"texsys_domain_rc", "texsys_ocp_standards"},
              ROW: {"texsys_domain_rc", "texsys_datacenter"}, HALL: {"texsys_structure"}, CONTAINER: {"texsys_structure"},
              REFERENCE: {"texsys_datacenter_reference", "texsys_structure"},
              HYBRID: {"texsys_datacenter", "texsys_fire_protection"}}[name]
  runtime = runtime_status(root)
  if runtime["status"] != "ready" or not required <= {m for p in runtime["packages"] for m in p["modules"]}:
    raise RuntimeError(f"{name}: missing locked solver modules or invalid lock: {runtime['errors']}")
  load_project_packages(root)
  probes = []

  def read(file):
    path = root / "src" / file
    sources[f"src/{file}"] = file_digest(path)
    return json.loads(path.read_text(encoding="utf-8"))

  def add(base, fn, probe, evaluator=None):
    evaluator = evaluator or fn
    source = Path(sys.modules[evaluator.__module__].__file__).resolve()
    if source != _module_file(evaluator.__module__):
      raise RuntimeError(f"Solver at unexpected source: {source}")
    probes.append({"module": evaluator.__module__, "function": evaluator.__name__, "solver_digest": file_digest(source),
                   **_run_probe(base, fn, probe)})

  if name == AIR:
    if air_evidence is None:
      raise ValueError("Raw OpenFOAM evidence directory required")
    air_evidence.mkdir(parents=True)
    _air(add, read, air_evidence)
  else:
    {INDUSTRIAL: _industrial, SIX_DOMAIN: _six_domain, ROW: _row, HALL: _hall, CONTAINER: _container,
     REFERENCE: _foundations, HYBRID: _egress}[name](add, read)
  if any(file_digest(root / file) != digest for file, digest in sources.items()):
    raise RuntimeError(f"{name}: inputs changed")
  load_project_packages(root)
  return {"project": name, "sources": sources, "runtime": runtime,
          "probes": probes, "evidence_class": "synthetic-regression"}


def _coverage(records, probes):
  assigned = set()
  verified = set()
  execution_errors = []
  for row in records:
    matches = []
    for i, probe in enumerate(probes):
      if (probe["module"], probe["rule"]) != (row["module"], row["key"]):
        continue
      if probe["invariant"] and probe["invariant"] != row["invariant"]:
        continue
      assigned.add(i)
      good = probe["matches"] and probe["solver_digest"] == row["sha256"] and bool(row["lines"])
      if good:
        verified.add(i)
      for case, run in probe["runs"].items():
        if run["result"].get("status") == "error":
          execution_errors.append({"rule": probe["rule"], "case": case, "target": probe["target"]})
      matches.append(good)
    row["verification"] = "not-run" if not matches else "pass" if all(matches) else "fail"
    if not matches:
      row["not_run_reason"] = _pending_basis(row)
  gaps = [r for r in records if not r["lines"] or r["verification"] == "fail"]
  orphaned = [p["rule"] for i, p in enumerate(probes) if i not in assigned]
  pending = [r for r in records if r["verification"] == "not-run"]
  # A regression audit can disprove coverage. It cannot close the project evidence gaps.
  return {
    "status": "error" if execution_errors else "fail" if gaps or orphaned or not probes else "indeterminate",
    "verified_probes": len(verified), "total_probes": len(probes),
    "verified_rule_ids": len({probes[i]["rule"] for i in verified}),
    "total_rule_ids": len({r["key"] for r in records if r["kind"] == "rule"}),
    "unexecuted": sorted({r["key"] for r in pending if r["kind"] == "rule"}),
    "unexecuted_fields": sorted({r["key"] for r in pending if r["kind"] == "result-field"}),
    "errors": gaps, "execution_errors": execution_errors, "orphaned_probes": orphaned,
    "scope": "Synthetic rule regression only. Project-specific evidence and independent sign-off remain required.",
  }


def _pending_basis(row):
  key = row["key"]
  if row["kind"] == "result-field":
    return "只有结果字段，尚无逐条可命中的独立规则。"
  if key == "THM-L3-CFD-HOTSPOT-001":
    return "未执行三维流体域的正常、故障和缺依据对账。"
  if row["invariant"] == "INV-CTL-004":
    return "证据链、兼容模式告警或外部背书尚无本项独立三态对账。"
  return "尚无同一项目锁下、能命中本项的完整三态对账。"


def audit(air_evidence: Path | None = None) -> dict:
  inputs = {"registry": REGISTRY, "driver": Path(__file__), "uv_lock": ROOT / "uv.lock"}
  digests = {name: file_digest(file) for name, file in inputs.items()}
  data = json.loads(REGISTRY.read_text(encoding="utf-8"))
  report = {"schema_version": 1, "kind": "texsys.invariant-review", **digests,
            "records": locate(data), "projects": [], "invariant_count": len(data["invariants"])}
  probes = []
  for name in (*PROJECTS, AIR) if air_evidence else PROJECTS:
    # Activating two independent package graphs in one interpreter is forbidden.
    args = ["uv", "run", "--locked", str(Path(__file__).resolve()), "--project-probe", name]
    if name == AIR:
      args.extend(["--air-evidence", str(air_evidence.resolve())])
    run = subprocess.run(args,
                         cwd=ROOT, capture_output=True, text=True, timeout=600)
    if run.returncode:
      raise RuntimeError(f"{name}: {run.stderr[-1600:]}")
    project = json.loads(run.stdout)
    if name == AIR:
      project["raw_fields"] = {p.relative_to(air_evidence).as_posix(): file_digest(p)
                               for p in sorted(air_evidence.rglob("*")) if p.is_file()}
      report["air_evidence_scope"] = "synthetic-vertical-duct-only"
    probes.extend(project["probes"])
    report["projects"].append(project)
  if any(file_digest(path) != digests[key] for key, path in inputs.items()) or report["records"] != locate(data):
    raise RuntimeError("Registry, driver, lock or solver sources changed during audit")
  report.update(_coverage(report["records"], probes))
  return report


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path)
  parser.add_argument("--air-evidence", type=Path, help="用锁定的 OpenFOAM 在新目录保留直管核验原始场")
  parser.add_argument("--project-probe", choices=(*PROJECTS, AIR), help=argparse.SUPPRESS)
  opts = parser.parse_args()
  if opts.project_probe:
    print(json.dumps(_project(opts.project_probe, opts.air_evidence), ensure_ascii=False, allow_nan=False))
    return 0
  if not opts.output:
    parser.error("--output required")
  try:
    report = audit(opts.air_evidence)
  except (OSError, ValueError, KeyError, TypeError, SyntaxError, RuntimeError, subprocess.SubprocessError) as error:
    report = {"status": "error", "reason": str(error)}
  report["digest"] = canonical_digest(report)
  write_json(opts.output, report)
  print(json.dumps({k: v for k, v in report.items() if k not in {"records", "projects", "errors"}}, ensure_ascii=False))
  return {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}[report["status"]]


if __name__ == "__main__":
  raise SystemExit(main())
