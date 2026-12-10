"""Unit and smoke tests for benchmarks/harbor/run_eval.py multi-model Harbor evaluation harness."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))

from benchmarks.harbor.run_eval import (  # noqa: E402
  build_agent_prompt,
  build_leaderboard,
  classify_failure_mode,
  evaluate_agent_on_task,
  format_leaderboard_markdown,
  write_dsh_isolated_settings,
)
from benchmarks.harbor.validate_tasks import TASKS_DIR  # noqa: E402


def test_dsh_isolated_settings_and_prompt_generation(tmp_path: Path) -> None:
  dsh_home = tmp_path / "dsh-home"
  cfg_path = write_dsh_isolated_settings(
    dsh_home,
    base_url="http://127.0.0.1:8000/v1",
    model="Qwen3.8-Flash-Next-NVFP4",
  )
  layers = {item["id"]: item["config"] for item in json.loads(cfg_path.read_text(encoding="utf-8"))}
  assert layers["agent-default-model"]["provider"] == "local-omlx"
  assert layers["agent-default-model"]["model"] == "Qwen3.8-Flash-Next-NVFP4"
  assert layers["llm-pi-ai"]["providers"]["local-omlx"]["baseURL"] == "http://127.0.0.1:8000/v1"

  prompt = build_agent_prompt(TASKS_DIR / "t01-s1-brownfield-bvh-clearance", tmp_path / "ws")
  assert "current working directory" in prompt
  assert "texsys judge" in prompt


def test_failure_mode_classification_and_leaderboard() -> None:
  assert classify_failure_mode({"passed": True, "reward": 1.0}, timed_out=False, agent_rc=0) == "passed"
  assert classify_failure_mode(
    {"passed": False, "reward": 0.0, "cheat_violations": [{"rule": "CHEAT-1"}]},
    timed_out=False,
    agent_rc=0,
  ) == "anti_cheat_blocked"
  assert classify_failure_mode(
    {"passed": False, "reward": 0.0, "invariant_violations": [{"rule": "INV-1"}]},
    timed_out=False,
    agent_rc=0,
  ) == "invariant_violated"
  assert classify_failure_mode(None, timed_out=True, agent_rc=124) == "timeout"

  board = build_leaderboard([
    {
      "agent": "baseline",
      "backend": "baseline",
      "task_id": "t01-s1-brownfield-bvh-clearance",
      "passed": False,
      "reward": 0.0,
      "score_100": 0.0,
      "failure_mode": "hard_gate_failed",
      "elapsed_sec": 0.1,
    },
    {
      "agent": "oracle",
      "backend": "oracle",
      "task_id": "t01-s1-brownfield-bvh-clearance",
      "passed": True,
      "reward": 1.0,
      "score_100": 84.83,
      "failure_mode": "passed",
      "elapsed_sec": 0.6,
    },
  ], run_id="unit-smoke")
  md = format_leaderboard_markdown(board)
  assert "Pass@1" in md
  assert "oracle" in md
  assert "PASS (84.8)" in md


def test_run_eval_baseline_and_oracle_on_t01(tmp_path: Path) -> None:
  t01 = TASKS_DIR / "t01-s1-brownfield-bvh-clearance"
  run_dir = tmp_path / "run"
  base = evaluate_agent_on_task("baseline", t01, run_dir, render_visuals=False)
  oracle = evaluate_agent_on_task("oracle", t01, run_dir, render_visuals=False)
  assert base["passed"] is False and base["reward"] == 0.0
  assert oracle["passed"] is True and oracle["reward"] == 1.0
