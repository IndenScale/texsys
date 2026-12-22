"""对 T04 原生候选逐项核对判定、规则、对象、原因和计分。外部裁判独立运行。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.judge_engine import run_judge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_native_eco import DESIGN, TASK, _by_id, _read, _stage, designs  # noqa: E402

EXPECT = {
  "reference": ("pass", None, [], None),
  "lower_ampacity": ("fail", "EEO-BRANCH-AMPACITY-001", ["DC-BUS-1"], "branch-overload"),
  "no_ampacity": ("indeterminate", "EEO-BRANCH-AMPACITY-001", ["DC-BUS-1"], "missing-or-invalid-ampacity"),
  "no_network": ("indeterminate", "FRC-NETWORK-001", ["hydraulic_network"], "missing-hydraulic-network"),
  "no_pipe_id": ("indeterminate", "FRC-RACK-PIPE-001", ["SU1-RK01"], "missing-hydraulic-pipe-id"),
  "unknown_pipe_id": ("indeterminate", "FRC-RACK-PIPE-001", ["SU1-RK01"], "unknown-hydraulic-pipe"),
  "no_rack_placements": (
    "indeterminate", "GRC-RACK-PLACEMENT-001", ["SU1-RK01", "SU1-RK02"], "missing-rack-placement",
  ),
  "blank_coupler": ("indeterminate", "FRC-COUPLER-BRANCH-001", ["SU1-RK01-MANIFOLD"], "unknown-coupler-family"),
  "small_bore": ("fail", "FRC-RACK-SUPPLY-001", ["BR-POD1"], "insufficient-rack-flow"),
}


def _mutate(name, doc):
  rack = _by_id(doc["racks"], "SU1-RK01")
  branch, = doc["electrical_network"]["branches"]
  if name == "lower_ampacity":
    branch["ampacity_a"] = 4500.0
  elif name == "no_ampacity":
    del branch["ampacity_a"]
  elif name == "no_network":
    del doc["hydraulic_network"]
  elif name == "no_pipe_id":
    del rack["hydraulic_pipe_id"]
  elif name == "unknown_pipe_id":
    rack["hydraulic_pipe_id"] = "NOT-IN-MODEL"
  elif name == "no_rack_placements":
    doc["placements"] = [p for p in doc["placements"] if p["category"] != "rack"]
  elif name == "blank_coupler":
    rack["coupler_family"] = ""
  elif name == "small_bore":
    _by_id(doc["hydraulic_network"]["pipes"], rack["hydraulic_pipe_id"])["diameter_mm"] = 5.0
  elif name != "reference":
    raise ValueError(name)


def audit() -> dict:
  reference = designs()["repaired"]
  rows = []
  with TemporaryDirectory() as tmp:
    root = Path(tmp) / "workspace"
    inputs = _stage(root, _read(TASK / "tests/grader_spec.json"))
    for name, (expected, rule, targets, reason) in EXPECT.items():
      doc = deepcopy(reference)
      _mutate(name, doc)
      write_json(root / DESIGN, doc)
      result = run_judge(root, mode="full", write_outputs=False)
      issues = result["violations"] + result["unresolved"]
      matched = sorted(i["target"] for i in issues if i.get("rule") == rule and i.get("reason") == reason)
      passed = expected == "pass"
      valid = (
        result["verdict"] == expected and matched == targets and result["hard_gate"] is passed
        and not result["waived_violations"] and not result["incremental_cache_hits"]
        and ((not issues and result["score_100"] > 0) if passed else result["score_100"] == 0)
        and (not result["unresolved"] or result["diagnostic_score_100"] == 0)
      )
      rows.append({"case": name, "ok": valid, "expected": expected, "rule": rule, "targets": targets, "reason": reason,
                   "input_digest": canonical_digest(doc), **{k: result[k] for k in (
                     "verdict", "hard_gate", "score_100", "diagnostic_score_100", "violations", "unresolved",
                     "derivation_digest")}})
  ok = all(r["ok"] for r in rows) and len({row["input_digest"] for row in rows}) == 9
  return {"status": "pass" if ok else "fail", "inputs": inputs, "audit_digest": file_digest(Path(__file__)),
          "false_passes": sum(r["hard_gate"] for r in rows[1:]), "cases": rows}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  out = parser.parse_args().output
  out.parent.mkdir(parents=True, exist_ok=True)
  report = audit()
  with out.open("x", encoding="utf-8") as stream:
    json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    stream.write("\n")
  print(json.dumps({"status": report["status"], "false_passes": report["false_passes"],
                    "mismatch": [r["case"] for r in report["cases"] if not r["ok"]]}))
  raise SystemExit(int(report["status"] != "pass"))
