"""在一个锁定工程上重算单排扩容、失效、恢复与连续变更，或独立重放已有证据。"""

from __future__ import annotations

import argparse
from copy import deepcopy
from html import escape
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.judge_engine import _discover_judge_provider
from texsys.locked_assets import locked_package_roots
from texsys.overlays import load_overlay_bundle
from texsys.project import ProjectError
from texsys.status import combine_statuses, status_exit_code

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "examples/aidc-row-study"
SOURCES = ("texsys.toml", "texsys.lock", "src/derived-design.json", "src/assembly.json", "src/faults.json", "src/study.json", "src/geometry.json", "src/candidates.json", "src/surge.json", "src/air-trial.json")
TOOLS = ("tools/verify_aidc_row.py", "tools/aidc_families.py", "tools/row_visual.py", "tools/row_geometry.py", "tools/row_review.py", "tools/row_flow_reference.py", "tools/row_substitutions.py",
         "tools/row_beam.py", "tools/row_supports.py", "tools/row_air_case.py", "tools/row_air_reference.py", "tools/review_row_air.py", "uv.lock", "pyproject.toml")


def _one(items: list[dict], key: str) -> dict:
  match, = [item for item in items if item["id"] == key]
  return match


def _bounds(doc: dict, study: dict, *, baseline: bool) -> dict:
  fixed = {key: doc.get(key) for key in ("frame", "site_conditions", "obstacles", "min_3d_clearance_m")}
  expected = 135 if baseline else 180
  observations = {
    "site": canonical_digest(fixed) == study["site_digest"],
    "rack_targets": sorted((r["id"], r["power_kw"]) for r in doc["racks"])
    == [("SU1-RK01", expected), ("SU1-RK02", expected)],
    "feeder": [(v["id"], v["p_kw"]) for v in doc["electrical_network"]["loads"]] == [("POD1-DC", 3600)],
    "power_redundancy": doc["power_redundancy"] == "2N",
    "cdu_redundancy": doc["cdu_redundancy"] == "N+1",
  }
  return {"status": "pass" if all(observations.values()) else "fail", "checks": observations}


def cases(doc: dict, study: dict):
  """Historical and change experiments are isolated copies. 'joint' is exactly the user's current source."""
  baseline = deepcopy(doc)
  for r in baseline["racks"]:
    r.update(power_kw=135, branch_count=18)
  for pipe in baseline["hydraulic_network"]["pipes"]:
    if pipe["id"] in ("BR-POD1", "BR-POD2"):
      pipe["kv_m3_h_bar"] = study["baseline_test_kv"]
  yield "baseline", None, baseline
  upgrade = deepcopy(baseline)
  for r in upgrade["racks"]:
    r.update(power_kw=180)
  yield "load-only", "baseline", deepcopy(upgrade)
  _one(upgrade["hydraulic_network"]["pipes"], "HDR-N")["diameter_mm"] = 80
  _one(upgrade["electrical_network"]["branches"], "DC-BUS-1").update(r_ohm=0.004, ampacity_a=3800)
  yield "upgrade", "load-only", upgrade
  partial = deepcopy(upgrade)
  for r in partial["racks"]:
    r["branch_count"] = 24
  yield "partial", "upgrade", partial
  yield "joint", "partial", doc
  missing = deepcopy(doc)
  _one(missing["racks"], "SU1-RK01").pop("coupler_family", None)
  yield "missing", "joint", missing
  first = deepcopy(doc)
  _one(first["electrical_network"]["branches"], "DC-BUS-1")["ampacity_a"] = 4500
  yield "change-1", "joint", first
  second = deepcopy(first)
  _one(second["hydraulic_network"]["pipes"], "BR-POD1")["diameter_mm"] = 5
  yield "change-2", "change-1", second
  yield "restored", "change-2", deepcopy(doc)


def _reference(doc: dict, result: dict) -> dict:
  """独立复算两节点恒功率高压根、源功率、节点连续性、定 Kv 阀耗压上界和热平衡。"""
  network = doc["electrical_network"]
  source, = network["sources"]
  line, = network["branches"]
  load, = network["loads"]
  v = 1000 * _one(network["buses"], source["bus_id"])["base_kv"] * source["v_pu"]
  p = 1000 * load["p_kw"]
  r = source["r_thevenin_ohm"] + line["r_ohm"]
  if v**2 < 4 * r * p:
    return {"status": "fail", "reason": "no-real-dc-root"}
  domains = result["domain_results"]
  elec, hyd = domains["electrical_network"], domains["hydraulic_network"]
  if not elec["converged"] or not hyd["converged"]:
    return {"status": "indeterminate", "reason": "unavailable-network-solution"}
  amps = 2 * p / (v + math.sqrt(v**2 - 4 * r * p))
  solved = elec["branches"][line["id"]]["current_a"]
  net = doc["hydraulic_network"]
  density = net["fluid"]["density_kg_m3"] / 1000
  cp = net["fluid"]["cp_kj_kg_k"]
  continuity, thermal = {}, {}
  for node in net["nodes"]:
    if node["kind"] == "junction":
      nid = node["id"]
      continuity[nid] = sum(
        ((pipe["to_node"] == nid) - (pipe["from_node"] == nid)) * hyd["pipes"][pipe["id"]]["flow_lpm"]
        for pipe in net["pipes"]
      ) - node["demand_lpm"]
  power_residual = solved * v - solved**2 * r - p
  good = abs(solved - amps) <= 0.001 and abs(power_residual) < 0.01 and all(abs(q) < 1e-4 for q in continuity.values())
  complete = True
  for rack in doc["racks"]:
    rid = rack["id"]
    supply = domains["rack_supply"].get(rid, {})
    actual = supply.get("delivered_lpm")
    if actual is None or actual <= 0 or supply.get("model") != "pressure-driven-fixed-kv":
      complete = False
      thermal[rid] = {"status": "indeterminate", "reason": "missing-pressure-driven-flow"}
      continue
    pipe = _one(net["pipes"], rack["hydraulic_pipe_id"])
    flow = hyd["pipes"][pipe["id"]]["flow_lpm"]
    valve_dp = 100 * density * (0.06 * flow / pipe["kv_m3_h_bar"])**2
    heat = rack["power_kw"] * rack["liquid_cooling_fraction"]
    dt = heat * 60 / (density * cp * flow)
    required = heat * 60 / (density * cp * rack["design_delta_t_k"])
    checks = (abs(actual - flow) <= 1e-6 and abs(required - supply["required_lpm"]) < 1e-6
              and valve_dp <= hyd["pipes"][pipe["id"]]["dp_kpa"] + 0.0001)
    good &= checks
    thermal[rid] = {"status": "pass" if checks else "fail", "valve_dp_kpa": valve_dp,
                    "required_lpm": required, "solved_lpm": flow, "return_c": doc["site_conditions"]["tcs_supply_c"] + dt,
                    "liquid_kw": heat, "air_kw": rack["power_kw"] - heat, "design_margin_lpm": flow - required}
  return {"status": ("pass" if complete else "indeterminate") if good else "fail",
          "scope": "numerical cross-check only", "dc_current_a": amps, "current_error_a": solved - amps,
          "source_kw": v * amps / 1000, "loss_kw": r * amps**2 / 1000, "power_residual_w": power_residual,
          "continuity_residual_lpm": continuity, "racks": thermal,
          "tolerance": {"current_a": 0.001, "power_w": 0.01, "continuity_lpm": 0.0001, "valve_dp_kpa": 0.0001}}


def _drawing(doc: dict, assembly: dict, report: dict) -> str:
  """Materialize only actual topology and unassigned load. Dashed links signify missing transformations."""
  lines = ['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="610" viewBox="0 0 1120 610">',
           '<rect width="1120" height="610" fill="#f7f9fa"/>',
           '<g font-family="sans-serif" font-size="17" fill="#173145">']
  def label(x, y, s, size=17):
    lines.append(f'<text x="{x}" y="{y}" font-size="{size}">{escape(str(s))}</text>')
  def edge(x, y, x2, y2, color):
    lines.append(f'<path d="M{x},{y} L{x2},{y2}" stroke="{color}" stroke-width="3"/>')
  label(40, 50, "单排液冷扩容   /   恒功率馈线与二次水路径", 27)
  label(40, 84, f'{report["design_digest"]}   ·   计算示意图，禁止用于施工', 14)
  label(40, 135, "直流单线", 20)
  label(198, 135, "   →   ".join(assembly["paths"]["dc"]), 19)
  b = assembly["balance"]
  label(198, 170, f'馈线 {doc["electrical_network"]["loads"][0]["p_kw"]} kW    ·    未分配 {b["unallocated_kw"]} kW'
                  "    ·    机柜转换与备用路径待核")
  edge(40, 202, 1080, 202, "#b7c8ce")
  label(40, 247, "二次水", 20)
  pos = {"CDU-OUT": (120, 387), "LOOP-N": (420, 310), "LOOP-S": (420, 474), "CDU-IN": (995, 387)}
  pipes = report["domain_results"]["hydraulic_network"]["pipes"]
  for p in doc["hydraulic_network"]["pipes"]:
    x, y = pos[p["from_node"]]
    x2, y2 = pos[p["to_node"]]
    q = pipes[p["id"]]["flow_lpm"]
    edge(x, y, x2, y2, "#11827e" if q >= 0 else "#c67a2e")
    if x == x2:
      label(x + 15, 397, f'{p["id"]}  {q:+.2f}')
    else:
      label((x + x2) // 2 - 85, 298 if min(y, y2) < 387 else 495, f'{p["id"]}  {q:+.2f}')
  for key, (x, y) in pos.items():
    lines.append(f'<circle cx="{x}" cy="{y}" r="6" fill="#173145"/>')
    label(x - 44, y - 16 if y == 387 else y + (-40 if y < 387 else 48), key)
  for rack in doc["racks"]:
    y = pos[pipes[rack["hydraulic_pipe_id"]]["from_node"]][1]
    label(620, y + (-40 if y < 387 else 48), f'{rack["id"]}  ·  {rack["power_kw"]} kW  ·  {rack["branch_count"]} 支路')
  label(40, 575, "流量单位 L/min，正向按源模型 from → to。定压边界与试验阀位，未核实一次侧和最终排热。", 16)
  return "\n".join([*lines, "</g></svg>"]) + "\n"


def _inputs(project: Path) -> dict:
  files = {}
  for name in SOURCES:
    path = project / name
    if path.resolve() != path:
      raise ProjectError(f"Linked project source: {name}")
    files[name] = file_digest(path)
  core = {p.relative_to(ROOT).as_posix(): file_digest(p) for p in sorted((ROOT / "src/texsys").rglob("*.py"))}
  return {"project": files, "kernel": canonical_digest(core), "tools": {n: file_digest(ROOT / n) for n in TOOLS}}


def _files(directory: Path) -> dict:
  if any(p.is_symlink() for p in directory.rglob("*")):
    raise ProjectError("Evidence bundle contains a link.")
  return {p.relative_to(directory).as_posix(): file_digest(p) for p in sorted(directory.rglob("*")) if p.is_file()}


def _gain_control(design, evidence, scenario, original, evaluate, audit, solve):
  """Repeat the exact pulse with the nominal gain. Only this field may differ."""
  cfg = deepcopy(scenario)
  cfg["controller"]["fault_gain"]["value"] = cfg["controller"]["gain"]["value"]
  reference = evaluate(design, evidence, cfg, hydraulic_solver=solve)
  review = audit(reference, design, evidence, cfg)
  key = "controller-oscillation"
  base = {s["id"]: s for s in original["scenarios"]}
  other = {s["id"]: s for s in reference["scenarios"]}
  same = sorted(k for k in base if k != key and other.get(k) == base[k])
  changed = reference["input_digest"] != original["input_digest"]
  status = review["status"]
  if status == "pass" and (len(same) != len(base) - 1 or base.keys() != other.keys()):
    status = "error"
  if status == "pass" and not changed:
    status = "indeterminate"
  return {"status": status, "evidence_class": "synthetic", "engineering_release": False,
          "design_digest": original["design_digest"], "original": original["input_digest"],
          "variant": reference["input_digest"], "variant_report_digest": reference["digest"],
          "field": "/controller/fault_gain/value", "prior": scenario["controller"]["fault_gain"]["value"],
          "replacement": cfg["controller"]["fault_gain"]["value"], "unchanged_cases": same,
          "case": other.get(key), "reference": review.get("cases", {}).get(key), "reason": review.get("reason")}


def generate(project: Path, directory: Path) -> dict:
  roots = locked_package_roots(project)
  provider = _discover_judge_provider(project)
  from texsys_datacenter.row_faults import run_row_faults
  from texsys_datacenter.row_surge import run_row_surge
  from texsys_datacenter.synthesis import row_floor_trial
  from texsys.locked_assets import locked_module
  from texsys.pdk import load_pdk_module
  from texsys_domain_rc.network_solvers import solve_hydraulic_network

  sys.path.insert(0, str(ROOT))
  from tools.aidc_families import assess_assembly
  from tools.row_visual import write_row_visual
  from tools.row_geometry import evaluate_row_geometry
  from tools.row_substitutions import review_candidates
  from tools.row_air_case import air_input
  from tools.row_supports import support_review
  from tools.row_review import check_events, check_wetted_sources, single_outages, specialty_inputs

  inputs = _inputs(project)
  snapshot = directory / "inputs"
  for name in SOURCES:
    target = snapshot / name
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_bytes((project / name).read_bytes())
    if file_digest(target) != inputs["project"][name]:
      raise ProjectError("Input changed during snapshot.")
  doc, assembly, scenario, study, geometry, catalog, surge_cfg, air_cfg = [
    json.loads((snapshot / f).read_text(encoding="utf-8")) for f in SOURCES[2:]
  ]
  connector = load_pdk_module(locked_module(roots, assembly["families"]["coupler"])).specification
  overlays = load_overlay_bundle(base_rules=provider.base_rules(), base_cost_quota=provider.default_cost_quota(),
                                 preset_weight_profiles=provider.preset_weight_profiles())
  history, previous = {}, {}
  for name, parent, design in cases(doc, study):
    bounds = _bounds(design, study, baseline=name == "baseline")
    evidence = provider.verify(project, design, overlays, mode="full")
    selection = assess_assembly(design, roots, assembly)
    measured = evaluate_row_geometry(design, roots, assembly, evidence, geometry)
    ref = _reference(design, evidence)
    if evidence["design_digest"] != canonical_digest(design):
      raise ProjectError("Verification was not produced from this case.")
    case = directory / name
    for filename, data in (("design", design), ("screen", evidence), ("assembly", selection), ("geometry", measured), ("reference", ref)):
      write_json(case / f"{filename}.json", data)
    components = {k: canonical_digest(v) for k, v in evidence["domain_results"].items()}
    components.update(geometry=canonical_digest(measured), assembly=canonical_digest(selection), reference=canonical_digest(ref))
    gates = {"boundary": bounds["status"], "screen": evidence["status"], "assembly": selection["status"],
             "geometry": measured["status"], "reference": ref["status"]}
    # Invalidated predecessors never lend a fault trajectory to a new operating point.
    faults = run_row_faults(design, evidence, scenario, hydraulic_solver=solve_hydraulic_network)
    events = check_events(faults, design, evidence, scenario)
    for label, report in (("faults", faults), ("event-reference", events)):
      write_json(case / f"{label}.json", report)
      gate = label.replace("-", "_")
      gates[gate] = report["status"]
      components[gate] = canonical_digest(report)
    if events["status"] == "pass":
      control = _gain_control(design, evidence, scenario, faults, run_row_faults, check_events, solve_hydraulic_network)
      write_json(case / "gain-control.json", control)
      components["gain_control"] = canonical_digest(control)
      gates["gain_control"] = control["status"]
    if name == "joint":
      # Replace the lone support-trial length with the geometry records for both runs.
      bom = [row for row in selection["bom"] if row["role"] != "tcs-straight"]
      write_json(case / "bom.json", [*bom, *measured["bom"]])
      if selection["geometry"] and selection.get("balance") and ref["status"] == "pass":
        write_json(case / "visual.json", write_row_visual(selection, case / "row.usda", roots))
        (case / "schematic.svg").write_text(_drawing(design, selection, evidence), encoding="utf-8")
    # Re-evaluate the authoritative input in strict mode. Never let compatibility defaults grant signoff.
    strict = provider.verify(project, design, overlays, mode="strict-derived")
    write_json(case / "strict.json", strict)
    gates["strict"] = strict["status"]
    outages = single_outages(design, evidence, solve_hydraulic_network)
    air = air_input(design, air_cfg, canonical_digest(inputs))
    specialties = specialty_inputs(design, evidence, selection, roots)
    cfd, = [row for row in specialties["evaluations"] if row["rule"] == "ROW-CFD"]
    if any(not math.isclose(cfd["load_case"]["air_kw"][z["rack"]] * 1000, z["heat_w"]) for z in air["zones"]):
      raise ProjectError("Inconsistent air heat partition.")
    cfd["trial_input_digest"] = air["input_digest"]
    substitutions = review_candidates(design, evidence, roots, catalog)
    surge = run_row_surge(design, evidence, surge_cfg, connector, hydraulic_solver=solve_hydraulic_network)
    water = check_wetted_sources(design, assembly, selection, roots)
    for kind, analysis in (("supports", support_review(design, assembly, selection, roots)),
                           ("wetted", water), ("outages", outages), ("specialties", specialties), ("substitutions", substitutions),
                           ("air-input", air), ("surge", surge), ("floor", row_floor_trial(design, assembly, roots))):
      write_json(case / f"{kind}.json", analysis)
      gates[kind] = analysis["status"]
      components[kind] = canonical_digest(analysis)
    gaps = specialties["evaluations"]
    previous[name] = design
    history[name] = {
      "design_digest": evidence["design_digest"], "parent": parent, "gates": gates, "bounds": bounds,
      "status": combine_statuses(gates.values()), "required_evidence": gaps,
      "parent_digest": history[parent]["design_digest"] if parent else None,
      "invalidated_inputs": sorted(k for k in design if not parent or previous[parent].get(k) != design[k]),
      "recomputed": sorted(components), "component_digests": components,
      "changed_results": sorted(k for k in components if not parent or history[parent]["component_digests"].get(k) != components[k]),
      "violations": evidence["violations"], "unresolved": evidence["unresolved"],
    }
  if inputs != _inputs(project) or roots != locked_package_roots(project):
    raise ProjectError("Source or dependency changed during verification.")
  summary = {"schema_version": 1, "kind": "texsys.aidc.row-study", "inputs": inputs,
             "input_digest": canonical_digest(inputs), "cases": history, "status": history["joint"]["status"],
             "engineering_release": False, "signed": False, "files": _files(directory)}
  write_json(directory / "report.json", summary)
  return summary


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--project", type=Path, default=DEFAULT)
  target = parser.add_mutually_exclusive_group(required=True)
  target.add_argument("--output", type=Path)
  target.add_argument("--verify", type=Path)
  args = parser.parse_args()
  project = args.project.resolve()
  try:
    if args.verify:
      previous = _files(args.verify)
      with TemporaryDirectory() as tmp:
        result = generate(project, Path(tmp))
        actual = _files(Path(tmp))
      changed = sorted(k for k in previous.keys() | actual.keys() if previous.get(k) != actual.get(k))
      if changed:
        print(json.dumps({"status": "indeterminate", "replay": "mismatch", "changed": changed}))
        return 3
    else:
      args.output.mkdir(exist_ok=False, parents=True)
      result = generate(project, args.output)
    print(json.dumps({"status": result["status"], "replay": "identical" if args.verify else "created",
                      "input_digest": result["input_digest"], "gates": result["cases"]["joint"]["gates"],
                      "screen": {k: v["gates"]["screen"] for k, v in result["cases"].items()}}, ensure_ascii=False))
    return status_exit_code(result["status"])
  except (FileNotFoundError, KeyError) as exc:
    print(json.dumps({"status": "indeterminate", "missing": str(exc)}))
    return 3
  except Exception as exc:
    print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
    return 2


if __name__ == "__main__":
  raise SystemExit(main())
