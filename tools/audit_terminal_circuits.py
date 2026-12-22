"""逐柜核算合成基准的阻力、流量、泵功与热量。独立于评分器。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.package_runtime import load_project_packages

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from benchmarks.harbor.validate_tasks import TASKS_DIR, run_oracle_solver, stage_local_workspace  # noqa: E402

TASKS = ("t09-l4-greenfield-hall", "t10-l4-greenfield-hot-climate", "t11-l4-greenfield-dense-eco")


def require(condition, message):
  if not condition:
    raise ValueError(message)


def pressure_loss(segment, flow_lpm, fluid):
  """Independent bisection of the turbulent Colebrook residual, using SI units."""
  d, rho = segment["diameter_mm"] / 1000, fluid["density_kg_m3"]
  u = flow_lpm / (15000 * math.pi * d**2)
  re = rho * u * d / fluid["viscosity_pa_s"]
  rough = segment["roughness_mm"] / segment["diameter_mm"]
  require(re >= 4000 and 0 <= rough < 0.05, "outside turbulent friction reference")
  lo, hi = 1.0, 50.0
  for _ in range(60):
    x = 0.5 * (lo + hi)
    if x + 2 * math.log10(rough / 3.7 + 2.51 * x / re) > 0:
      hi = x
    else:
      lo = x
  return (segment["length_m"] / (d * x**2) + segment["k_minor"]) * rho * u**2 / 2


def independent_checks(doc, result):
  net = doc["hydraulic_network"]
  hyd = result["domain_results"]["hydraulic_network"]
  supplies = result["domain_results"]["rack_supply"]
  pump, = net["pumps"]
  fluid = net["fluid"]
  supply, common, *terminals = net["pipes"]
  flow = {pid: data["flow_lpm"] for pid, data in hyd["pipes"].items()}
  q = flow[supply["id"]]
  require(set(supplies) == {r["id"] for r in doc["racks"]} == {p["terminal_rack_id"] for p in terminals}
          and len(supplies) == len(terminals), "terminal identity")
  qp = hyd["pumps"][pump["id"]]["flow_lpm"]
  balance = max(abs(q - sum(flow[p["id"]] for p in terminals)), abs(q - flow[common["id"]]), abs(q - qp))
  require(balance < 0.0001, "flow balance")
  drops = {p["id"]: pressure_loss(p, flow[p["id"]], fluid) for p in net["pipes"]}
  head = pump["shutoff_head_m"] - pump["curve_c_m_per_m3s2"] * (q / 60000)**2
  rise = head * 9.80665 * fluid["density_kg_m3"]
  shared = drops[supply["id"]] + drops[common["id"]]
  mismatch = max(abs(rise - shared - drops[p["id"]]) for p in terminals)
  work = q / 60000 * rise
  losses = sum(drops[pid] * value / 60000 for pid, value in flow.items())
  require(mismatch < 0.1 and abs(work - losses) < 0.02, "independent pump work and head closure")
  temperatures = {}
  for rack in doc["racks"]:
    rid = rack["id"]
    flow_lpm = flow[rack["hydraulic_pipe_id"]]
    item = supplies[rid]
    heat = rack["power_kw"] * rack["liquid_cooling_fraction"]
    rise_k = heat * 60000 / (flow_lpm * fluid["density_kg_m3"] * fluid["cp_kj_kg_k"])
    error = abs(doc["site_conditions"]["tcs_supply_c"] + rise_k - item["outlet_temp_c"])
    require(item["delivered_lpm"] == flow_lpm and error <= 0.00051, rid)
    temperatures[rid] = {"flow_lpm": flow_lpm, "required_lpm": item["required_lpm"], "rise_k": rise_k,
                         "heat_kw": heat, "temperature_error_k": error}
  return {"continuity_lpm": balance, "max_head_error_pa": mismatch, "pump_hydraulic_w": work,
          "dissipation_w": losses, "pump_flow_lpm": q, "pump_rise_pa": rise, "racks": temperatures}


def exercise(task):
  root = TASKS_DIR / task
  with TemporaryDirectory() as tmp:
    path = stage_local_workspace(root, Path(tmp))
    run_oracle_solver(root, path, Path(tmp) / "build-log")
    load_project_packages(path)
    from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
    design = json.loads((path / "src/derived-design.json").read_text())
    first = design["racks"][0]["id"]
    runs = {}
    for name in ("normal", "growth", "blocked", "missing", "shared", "restored"):
      data = deepcopy(design)
      segment = data["hydraulic_network"]["pipes"][2]
      require(segment["terminal_rack_id"] == first, "wrong first drop")
      if name == "growth":
        for rack in data["racks"]:
          rack["power_kw"] *= 1.2
      elif name == "blocked":
        segment["k_minor"] *= 4
      elif name == "missing":
        segment.pop("terminal_rack_id")
      elif name == "shared":
        for rack in data["racks"]:
          rack["hydraulic_pipe_id"] = "HALL-LOOP"
      result = compile_and_verify_derived_design(data, base_dir=path)
      expected = {"blocked": "fail", "missing": "indeterminate", "shared": "indeterminate"}.get(name, "pass")
      require(result["status"] == expected, (task, name, result["violations"][:1], result["unresolved"][:1]))
      state = {"input": canonical_digest(data), "status": expected, "violations": result["violations"],
               "unresolved": result["unresolved"]}
      if name in {"missing", "shared"}:
        ids = [first] if name == "missing" else [r["id"] for r in data["racks"]]
        reason = "missing-terminal-flow" if name == "missing" else "ambiguous-rack-flow"
        require({i["target"] for i in state["unresolved"] if i["reason"] == reason} == set(ids), name)
        require(all(result["domain_results"]["rack_supply"][rid]["delivered_lpm"] is None for rid in ids), name)
      else:
        state["reference"] = independent_checks(data, result)
      runs[name] = state
    require(runs["normal"] == runs["restored"], "restoration mismatch")
    blocked = runs["blocked"]
    require(any(v.get("reason") == "insufficient-rack-flow" and v["target"] == segment["id"]
                and v.get("rack_id") == first for v in blocked["violations"]), "missed starved rack")
    normal = runs["normal"]["reference"]["racks"]
    changed = blocked["reference"]["racks"]
    require(all((changed[k]["flow_lpm"] < r["flow_lpm"]) if k == first else (changed[k]["flow_lpm"] > r["flow_lpm"])
                for k, r in normal.items()), "redistribution")
    return {"task": task, "basis": "synthetic-sizing-v1", "design": design, "runs": runs,
            "sources": {p: file_digest(root / p) for p in ("solution/solve.sh", "environment/workspace/texsys.lock",
                        "environment/workspace/texsys.toml", "environment/workspace/specs/prd.json")}}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--task", choices=TASKS)
  parser.add_argument("--output", type=Path)
  args = parser.parse_args()
  if args.task:
    print(json.dumps(exercise(args.task), allow_nan=False))
    return 0
  if not args.output or args.output.exists():
    parser.error("a new --output path is required")
  try:
    cases = []
    for task in TASKS:
      run = subprocess.run([sys.executable, "-B", __file__, "--task", task], cwd=ROOT, text=True, timeout=180,
                           capture_output=True, check=False)
      require(run.returncode == 0, run.stderr[-1200:])
      cases.append(json.loads(run.stdout))
    report = {"status": "pass", "driver": file_digest(Path(__file__)), "engineering_release": False, "cases": cases}
  except (OSError, ValueError, subprocess.SubprocessError) as exc:
    report = {"status": "error", "reason": str(exc)}
  write_json(args.output, report)
  print(json.dumps({k: v for k, v in report.items() if k != "cases"}))
  return 0 if report["status"] == "pass" else 2


if __name__ == "__main__":
  raise SystemExit(main())
