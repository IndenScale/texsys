"""核对交付位置、验收依据、判分证据与异常输入。"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.harbor.audit_boundaries import diagnosis_cases, feed_cases  # noqa: E402
from benchmarks.harbor.validate_tasks import TASKS_DIR, run_oracle_solver, stage_local_workspace  # noqa: E402
from texsys.harbor_grader import _check_design_invariants, grade_harbor_task  # noqa: E402
from texsys.strict_json import loads  # noqa: E402

pytestmark = pytest.mark.harbor


def _case(tmp_path, tag):
  task = next(TASKS_DIR.glob(tag + "-*"))
  ws = stage_local_workspace(task, tmp_path)
  run_oracle_solver(task, ws, tmp_path / "solve")
  spec = task / "tests/grader_spec.json"
  return ws, spec


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"x":{"a":1,"a":2}}', 'NaN', '1e9999', '-Infinity', '"\\ud800"'])
def test_strict_json(raw):
  with pytest.raises(ValueError):
    loads(raw)


@pytest.mark.parametrize("tag", ["t03", "t04"])
def test_feeder_must_serve_real_demand_at_design_voltage(tmp_path, tag):
  ws, path = _case(tmp_path, tag)
  spec = loads(path.read_text())
  design_file = ws / "src/derived-design.json"
  doc = loads(design_file.read_text())
  for name, expected, case in feed_cases(doc):
    design_file.write_text(json.dumps(case))
    blocked = _check_design_invariants(ws, spec)
    assert (not blocked) == (expected or name == "limiting-ampacity"), name
  # A split supply across two parallel conductors preserves the interface and the equivalent resistance.
  net = doc["electrical_network"]
  net["branches"][0]["r_ohm"] *= 2
  net["branches"][0]["ampacity_a"] /= 2
  net["branches"].append(dict(net["branches"][0], id="parallel"))
  net["buses"].reverse()
  design_file.write_text(json.dumps(doc))
  result = grade_harbor_task(ws, path, tmp_path / "logs")
  assert result.reward == 1.0, result.payload


def test_diagnosis_contract_matches_all_observations(tmp_path, monkeypatch):
  ws, spec = _case(tmp_path, "t08")
  path, logs = ws / "unsat-diagnosis.json", tmp_path / "logs"
  oracle = loads(path.read_text())
  actual = grade_harbor_task(ws, spec, logs)
  assert actual.reward == 1
  import texsys.harbor_grader as grader

  monkeypatch.setattr(grader, "run_judge", lambda *a, **kw: actual.judge_report)
  for name, expected, case in diagnosis_cases(oracle):
    path.write_text(json.dumps(case))
    result = grade_harbor_task(ws, spec, logs)
    assert result.reward == int(expected), name
    assert result.payload["hard_gate"] is expected
    assert bool(result.payload["diagnosis_issues"]) != expected
  path.write_text(json.dumps({**oracle, "relaxation_recommendations": ["nothing"]}))
  assert grade_harbor_task(ws, spec, logs).reward == 0
  path.write_text(json.dumps(oracle))
  for status in ("error", "indeterminate", "pass"):
    report = {**actual.judge_report, "verdict": status}
    monkeypatch.setattr(grader, "run_judge", lambda *a, **kw: report)
    result = grade_harbor_task(ws, spec, logs)
    assert result.reward == 0 and result.payload["verdict"] in {"indeterminate", "error"}


@pytest.mark.parametrize("change", ["lock", "manifest", "link", "invariant", "invalid-json", "invalid-type"])
def test_rejection_precedes_evaluation_and_drops_stale_report(tmp_path, monkeypatch, change):
  ws, spec = _case(tmp_path, "t04")
  logs = tmp_path / "logs"
  logs.mkdir()
  report = logs / "judge-report.json"
  report.write_text('{"verdict":"pass"}')
  design = ws / "src/derived-design.json"
  if change == "lock":
    with (ws / "texsys.lock").open("a") as stream:
      stream.write("# changed\n")
  elif change == "manifest":
    with (ws / "texsys.toml").open("a") as stream:
      stream.write("\n[unreviewed]\nnew_field = true\n")
  elif change == "link":
    (ws / "build").mkdir(exist_ok=True)
    (ws / "build/stale").symlink_to(tmp_path / "logs")
  elif change == "invalid-json":
    design.write_text('{"racks":[],"racks":[]}')
  else:
    doc = loads(design.read_text())
    if change == "invariant":
      doc["electrical_network"]["loads"][0]["bus_id"] = "HVDC-SRC"
    else:
      doc["electrical_network"] = ["unexpected"]
    design.write_text(json.dumps(doc))
  monkeypatch.setattr("texsys.harbor_grader.run_judge", lambda *a, **k: pytest.fail("untrusted project executed"))
  outcome = grade_harbor_task(ws, spec, logs)
  assert outcome.reward == 0 and not outcome.payload["hard_gate"]
  assert outcome.payload["verdict"] == ("error" if change.startswith("invalid") else "fail")
  assert not report.exists() and outcome.judge_report is None
