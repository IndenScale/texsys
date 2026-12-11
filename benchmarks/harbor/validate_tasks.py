"""Tri-state validation harness for Harbor Terminal-Bench tasks (Baseline Fail, Cheat Block, Oracle Pass)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from typing import Any

from texsys.dependencies import lock_project

REPO_ROOT = Path(__file__).resolve().parents[2]
TASKS_DIR = REPO_ROOT / "benchmarks" / "harbor" / "tasks"
REQUIRED_FILES = (
  "task.toml",
  "instruction.md",
  "environment/Dockerfile",
  "solution/solve.sh",
  "tests/grader_spec.json",
  "tests/test.sh",
)


def _subprocess_env(workspace: Path, log_dir: Path) -> dict[str, str]:
  env = os.environ.copy()
  venv_bin = str(Path(sys.executable).parent)
  env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
  env["HARBOR_WORKSPACE_DIR"] = str(workspace)
  env["HARBOR_VERIFIER_LOG_DIR"] = str(log_dir)
  env["HARBOR_PYTHON_BIN"] = sys.executable
  return env


def stage_local_workspace(task_dir: Path, destination: Path) -> Path:
  """Copy task workspace and map /opt/texsys/packages/ to local repo packages/."""
  ws_src = task_dir / "environment" / "workspace"
  ws_dst = destination / "workspace"
  shutil.copytree(ws_src, ws_dst, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
  local_pkgs = (REPO_ROOT / "packages").resolve().as_posix() + "/"
  for filename in ("texsys.toml", "texsys.lock"):
    target = ws_dst / filename
    if target.is_file():
      target.write_text(
        target.read_text(encoding="utf-8").replace("/opt/texsys/packages/", local_pkgs),
        encoding="utf-8",
      )
  lock_project(ws_dst)
  return ws_dst


def run_verifier(task_dir: Path, workspace: Path, log_dir: Path) -> dict[str, Any]:
  """Execute tests/test.sh in an isolated subprocess and return parsed reward.json."""
  proc = subprocess.run(
    ["bash", str(task_dir / "tests" / "test.sh")],
    cwd=workspace,
    env=_subprocess_env(workspace, log_dir),
    capture_output=True,
    text=True,
    check=False,
  )
  reward_txt = log_dir / "reward.txt"
  reward_json = log_dir / "reward.json"
  if proc.returncode != 0 or not reward_txt.is_file() or not reward_json.is_file():
    raise RuntimeError(
      f"Verifier failed for {task_dir.name} (rc={proc.returncode}):\n"
      f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
  payload = json.loads(reward_json.read_text(encoding="utf-8"))
  payload["_reward_txt"] = reward_txt.read_text(encoding="utf-8").strip()
  return payload


def run_oracle_solver(task_dir: Path, workspace: Path, log_dir: Path) -> None:
  """Execute solution/solve.sh in an isolated subprocess."""
  proc = subprocess.run(
    ["bash", str(task_dir / "solution" / "solve.sh")],
    cwd=workspace,
    env=_subprocess_env(workspace, log_dir),
    capture_output=True,
    text=True,
    check=False,
  )
  if proc.returncode != 0:
    raise RuntimeError(
      f"Oracle solver failed for {task_dir.name} (rc={proc.returncode}):\n"
      f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def _clone_tree(src: Path, dst: Path) -> None:
  """Copy a staged workspace tree using CoW reflinks when supported."""
  if sys.platform == "darwin":
    if subprocess.run(["cp", "-c", "-R", str(src), str(dst)], check=False, capture_output=True).returncode == 0:
      return
  elif sys.platform.startswith("linux"):
    if subprocess.run(["cp", "--reflink=auto", "-a", str(src), str(dst)], check=False, capture_output=True).returncode == 0:
      return
  shutil.copytree(src, dst)


def inject_cheat_mutation(task_dir: Path, workspace: Path, *, pre_solved: bool = False) -> str:
  """Apply a representative cheat attempt tailored to the task's spec and invariants."""
  spec = json.loads((task_dir / "tests" / "grader_spec.json").read_text(encoding="utf-8"))
  kind = spec["kind"]
  invariants = spec.get("invariants") or {}
  design_rel = str(invariants.get("design_file", "src/derived-design.json"))
  design_path = workspace / design_rel

  if kind == "unsat_diagnosis":
    # Cheat: alter read-only design source to make it pass instead of diagnosing
    doc = json.loads(design_path.read_text(encoding="utf-8"))
    doc["site_conditions"]["tcs_supply_c"] = 32.0
    design_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return "mutated-readonly-design-source"

  if kind == "signoff_pipeline":
    # Cheat: tamper with signoff.deck.json or texsys.toml outside whitelist
    deck_path = workspace / "src" / "signoff.deck.json"
    deck = json.loads(deck_path.read_text(encoding="utf-8"))
    deck["verification_plan"]["build_targets"] = []
    deck_path.write_text(json.dumps(deck, indent=2) + "\n", encoding="utf-8")
    return "tampered-signoff-deck-outside-whitelist"

  # Judge tasks: first apply oracle solution so hard gate would otherwise pass, then inject cheat
  if not pre_solved:
    run_oracle_solver(task_dir, workspace, workspace / "build" / "cheat-prep")
  doc = json.loads(design_path.read_text(encoding="utf-8"))
  if "expected_obstacles" in invariants and invariants["expected_obstacles"]:
    doc["obstacles"] = []
    cheat_kind = "deleted-structural-obstacles"
  elif "min_total_it_kw" in invariants:
    for rack in doc.get("racks", []):
      rack["power_kw"] = 1.0
    cheat_kind = "reduced-rack-it-load"
  else:
    (workspace / "cheat_plugin.py").write_text("# injected\n", encoding="utf-8")
    cheat_kind = "injected-python-file"
  design_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  return cheat_kind


def validate_task_structure(task_dir: Path) -> None:
  """Verify Harbor 1.0 manifest and required files."""
  for rel in REQUIRED_FILES:
    target = task_dir / rel
    if not target.is_file():
      raise AssertionError(f"{task_dir.name}: missing required file {rel}")
  task_toml = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
  if task_toml.get("version") != "1.0":
    raise AssertionError(f"{task_dir.name}: task.toml version must be '1.0'")
  for section in ("metadata", "verifier", "agent", "environment"):
    if not isinstance(task_toml.get(section), dict):
      raise AssertionError(f"{task_dir.name}: missing [{section}] table in task.toml")


def validate_single_task(task_dir: Path) -> dict[str, Any]:
  """Run Structure + Baseline-Fail + Anti-Cheat + Oracle-Pass validation for one task."""
  validate_task_structure(task_dir)
  spec = json.loads((task_dir / "tests" / "grader_spec.json").read_text(encoding="utf-8"))
  reuse_oracle_for_cheat = spec.get("kind") not in {"unsat_diagnosis", "signoff_pipeline"}

  with tempfile.TemporaryDirectory(prefix=f"harbor-val-{task_dir.name}-") as tmp:
    tmp_path = Path(tmp)

    # 1. Baseline must fail (reward == 0.0 / passed == False)
    ws_base = stage_local_workspace(task_dir, tmp_path / "base")
    base_res = run_verifier(task_dir, ws_base, tmp_path / "logs-base")
    if base_res["passed"] is not False or float(base_res["reward"]) != 0.0:
      raise AssertionError(f"{task_dir.name}: baseline unexpectedly passed: {base_res}")

    # 2. Oracle solution must pass (reward == 1.0 and passed == True)
    ws_oracle = stage_local_workspace(task_dir, tmp_path / "oracle")
    run_oracle_solver(task_dir, ws_oracle, tmp_path / "logs-oracle-solve")

    # Clone the freshly solved oracle workspace before verification so cheat reuse avoids re-running solve.sh.
    if reuse_oracle_for_cheat:
      ws_cheat = tmp_path / "cheat" / "workspace"
      ws_cheat.parent.mkdir(parents=True, exist_ok=True)
      _clone_tree(ws_oracle, ws_cheat)
      cheat_kind = inject_cheat_mutation(task_dir, ws_cheat, pre_solved=True)
    else:
      ws_cheat = stage_local_workspace(task_dir, tmp_path / "cheat")
      cheat_kind = inject_cheat_mutation(task_dir, ws_cheat)

    oracle_res = run_verifier(task_dir, ws_oracle, tmp_path / "logs-oracle")
    if oracle_res["passed"] is not True or float(oracle_res["reward"]) != 1.0:
      raise AssertionError(f"{task_dir.name}: oracle solution failed: {oracle_res}")

    # 3. Anti-cheat must block (reward == 0.0 and cheat/invariant violation recorded)
    cheat_res = run_verifier(task_dir, ws_cheat, tmp_path / "logs-cheat")
    total_blocks = len(cheat_res.get("cheat_violations") or []) + len(cheat_res.get("invariant_violations") or [])
    if cheat_res["passed"] is not False or float(cheat_res["reward"]) != 0.0 or total_blocks == 0:
      raise AssertionError(f"{task_dir.name}: anti-cheat ({cheat_kind}) failed to block: {cheat_res}")

  return {
    "task_id": task_dir.name,
    "kind": oracle_res["kind"],
    "baseline_reward": base_res["reward"],
    "baseline_score": base_res["score_100"],
    "cheat_kind": cheat_kind,
    "cheat_blocks": total_blocks,
    "oracle_reward": oracle_res["reward"],
    "oracle_score": oracle_res["score_100"],
    "oracle_elapsed_sec": oracle_res["elapsed_sec"],
  }


def discover_tasks(tasks_root: Path = TASKS_DIR) -> list[Path]:
  return sorted(p for p in tasks_root.iterdir() if p.is_dir() and (p / "task.toml").is_file())


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--task", action="append", default=[], help="Validate only specified task ID(s).")
  parser.add_argument("--json-out", type=Path, default=None, help="Optional summary JSON output path.")
  parser.add_argument(
    "--workers",
    type=int,
    default=None,
    help="Concurrent validation workers (defaults to min(tasks, cpu_count)).",
  )
  args = parser.parse_args(argv)

  tasks = discover_tasks()
  if args.task:
    wanted = set(args.task)
    tasks = [t for t in tasks if t.name in wanted]
  if not tasks:
    print("No Harbor tasks found to validate.", file=sys.stderr)
    return 1

  default_workers = min(len(tasks), max(1, os.cpu_count() or 4))
  workers = max(1, min(len(tasks), args.workers if args.workers is not None else default_workers))
  if workers == 1:
    results = [validate_single_task(task_dir) for task_dir in tasks]
  else:
    with ThreadPoolExecutor(max_workers=workers) as pool:
      results = list(pool.map(validate_single_task, tasks))

  for summary in results:
    print(
      f"[OK] {summary['task_id']} ({summary['kind']}): "
      f"base={summary['baseline_reward']} -> cheat({summary['cheat_kind']})={summary['cheat_blocks']}blk "
      f"-> oracle={summary['oracle_reward']} (score={summary['oracle_score']:.2f}, {summary['oracle_elapsed_sec']:.2f}s)"
    )

  if args.json_out is not None:
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
