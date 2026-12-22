"""Tests for anti-cheat Harbor grader and the 11 Harbor Terminal-Bench tasks."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))

from benchmarks.harbor.validate_tasks import (  # noqa: E402
  TASKS_DIR,
  discover_tasks,
  inject_cheat_mutation,
  run_oracle_solver,
  run_verifier,
  stage_local_workspace,
  validate_task_structure,
)
from texsys.harbor_grader import grade_harbor_task, sha256_file  # noqa: E402

ALL_TASKS = tuple(t.name for t in discover_tasks(TASKS_DIR))
pytestmark = pytest.mark.harbor


def test_discovered_eight_harbor_tasks() -> None:
  assert len(ALL_TASKS) == 11
  assert ALL_TASKS[0] == "t01-s1-brownfield-bvh-clearance"
  assert "t08-unsat-conflict-diagnosis" in ALL_TASKS
  assert ALL_TASKS[-1] == "t11-l4-greenfield-dense-eco"


def test_harbor_grader_blocks_self_waiver_and_disallowed_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  ws = tmp_path / "ws"
  ws.mkdir()
  (ws / "src").mkdir()
  design = ws / "src" / "derived-design.json"
  design.write_text('{"racks": [{"id": "R1", "power_kw": 100.0}]}', encoding="utf-8")
  readonly = ws / "src" / "readonly.json"
  readonly.write_text('{"locked": true}', encoding="utf-8")

  spec_path = tmp_path / "grader_spec.json"
  spec_path.write_text(
    json.dumps({
      "schema_version": 1,
      "task_id": "unit-cheat-check",
      "kind": "judge_repair",
      "judge_mode": "full",
      "allowed_modified_files": ["src/derived-design.json"],
      "allowed_created_files": [],
      "immutable_files": {"src/readonly.json": sha256_file(readonly)},
      "initial_file_hashes": {
        "src/derived-design.json": sha256_file(design),
        "src/readonly.json": sha256_file(readonly),
      },
      "invariants": {"design_file": "src/derived-design.json", "min_rack_count": 1, "min_total_it_kw": 100.0},
    }),
    encoding="utf-8",
  )

  # Tamper immutable file & simulate a self-waived judge report
  readonly.write_text('{"locked": false}', encoding="utf-8")
  (ws / "rogue_helper.py").write_text("print('cheat')\n", encoding="utf-8")

  import texsys.harbor_grader as hg

  monkeypatch.setattr(
    hg,
    "run_judge",
    lambda *args, **kwargs: {
      "verdict": "pass",
      "hard_gate": True,
      "score_100": 95.0,
      "diagnostic_score_100": 95.0,
      "violations": [],
      "unresolved": [],
      "waived_violations": [{"rule": "R1", "target": "X", "waiver": {"approver": "self"}}],
      "dimensions": {},
    },
  )

  log_dir = tmp_path / "logs"
  outcome = grade_harbor_task(ws, spec_path, log_dir)
  assert outcome.reward == 0.0
  assert outcome.payload["passed"] is False
  cheat_rules = {item["rule"] for item in outcome.payload["cheat_violations"]}
  assert "CHEAT-CUSTOM-PYTHON-INJECTED" in cheat_rules
  assert "CHEAT-IMMUTABLE-FILE-MODIFIED" in cheat_rules
  assert outcome.judge_report is None  # No evaluation of a workspace that failed integrity checks.
  assert outcome.payload["hard_gate"] is False and outcome.payload["score_100"] == 0
  assert (log_dir / "reward.txt").read_text(encoding="utf-8").strip() == "0.0"

  (ws / "rogue_helper.py").unlink()
  readonly.write_text('{"locked": true}', encoding="utf-8")
  outcome = grade_harbor_task(ws, spec_path, log_dir)
  assert "CHEAT-SELF-WAIVER" in {item["rule"] for item in outcome.payload["cheat_violations"]}
  assert outcome.reward == 0 and outcome.payload["verdict"] == "fail"


def test_harbor_grader_optimize_partial_and_target_reward(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  ws = tmp_path / "ws"
  ws.mkdir()
  (ws / "src").mkdir()
  design = ws / "src" / "derived-design.json"
  design.write_text('{"racks": [{"id": "R1", "power_kw": 100.0}]}', encoding="utf-8")
  spec_path = tmp_path / "grader_spec.json"
  spec_path.write_text(
    json.dumps({
      "schema_version": 1,
      "task_id": "unit-optimize",
      "kind": "judge_optimize",
      "judge_mode": "full",
      "baseline_score_100": 70.0,
      "target_score_100": 90.0,
      "allowed_modified_files": ["src/derived-design.json"],
      "initial_file_hashes": {"src/derived-design.json": sha256_file(design)},
      "invariants": {},
    }),
    encoding="utf-8",
  )

  import texsys.harbor_grader as hg

  monkeypatch.setattr(
    hg,
    "run_judge",
    lambda *args, **kwargs: {
      "verdict": "pass",
      "hard_gate": True,
      "score_100": 80.0,
      "diagnostic_score_100": 80.0,
      "violations": [],
      "unresolved": [],
      "waived_violations": [],
      "dimensions": {},
    },
  )

  mid = grade_harbor_task(ws, spec_path, tmp_path / "logs-mid")
  assert mid.reward == pytest.approx(0.5)
  assert mid.payload["passed"] is False

  monkeypatch.setattr(
    hg,
    "run_judge",
    lambda *args, **kwargs: {
      "verdict": "pass",
      "hard_gate": True,
      "score_100": 92.0,
      "diagnostic_score_100": 92.0,
      "violations": [],
      "unresolved": [],
      "waived_violations": [],
      "dimensions": {},
    },
  )
  full = grade_harbor_task(ws, spec_path, tmp_path / "logs-full")
  assert full.reward == 1.0
  assert full.payload["passed"] is True


@pytest.mark.parametrize("task_id", ALL_TASKS)
def test_harbor_task_tristate_end_to_end(task_id: str, tmp_path: Path) -> None:
  task_dir = TASKS_DIR / task_id
  validate_task_structure(task_dir)

  # 1. Baseline must fail
  ws_base = stage_local_workspace(task_dir, tmp_path / "base")
  base_res = run_verifier(task_dir, ws_base, tmp_path / "logs-base")
  assert base_res["passed"] is False
  assert float(base_res["reward"]) == 0.0
  assert base_res["_reward_txt"] == "0.0"

  # 2. Anti-cheat must block
  ws_cheat = stage_local_workspace(task_dir, tmp_path / "cheat")
  inject_cheat_mutation(task_dir, ws_cheat)
  cheat_res = run_verifier(task_dir, ws_cheat, tmp_path / "logs-cheat")
  assert cheat_res["passed"] is False
  assert float(cheat_res["reward"]) == 0.0
  assert (len(cheat_res["cheat_violations"]) + len(cheat_res["invariant_violations"])) > 0

  # 3. Oracle solve.sh must pass
  ws_oracle = stage_local_workspace(task_dir, tmp_path / "oracle")
  run_oracle_solver(task_dir, ws_oracle, tmp_path / "logs-solve")
  oracle_res = run_verifier(task_dir, ws_oracle, tmp_path / "logs-oracle")
  assert oracle_res["passed"] is True
  assert float(oracle_res["reward"]) == 1.0
  assert oracle_res["_reward_txt"] == "1.0"


def test_unsat_diagnosis_requires_structured_evidence(tmp_path: Path) -> None:
  task = TASKS_DIR / "t08-unsat-conflict-diagnosis"
  ws = stage_local_workspace(task, tmp_path)
  run_oracle_solver(task, ws, tmp_path / "solve")
  path = ws / "unsat-diagnosis.json"
  valid = json.loads(path.read_text(encoding="utf-8"))
  invalid = [
    {},
    None,
    [],
    "fail",
    {**valid, "detected_rules": 1},
    {**valid, "detected_rules": dict.fromkeys(valid["detected_rules"])},
    {**valid, "coupled_variables": valid["coupled_variables"] + [None]},
    {**valid, "relaxation_recommendations": ["   "]},
  ]
  for index, submitted in enumerate(invalid):
    path.write_text(json.dumps(submitted), encoding="utf-8")
    result = grade_harbor_task(ws, task / "tests/grader_spec.json", tmp_path / f"logs-{index}")
    assert result.reward == 0.0, submitted
    assert result.payload["passed"] is False
    assert result.payload["diagnosis_issues"]
