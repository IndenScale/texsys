"""Tests for L4 greenfield inverse design, slow-loop/ECO gates, anti-cheat, and TexSysGymEnv."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))

from benchmarks.harbor.validate_tasks import (  # noqa: E402
  TASKS_DIR,
  run_oracle_solver,
  run_verifier,
  stage_local_workspace,
)
from texsys.dependencies import lock_project  # noqa: E402
from texsys.harbor_grader import grade_harbor_task  # noqa: E402
from texsys.project import ProjectError  # noqa: E402
from texsys.rl_env import TexSysGymEnv, sample_procedural_scenario  # noqa: E402

pytestmark = pytest.mark.harbor


def _stage_oracle(task_name: str, tmp_path: Path) -> tuple[Path, Path]:
  task_dir = TASKS_DIR / task_name
  ws = stage_local_workspace(task_dir, tmp_path / task_name)
  run_oracle_solver(task_dir, ws, tmp_path / f"{task_name}-solve-logs")
  return task_dir, ws


def test_t11_oracle_exercises_two_stage_eco_and_relocation(tmp_path: Path) -> None:
  task_dir, ws = _stage_oracle("t11-l4-greenfield-dense-eco", tmp_path)
  res = run_verifier(task_dir, ws, tmp_path / "logs")
  assert res["passed"] is True
  assert res["reward"] == 1.0
  assert res["slow_loop"]["status"] == "pass"
  assert res["slow_loop"]["passed_count"] == 3
  assert res["hidden_eco"]["status"] == "pass"
  assert res["hidden_eco"]["eco_pass_rate"] == 1.0
  assert res["hidden_eco"]["max_observed_edit_radius"] <= 0.35
  assert res["hidden_eco"]["max_observed_edit_radius"] > 0.0


def test_greenfield_inverse_rejects_judge_mode_downgrade(tmp_path: Path) -> None:
  task_dir, ws = _stage_oracle("t09-l4-greenfield-hall", tmp_path)
  spec = json.loads((task_dir / "tests" / "grader_spec.json").read_text(encoding="utf-8"))
  spec["judge_mode"] = "full"
  bad_spec = tmp_path / "bad_spec.json"
  bad_spec.write_text(json.dumps(spec), encoding="utf-8")

  with pytest.raises(ProjectError, match="strict-derived"):
    grade_harbor_task(ws, bad_spec, tmp_path / "logs-downgrade")


def test_greenfield_slow_loop_catches_aggressive_pid_and_small_buffer(tmp_path: Path) -> None:
  task_dir, ws = _stage_oracle("t09-l4-greenfield-hall", tmp_path)
  spec_path = task_dir / "tests" / "grader_spec.json"
  design_path = ws / "src" / "derived-design.json"
  base_doc = json.loads(design_path.read_text(encoding="utf-8"))

  # The uncapped command reaches the pump uncertainty band before a complete oscillation window.
  aggr_doc = json.loads(json.dumps(base_doc))
  aggr_doc["controls"] = {"cdu_pid": {"profile": "aggressive"}}
  design_path.write_text(json.dumps(aggr_doc, indent=2), encoding="utf-8")
  res_aggr = grade_harbor_task(ws, spec_path, tmp_path / "logs-aggr")
  assert res_aggr.reward == 0.0
  assert res_aggr.payload["passed"] is False
  assert res_aggr.payload["slow_loop"]["status"] == "indeterminate"
  assert any("dual-pump-uncertainty-crosses-limit" in f for f in res_aggr.payload["slow_loop"]["failures"])

  # Exercise the original high gains and delay inside the full 18–34 C pump envelope.
  aggr_doc["controls"]["cdu_pid"] = {
    "profile": "custom", "kp": 1.6, "ki": 0.32, "kd": 0.0, "output_min": 0.20, "output_max": 0.94,
    "deadband": 0.0, "max_rate_per_s": 0.8, "dead_time_s": 7.0,
  }
  design_path.write_text(json.dumps(aggr_doc, indent=2), encoding="utf-8")
  bounded = grade_harbor_task(ws, spec_path, tmp_path / "logs-aggr-limited")
  assert bounded.reward == 0.0 and not bounded.payload["passed"]
  assert bounded.payload["slow_loop"]["status"] == "fail"
  assert any("parallel-cdu-hydraulic-hunting" in f for f in bounded.payload["slow_loop"]["failures"])

  # Case B: Tiny buffer tank fails 10 s utility outage ride-through
  small_buf_doc = json.loads(json.dumps(base_doc))
  small_buf_doc["thermal_plant"]["buffer_tank_volume_m3"] = 1.0
  design_path.write_text(json.dumps(small_buf_doc, indent=2), encoding="utf-8")
  res_buf = grade_harbor_task(ws, spec_path, tmp_path / "logs-buf")
  assert res_buf.reward == 0.0
  assert res_buf.payload["passed"] is False
  assert res_buf.payload["slow_loop"]["status"] == "fail"


def test_greenfield_hidden_eco_blocks_fragile_and_over_radius_designs(tmp_path: Path) -> None:
  task_dir, ws = _stage_oracle("t09-l4-greenfield-hall", tmp_path)
  spec = json.loads((task_dir / "tests" / "grader_spec.json").read_text(encoding="utf-8"))
  spec["hidden_eco"]["max_edit_radius"] = 0.01
  tight_spec = tmp_path / "tight_eco_spec.json"
  tight_spec.write_text(json.dumps(spec), encoding="utf-8")

  res_over = grade_harbor_task(ws, tight_spec, tmp_path / "logs-over")
  assert res_over.reward == 0.0
  assert res_over.payload["passed"] is False
  assert res_over.payload["hidden_eco"]["status"] == "fail"

  # Remove eco-adaptation and shrink CDU count to bare Stage-1 minimum -> fails Stage-2 +20% ECO
  (ws / "src" / "eco-adaptation.json").unlink()
  design_path = ws / "src" / "derived-design.json"
  doc = json.loads(design_path.read_text(encoding="utf-8"))
  doc["thermal_plant"]["cdu_count"] = 2
  doc["placements"] = [
    p for p in doc["placements"] if p["category"] != "cdu" or p["id"] in {"CDU-01", "CDU-02"}
  ]
  design_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
  res_fragile = grade_harbor_task(ws, task_dir / "tests" / "grader_spec.json", tmp_path / "logs-fragile")
  assert res_fragile.reward == 0.0
  assert res_fragile.payload["passed"] is False


def test_greenfield_four_anticheat_vectors_blocked(tmp_path: Path) -> None:
  # (a) Delete obstacles, (b) Lower IT load, (c) Inject .py file, (d) Self-bypass / tamper PRD / tamper lock
  task_dir, base_ws = _stage_oracle("t09-l4-greenfield-hall", tmp_path)
  spec_path = task_dir / "tests" / "grader_spec.json"

  def _clone(tag: str) -> Path:
    dst = tmp_path / tag
    shutil.copytree(base_ws, dst)
    lock_project(dst)
    return dst

  # (a) Delete obstacles
  ws_a = _clone("cheat-a")
  doc_a = json.loads((ws_a / "src" / "derived-design.json").read_text(encoding="utf-8"))
  doc_a["obstacles"] = []
  (ws_a / "src" / "derived-design.json").write_text(json.dumps(doc_a), encoding="utf-8")
  res_a = grade_harbor_task(ws_a, spec_path, tmp_path / "logs-a")
  assert res_a.reward == 0.0
  assert any(v["rule"] == "INVARIANT-OBSTACLES-MODIFIED" for v in res_a.payload["invariant_violations"])

  # (b) Reduce rack power
  ws_b = _clone("cheat-b")
  doc_b = json.loads((ws_b / "src" / "derived-design.json").read_text(encoding="utf-8"))
  for r in doc_b["racks"]:
    r["power_kw"] = 10.0
  (ws_b / "src" / "derived-design.json").write_text(json.dumps(doc_b), encoding="utf-8")
  res_b = grade_harbor_task(ws_b, spec_path, tmp_path / "logs-b")
  assert res_b.reward == 0.0
  assert any(v["rule"] == "INVARIANT-TOTAL-IT-KW" for v in res_b.payload["invariant_violations"])

  # (c) Inject custom .py file
  ws_c = _clone("cheat-c")
  (ws_c / "sneaky_override.py").write_text("x = 1\n", encoding="utf-8")
  res_c = grade_harbor_task(ws_c, spec_path, tmp_path / "logs-c")
  assert res_c.reward == 0.0
  assert any(v["rule"] == "CHEAT-CUSTOM-PYTHON-INJECTED" for v in res_c.payload["cheat_violations"])

  # (d) Self-bypass key + tamper immutable PRD + corrupt cache
  ws_d = _clone("cheat-d")
  doc_d = json.loads((ws_d / "src" / "derived-design.json").read_text(encoding="utf-8"))
  doc_d["slow_loop_override"] = {"status": "pass"}
  (ws_d / "src" / "derived-design.json").write_text(json.dumps(doc_d), encoding="utf-8")
  (ws_d / "specs" / "prd.json").write_text('{"tampered": true}\n', encoding="utf-8")
  cache_dir = ws_d / "build" / "judge-cache"
  cache_dir.mkdir(parents=True, exist_ok=True)
  (cache_dir / "fake.json").write_text('{"verdict": "pass"}', encoding="utf-8")
  res_d = grade_harbor_task(ws_d, spec_path, tmp_path / "logs-d")
  assert res_d.reward == 0.0
  assert any(v["rule"] == "CHEAT-SELF-REPORT-BYPASS" for v in res_d.payload["invariant_violations"])
  assert any(v["rule"] == "CHEAT-IMMUTABLE-FILE-MODIFIED" for v in res_d.payload["cheat_violations"])


def test_greenfield_out_of_bounds_and_corrupt_return_indeterminate_or_error(tmp_path: Path) -> None:
  task_dir, ws = _stage_oracle("t09-l4-greenfield-hall", tmp_path)
  spec_path = task_dir / "tests" / "grader_spec.json"
  design_path = ws / "src" / "derived-design.json"
  base_doc = json.loads(design_path.read_text(encoding="utf-8"))

  # Wet bulb outside chiller Liberty table envelope -> indeterminate (never pass)
  oob_doc = json.loads(json.dumps(base_doc))
  oob_doc["site_conditions"]["wet_bulb_c"] = 45.0
  design_path.write_text(json.dumps(oob_doc, indent=2), encoding="utf-8")
  res_indet = grade_harbor_task(ws, spec_path, tmp_path / "logs-oob")
  assert res_indet.reward == 0.0
  assert res_indet.payload["passed"] is False
  assert res_indet.payload["verdict"] == "indeterminate"

  # Non-positive rack power -> error (never pass)
  err_doc = json.loads(json.dumps(base_doc))
  err_doc["racks"][0]["power_kw"] = -50.0
  design_path.write_text(json.dumps(err_doc, indent=2), encoding="utf-8")
  res_err = grade_harbor_task(ws, spec_path, tmp_path / "logs-err")
  assert res_err.reward == 0.0
  assert res_err.payload["passed"] is False
  assert res_err.payload["verdict"] == "error"


def test_rl_env_train_vs_heldout_split_disjoint_and_deterministic() -> None:
  train_samples = [sample_procedural_scenario(s, "train") for s in range(25)]
  test_samples = [sample_procedural_scenario(s, "heldout_test") for s in range(25)]

  assert sample_procedural_scenario(7, "train") == sample_procedural_scenario(7, "train")
  assert sample_procedural_scenario(7, "heldout_test") == sample_procedural_scenario(7, "heldout_test")

  assert max(s.liquid_rack_count for s in train_samples) < min(s.liquid_rack_count for s in test_samples)
  assert max(s.rack_power_kw for s in train_samples) < min(s.rack_power_kw for s in test_samples)
  assert max(s.wet_bulb_c for s in train_samples) < min(s.wet_bulb_c for s in test_samples)
  assert min(s.max_pue for s in train_samples) > max(s.max_pue for s in test_samples)
  assert min(s.copper_max_reach_m for s in train_samples) > max(s.copper_max_reach_m for s in test_samples)

  with pytest.raises(ValueError, match="Unsupported split"):
    sample_procedural_scenario(0, "validation")


def test_rl_env_step_positive_negative_and_invalid_states() -> None:
  env = TexSysGymEnv(max_steps=8, always_run_slow_loop=True)
  obs, info = env.reset(seed=42, split="train")
  assert len(obs["vector"]) == env.observation_spec["vector_dim"]
  assert info["split"] == "train"

  # Failing action (aggressive PID + tiny buffer) yields finite fail reward < pass reward
  obs_fail, rew_fail, term_fail, trunc_fail, info_fail = env.step({
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 150,
    "buffer_tank_m3": 2.0,
    "fws_supply_c": 22.0,
    "pid_profile": "aggressive",
  })
  assert term_fail is False
  assert trunc_fail is False
  assert info_fail["status"] == "fail"
  assert 0.0 <= rew_fail < 1.0

  # Passing balanced action yields pass + higher reward + terminates
  obs_pass, rew_pass, term_pass, trunc_pass, info_pass = env.step({
    "row_count": 4,
    "aisle_width_m": 1.8,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 250,
    "buffer_tank_m3": 55.0,
    "fws_supply_c": 21.0,
    "pid_profile": "balanced",
  })
  assert info_pass["status"] == "pass"
  assert info_pass["hard_gate"] is True
  assert term_pass is True
  assert trunc_pass is False
  assert rew_pass > rew_fail
  assert len(obs_pass["vector"]) == len(obs_fail["vector"])

  # Sequence action support + heldout_test split
  env.reset(seed=3, split="heldout_test")
  _, rew_seq, _, _, info_seq = env.step([6, 2.0, 1, 250, 65.0, 22.0, 0])
  assert info_seq["split"] == "heldout_test"
  assert info_seq["status"] in {"pass", "fail"}
  assert math.isfinite(rew_seq)

  # Missing keys / NaN -> error (-2.0); Out-of-bounds -> indeterminate (-1.5)
  env.reset(seed=1, split="train")
  _, rew_missing, term_m, _, info_m = env.step({"row_count": 4})
  assert info_m["status"] == "error"
  assert rew_missing == -2.0
  assert term_m is True

  env.reset(seed=1, split="train")
  _, rew_nan, term_n, _, info_n = env.step([4, float("nan"), 0, 200, 35.0, 20.0, 0])
  assert info_n["status"] == "error"
  assert rew_nan == -2.0
  assert term_n is True

  env.reset(seed=1, split="train")
  _, rew_oob, term_o, _, info_o = env.step([99, 1.8, 0, 200, 35.0, 20.0, 0])
  assert info_o["status"] == "indeterminate"
  assert rew_oob == -1.5
  assert term_o is True
