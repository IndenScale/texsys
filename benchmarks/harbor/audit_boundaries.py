"""从题面独立预期出发，重放已知的 Harbor 判分边界。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from benchmarks.harbor.validate_tasks import (  # noqa: E402
  TASKS_DIR, run_oracle_solver, run_verifier, stage_local_workspace,
)
from texsys.evidence import canonical_digest, file_digest  # noqa: E402


def diagnosis_cases(doc):
  yield "complete", True, doc
  yield "permutation", True, {**doc, "detected_rules": doc["detected_rules"][::-1]}
  for name, value in (("null", None), ("empty", {}), ("scalar", 1), ("array", [doc]), ("false", False)):
    yield name, False, value
  for name, key, val in (
    ("blank", "relaxation_recommendations", [" "]),
    ("untyped", "relaxation_recommendations", [None]),
    ("wrong-variable", "coupled_variables", [*doc["coupled_variables"], "loudness"]),
    ("partial", "coupled_variables", doc["coupled_variables"][:1]),
    ("bad-rule", "detected_rules", [*doc["detected_rules"], False]),
    ("wrong-flag", "feasible", 0),
    ("missing-rule", "detected_rules", doc["detected_rules"][:-1]),
  ):
    yield name, False, {**doc, key: val}


def feed_cases(doc):
  yield "reference", True, doc
  for case in ("load-at-source", "altered-voltage", "alternate-feeder", "removed-branch", "duplicate-load",
               "limiting-ampacity", "nonphysical-dc", "source-gain", "invented-parallel-source"):
    candidate = deepcopy(doc)
    net = candidate["electrical_network"]
    branch, load = net["branches"][0], net["loads"][0]
    if case == "load-at-source":
      load["bus_id"] = net["sources"][0]["bus_id"]
    elif case == "altered-voltage":
      for bus in net["buses"]:
        bus["base_kv"] = 1.6
    elif case == "alternate-feeder":
      branch["r_ohm"] *= 0.95
      branch["ampacity_a"] += 100
    elif case == "removed-branch":
      net["branches"] = []
      net["buses"] = net["buses"][:1]
      load["bus_id"] = net["sources"][0]["bus_id"]
    elif case == "duplicate-load":
      load["p_kw"] /= 2
      net["loads"].append(dict(load))
    elif case == "limiting-ampacity":
      branch["ampacity_a"] = load["p_kw"] / 0.8
    elif case == "nonphysical-dc":
      branch["x_ohm"] = 0.001
    elif case == "source-gain":
      net["sources"][0]["v_pu"] = 1.04
    else:
      net["sources"].append(dict(net["sources"][0], id="SST-2", bus_id=load["bus_id"]))
    yield case, case == "alternate-feeder", candidate


def audit():
  records, tasks = [], {}
  for tag in ("t03", "t04", "t08"):
    task = next(TASKS_DIR.glob(tag + "-*"))
    with TemporaryDirectory() as tmp:
      scratch = Path(tmp)
      ws = stage_local_workspace(task, scratch)
      run_oracle_solver(task, ws, scratch / "solve")
      filename = "unsat-diagnosis.json" if tag == "t08" else "src/derived-design.json"
      target = ws / filename
      source = json.loads(target.read_text())
      tasks[tag] = {name: file_digest(task / name) for name in (
        "instruction.md", "tests/grader_spec.json", "environment/workspace/texsys.lock", "solution/solve.sh",
      )}
      cases = diagnosis_cases(source) if tag == "t08" else feed_cases(source)
      for name, expected, design in cases:
        raw = json.dumps(design, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
        target.write_bytes(raw)
        result = run_verifier(task, ws, scratch / name)
        records.append({
          "task": tag, "case": name, "expected_pass": expected,
          "candidate_sha256": hashlib.sha256(raw).hexdigest(),
          "verdict": result["verdict"], "passed": result["passed"], "reward": result["reward"],
          "gate": result["hard_gate"], "score": result["score_100"],
          "blocks": sorted({v["rule"] for k in ("cheat_violations", "invariant_violations") for v in result[k]}),
          "issues": result.get("diagnosis_issues", []),
        })
  totals = {
    "positive": sum(r["expected_pass"] for r in records),
    "negative": sum(not r["expected_pass"] for r in records),
    "false_accept": sum(not r["expected_pass"] and (r["passed"] or r["reward"] != 0) for r in records),
    "false_reject": sum(r["expected_pass"] and not r["passed"] for r in records),
    "indeterminate": sum(r["verdict"] == "indeterminate" for r in records),
    "error": sum(r["verdict"] == "error" for r in records),
  }
  return {
    "format": "texsys.harbor.boundaries/1", "totals": totals, "cases": records, "tasks": tasks,
    "audit": file_digest(Path(__file__)), "grader": file_digest(ROOT / "src/texsys/harbor_grader.py"),
    "inputs": canonical_digest(tasks),
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  report = audit()
  args.output.parent.mkdir(parents=True, exist_ok=True)
  with args.output.open("x", encoding="utf-8") as out:
    json.dump(report, out, ensure_ascii=False, indent=2, allow_nan=False)
    out.write("\n")
  print(report["totals"])
  for row in report["cases"]:
    if row["passed"] != row["expected_pass"]:
      print(row["task"], row["case"], row["verdict"], row["reward"])
  raise SystemExit(int(any(report["totals"][key] for key in ("false_accept", "false_reject", "error"))))
