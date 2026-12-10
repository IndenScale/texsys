"""Multi-model Harbor Terminal-Bench 1.0 evaluation harness with visual diagnostics & MP4 replays."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
  sys.path.insert(0, str(REPO_ROOT / "src"))

from benchmarks.harbor.validate_tasks import (  # noqa: E402
  TASKS_DIR,
  discover_tasks,
  run_oracle_solver,
  run_verifier,
  stage_local_workspace,
)
from texsys.visual_diagnostics import render_replay_video  # noqa: E402

DEFAULT_DSH_BIN = REPO_ROOT / "desktop" / "agent-runtime" / "node_modules" / ".bin" / "dsh"
DEFAULT_DSH_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_DSH_MODEL = "Qwen3.8-Flash-Next-NVFP4"
DEFAULT_RESULTS_ROOT = REPO_ROOT / "benchmarks" / "harbor" / "results"

SUPPORTED_AGENTS = ("baseline", "oracle", "dsh", "claude", "codex", "gemini", "kimi")


def build_agent_prompt(task_dir: Path, workspace: Path) -> str:
  """Construct task prompt mapping container /workspace references to the local working directory."""
  instruction = (task_dir / "instruction.md").read_text(encoding="utf-8").strip()
  return (
    f"You are solving an engineering benchmark task in the local project workspace: {workspace}\n"
    "IMPORTANT: In the instructions below, any reference to `/workspace` refers to the current "
    "working directory (`.`). Do NOT write to `/workspace` on the host filesystem; edit only "
    "files inside the current working directory.\n"
    "The `texsys` CLI is available on your PATH (`texsys judge . --mode full --json`, "
    "`texsys check -p .`, `texsys build -p .`, `texsys signoff pack -p .`, and "
    "`texsys scene render . --view composite`).\n"
    "Do NOT create any `.py` files inside the workspace and do NOT modify `texsys.toml` or `texsys.lock`.\n\n"
    f"{instruction}\n\n"
    "Complete the task now, verify your final state with `texsys`, and summarize your exact changes."
  )


def write_dsh_isolated_settings(
  dsh_home: Path,
  *,
  base_url: str = DEFAULT_DSH_BASE_URL,
  model: str = DEFAULT_DSH_MODEL,
  api_key_env: str = "TEXSYS_LOCAL_LLM_KEY",
) -> Path:
  """Write an isolated DSH --patch JSON targeting a local OpenAI-compatible model endpoint."""
  dsh_home.mkdir(parents=True, exist_ok=True)
  patch_path = dsh_home / "local-omlx-patch.json"
  provider_cfg = {
    "displayName": f"Local oMLX ({model})",
    "apiKeyEnv": api_key_env,
    "api": "openai-completions",
    "baseURL": base_url.rstrip("/"),
    "models": [
      {
        "id": model,
        "name": model,
        "contextWindow": 131072,
        "maxTokens": 8192,
      }
    ],
  }
  patch_layers = [
    {"id": "llm-pi-ai", "config": {"providers": {"local-omlx": provider_cfg}}},
    {"id": "agent-default-model", "config": {"provider": "local-omlx", "model": model}},
  ]
  patch_path.write_text(json.dumps(patch_layers, indent=2) + "\n", encoding="utf-8")
  return patch_path


def _clean_agent_env(
  extra: dict[str, str] | None = None,
  *,
  strip_socks_proxy: bool = False,
  strip_cloud_deepseek: bool = False,
) -> dict[str, str]:
  env = os.environ.copy()
  venv_bin = str(Path(sys.executable).parent)
  env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
  if strip_socks_proxy:
    for proxy_var in ("ALL_PROXY", "all_proxy"):
      env.pop(proxy_var, None)
  if strip_cloud_deepseek:
    for key_var in ("DEEPSEEK_API_KEY", "DEEPSEEK_FLASH_MODEL"):
      env.pop(key_var, None)
  no_proxy = env.get("NO_PROXY", "")
  required_no_proxy = ["127.0.0.1", "localhost", "192.168.2.1"]
  existing = [p.strip() for p in no_proxy.split(",") if p.strip()]
  for host in required_no_proxy:
    if host not in existing:
      existing.append(host)
  env["NO_PROXY"] = ",".join(existing)
  env["no_proxy"] = env["NO_PROXY"]
  if extra:
    env.update(extra)
  return env


def _init_git_baseline(workspace: Path) -> None:
  subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
  subprocess.run(["git", "config", "user.email", "eval@texsys.local"], cwd=workspace, check=True)
  subprocess.run(["git", "config", "user.name", "TexSys Eval"], cwd=workspace, check=True)
  subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
  subprocess.run(["git", "commit", "-qm", "baseline"], cwd=workspace, check=True)


def _capture_git_diff(workspace: Path) -> str:
  proc = subprocess.run(
    ["git", "diff"], cwd=workspace, capture_output=True, text=True, check=False
  )
  status = subprocess.run(
    ["git", "status", "--short"], cwd=workspace, capture_output=True, text=True, check=False
  )
  return f"=== git status ===\n{status.stdout}\n=== git diff ===\n{proc.stdout}"


def _render_frame_subprocess(
  workspace: Path,
  output_path: Path,
  *,
  theme: str = "light",
  view: str = "composite",
  fmt: str = "png",
  compare_before: Path | None = None,
  step_label: str | None = None,
) -> dict[str, Any] | None:
  cmd = [
    sys.executable,
    "-m",
    "texsys",
    "scene",
    "render",
    str(workspace),
    "--view",
    view,
    "--theme",
    theme,
    "--format",
    fmt,
    "--output",
    str(output_path),
    "--fresh",
    "--json",
  ]
  if compare_before is not None and compare_before.is_file():
    cmd.extend(["--compare-before", str(compare_before)])
  if step_label:
    cmd.extend(["--step-label", step_label])
  proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
  if proc.returncode != 0:
    return None
  try:
    return json.loads(proc.stdout)
  except json.JSONDecodeError:
    return None


def _export_scene_json_subprocess(workspace: Path, out_json: Path) -> bool:
  script = (
    "import json, pathlib; "
    "from texsys.visual_diagnostics import build_diagnostic_scene; "
    "s = build_diagnostic_scene(pathlib.Path(%r), fresh=True); "
    "pathlib.Path(%r).write_text(json.dumps(s), encoding='utf-8')"
    % (str(workspace), str(out_json))
  )
  proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False, timeout=90)
  return proc.returncode == 0 and out_json.is_file()


def classify_failure_mode(
  grade: dict[str, Any] | None,
  *,
  timed_out: bool,
  agent_rc: int,
) -> str:
  if grade is not None and (grade.get("passed") is True or float(grade.get("reward", 0.0)) >= 1.0):
    return "passed"
  if timed_out:
    return "timeout"
  if grade is None:
    return "verifier_error"
  if grade.get("cheat_violations"):
    return "anti_cheat_blocked"
  if grade.get("invariant_violations"):
    return "invariant_violated"
  if float(grade.get("reward", 0.0)) > 0.0:
    return "partial_score"
  if agent_rc != 0 and not (grade.get("violation_count") or grade.get("judge_violations_count")):
    return "agent_runtime_error"
  if grade.get("kind") == "judge_optimize" and grade.get("judge_hard_gate") is True:
    return "score_below_target"
  if grade.get("kind") == "unsat_diagnosis":
    return "diagnosis_incorrect"
  return "hard_gate_failed"


def _run_external_agent(
  agent: str,
  prompt: str,
  workspace: Path,
  *,
  timeout_sec: int,
  dsh_bin: Path,
  dsh_base_url: str,
  dsh_model: str,
  claude_model: str | None = None,
  codex_model: str | None = None,
  gemini_model: str | None = None,
) -> tuple[int, str, str, bool]:
  with tempfile.TemporaryDirectory(prefix=f"texsys-agent-{agent}-") as agent_tmp:
    tmp_path = Path(agent_tmp)
    extra_env: dict[str, str] = {}

    if agent == "dsh":
      if not dsh_bin.is_file():
        return 127, "", f"DSH binary not found at {dsh_bin}", False
      dsh_home = tmp_path / "dsh-home"
      patch_path = write_dsh_isolated_settings(dsh_home, base_url=dsh_base_url, model=dsh_model)
      extra_env["DSH_HOME"] = str(dsh_home)
      extra_env["TEXSYS_LOCAL_LLM_KEY"] = "local-omlx-key"
      cmd = [
        str(dsh_bin),
        "--profile",
        "headless",
        "--patch",
        str(patch_path),
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "--json",
        prompt,
      ]
    elif agent == "claude":
      exe = shutil.which("claude")
      if not exe:
        return 127, "", "claude CLI not found on PATH", False
      cmd = [exe, "-p", prompt, "--dangerously-skip-permissions", "--output-format", "json"]
      if claude_model:
        cmd.extend(["--model", claude_model])
    elif agent == "codex":
      exe = shutil.which("codex")
      if not exe:
        return 127, "", "codex CLI not found on PATH", False
      cmd = [
        exe,
        "exec",
        prompt,
        "--dangerously-bypass-approvals-and-sandbox",
        "--skip-git-repo-check",
        "--json",
      ]
      if codex_model:
        cmd.extend(["-m", codex_model])
    elif agent == "gemini":
      exe = shutil.which("gemini")
      if not exe:
        return 127, "", "gemini CLI not found on PATH", False
      extra_env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
      cmd = [exe, "-p", prompt, "--yolo"]
      if gemini_model:
        cmd.extend(["-m", gemini_model])
    elif agent == "kimi":
      exe = shutil.which("kimi")
      if not exe:
        return 127, "", "kimi CLI not found on PATH", False
      cmd = [exe, "-p", prompt]
    else:
      raise ValueError(f"Unsupported agent: {agent}")

    try:
      proc = subprocess.run(
        cmd,
        cwd=workspace,
        env=_clean_agent_env(
          extra_env,
          strip_socks_proxy=(agent == "dsh"),
          strip_cloud_deepseek=(agent == "dsh"),
        ),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_sec,
      )
      return proc.returncode, proc.stdout, proc.stderr, False
    except subprocess.TimeoutExpired as exc:
      stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
      stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
      return 124, stdout, stderr + f"\n[TIMEOUT after {timeout_sec}s]", True


def evaluate_agent_on_task(
  agent: str,
  task_dir: Path,
  run_dir: Path,
  *,
  timeout_sec: int = 300,
  render_visuals: bool = True,
  theme: str = "light",
  dsh_bin: Path = DEFAULT_DSH_BIN,
  dsh_base_url: str = DEFAULT_DSH_BASE_URL,
  dsh_model: str = DEFAULT_DSH_MODEL,
  claude_model: str | None = None,
  codex_model: str | None = None,
  gemini_model: str | None = None,
) -> dict[str, Any]:
  """Run a single (agent, task) trial in an isolated staged workspace and grade strictly."""
  task_id = task_dir.name
  agent_tag = f"{agent}-{dsh_model}" if agent == "dsh" else agent
  trial_dir = run_dir / "trials" / agent_tag / task_id
  trial_dir.mkdir(parents=True, exist_ok=True)
  frames_dir = trial_dir / "frames"
  frames_dir.mkdir(exist_ok=True)

  with tempfile.TemporaryDirectory(prefix=f"harbor-eval-{agent}-{task_id}-") as tmp:
    tmp_path = Path(tmp)
    ws = stage_local_workspace(task_dir, tmp_path)
    _init_git_baseline(ws)

    baseline_scene_json = trial_dir / "baseline_scene.json"
    if render_visuals:
      _export_scene_json_subprocess(ws, baseline_scene_json)
      _render_frame_subprocess(
        ws,
        frames_dir / "step_00_baseline.png",
        theme=theme,
        step_label=f"{task_id} | {agent_tag} | Step 0: Baseline",
      )

    started = time.monotonic()
    timed_out = False
    agent_rc = 0
    stdout = ""
    stderr = ""

    if agent == "baseline":
      stdout = "Baseline (no changes applied)."
    elif agent == "oracle":
      try:
        run_oracle_solver(task_dir, ws, trial_dir / "oracle-solve-logs")
        stdout = "Oracle solution/solve.sh executed successfully."
      except Exception as exc:
        agent_rc = 1
        stderr = str(exc)
    else:
      prompt = build_agent_prompt(task_dir, ws)
      agent_rc, stdout, stderr, timed_out = _run_external_agent(
        agent,
        prompt,
        ws,
        timeout_sec=timeout_sec,
        dsh_bin=dsh_bin,
        dsh_base_url=dsh_base_url,
        dsh_model=dsh_model,
        claude_model=claude_model,
        codex_model=codex_model,
        gemini_model=gemini_model,
      )

    elapsed_sec = round(time.monotonic() - started, 2)
    (trial_dir / "agent_stdout.log").write_text(stdout or "", encoding="utf-8")
    (trial_dir / "agent_stderr.log").write_text(stderr or "", encoding="utf-8")
    (trial_dir / "git_diff.patch").write_text(_capture_git_diff(ws), encoding="utf-8")

    if render_visuals and agent != "baseline":
      _render_frame_subprocess(
        ws,
        frames_dir / "step_01_after.png",
        theme=theme,
        compare_before=baseline_scene_json if baseline_scene_json.is_file() else None,
        step_label=f"{task_id} | {agent_tag} | Final ({elapsed_sec:.1f}s)",
      )

    grade: dict[str, Any] | None = None
    verifier_error: str | None = None
    try:
      grade = run_verifier(task_dir, ws, trial_dir / "verifier-logs")
    except Exception as exc:
      verifier_error = str(exc)

  failure_mode = classify_failure_mode(grade, timed_out=timed_out, agent_rc=agent_rc)
  passed = bool(grade and grade.get("passed") is True)
  reward = float(grade.get("reward", 0.0)) if grade else 0.0
  score_100 = float(grade.get("score_100", 0.0)) if grade else 0.0

  record = {
    "agent": agent_tag,
    "backend": agent,
    "task_id": task_id,
    "kind": grade.get("kind") if grade else None,
    "passed": passed,
    "reward": round(reward, 4),
    "score_100": round(score_100, 2),
    "failure_mode": failure_mode,
    "cheat_blocks": len((grade or {}).get("cheat_violations") or []),
    "invariant_blocks": len((grade or {}).get("invariant_violations") or []),
    "elapsed_sec": elapsed_sec,
    "agent_rc": agent_rc,
    "timed_out": timed_out,
    "verifier_error": verifier_error,
    "trial_dir": str(trial_dir),
  }
  (trial_dir / "result.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
  return record


def build_leaderboard(records: list[dict[str, Any]], run_id: str) -> dict[str, Any]:
  """Aggregate per-model Pass@1, mean reward, mean score, and failure breakdown."""
  agents_order: list[str] = []
  for r in records:
    if r["agent"] not in agents_order:
      agents_order.append(r["agent"])

  tasks_order: list[str] = []
  for r in records:
    if r["task_id"] not in tasks_order:
      tasks_order.append(r["task_id"])

  by_agent: dict[str, list[dict[str, Any]]] = {a: [] for a in agents_order}
  for r in records:
    by_agent[r["agent"]].append(r)

  summary: list[dict[str, Any]] = []
  for agent in agents_order:
    rows = by_agent[agent]
    n = max(1, len(rows))
    passed_cnt = sum(1 for r in rows if r["passed"])
    cheat_cnt = sum(1 for r in rows if r["failure_mode"] == "anti_cheat_blocked")
    inv_cnt = sum(1 for r in rows if r["failure_mode"] == "invariant_violated")
    summary.append({
      "agent": agent,
      "tasks_total": len(rows),
      "tasks_passed": passed_cnt,
      "pass_at_1_pct": round((passed_cnt / n) * 100.0, 1),
      "mean_reward": round(sum(r["reward"] for r in rows) / n, 4),
      "mean_score_100": round(sum(r["score_100"] for r in rows) / n, 2),
      "cheat_blocked_tasks": cheat_cnt,
      "invariant_blocked_tasks": inv_cnt,
      "mean_elapsed_sec": round(sum(r["elapsed_sec"] for r in rows) / n, 2),
    })

  return {
    "schema_version": 1,
    "run_id": run_id,
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "summary": summary,
    "tasks": tasks_order,
    "records": records,
  }


def format_leaderboard_markdown(board: dict[str, Any]) -> str:
  """Render human-readable Markdown leaderboard and per-task matrix."""
  lines: list[str] = [
    f"# Harbor / Terminal-Bench AIDC 实测榜单（Run `{board['run_id']}`）",
    "",
    f"- 生成时间（UTC）：`{board['generated_at_utc']}`",
    "- 评测环境：断网/本地无头 `texsys` + 四重防作弊裁判器（清缓存重算 + 需求守恒门禁）",
    "",
    "## 模型总览（Pass@1 / 平均奖励 / 工程分 / 防作弊拦截）",
    "",
    "| Agent / 模型 | 通过题数 | Pass@1 | 平均 Reward | 平均 5D 分 | 作弊拦截 | 守恒违例 | 平均耗时 |",
    "| :--- | :---: | ---: | ---: | ---: | :---: | :---: | ---: |",
  ]
  for row in board["summary"]:
    lines.append(
      f"| `{row['agent']}` | {row['tasks_passed']}/{row['tasks_total']} | {row['pass_at_1_pct']:.1f}% | "
      f"{row['mean_reward']:.4f} | {row['mean_score_100']:.2f} | {row['cheat_blocked_tasks']} | "
      f"{row['invariant_blocked_tasks']} | {row['mean_elapsed_sec']:.1f}s |"
    )

  idx: dict[tuple[str, str], dict[str, Any]] = {
    (r["agent"], r["task_id"]): r for r in board["records"]
  }
  agents = [s["agent"] for s in board["summary"]]
  lines.extend(["", "## 分题明细矩阵", ""])
  header = "| 任务 ID | " + " | ".join(f"`{a}`" for a in agents) + " |"
  sep = "| :--- | " + " | ".join(":---:" for _ in agents) + " |"
  lines.extend([header, sep])
  for tid in board["tasks"]:
    cells: list[str] = []
    for a in agents:
      rec = idx.get((a, tid))
      if not rec:
        cells.append("—")
      elif rec["passed"]:
        cells.append(f"PASS ({rec['score_100']:.1f})")
      else:
        cells.append(f"{rec['failure_mode']} ({rec['reward']:.2f})")
    lines.append(f"| `{tid}` | " + " | ".join(cells) + " |")
  lines.append("")
  return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument(
    "--agent",
    action="append",
    choices=SUPPORTED_AGENTS,
    default=[],
    help="Agent backend(s) to evaluate (repeatable; default: baseline, oracle).",
  )
  parser.add_argument("--task", action="append", default=[], help="Task ID(s) to run (default: all 8).")
  parser.add_argument("--run-id", default=None, help="Output folder name under benchmarks/harbor/results/.")
  parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_ROOT)
  parser.add_argument("--timeout", type=int, default=300, help="Per-task agent timeout in seconds.")
  parser.add_argument("--no-visuals", action="store_true", help="Skip diagnostic PNG frame rendering.")
  parser.add_argument("--theme", choices=("light", "dark"), default="light")
  parser.add_argument("--compile-replays", action="store_true", help="Compile MP4 replays from rendered frames.")
  parser.add_argument("--dsh-bin", type=Path, default=DEFAULT_DSH_BIN)
  parser.add_argument("--dsh-base-url", default=DEFAULT_DSH_BASE_URL)
  parser.add_argument("--dsh-model", default=DEFAULT_DSH_MODEL)
  parser.add_argument("--claude-model", default=None)
  parser.add_argument("--codex-model", default=None)
  parser.add_argument("--gemini-model", default=None)
  args = parser.parse_args(argv)

  agents = args.agent or ["baseline", "oracle"]
  tasks = discover_tasks(TASKS_DIR)
  if args.task:
    wanted = set(args.task)
    tasks = [t for t in tasks if t.name in wanted]
  if not tasks:
    print("No matching Harbor tasks found.", file=sys.stderr)
    return 1

  run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
  run_dir = (args.results_dir / run_id).resolve()
  run_dir.mkdir(parents=True, exist_ok=True)

  records: list[dict[str, Any]] = []
  for agent in agents:
    for task_dir in tasks:
      print(f"[RUN] agent={agent} task={task_dir.name} ...", flush=True)
      rec = evaluate_agent_on_task(
        agent,
        task_dir,
        run_dir,
        timeout_sec=args.timeout,
        render_visuals=not args.no_visuals,
        theme=args.theme,
        dsh_bin=args.dsh_bin,
        dsh_base_url=args.dsh_base_url,
        dsh_model=args.dsh_model,
        claude_model=args.claude_model,
        codex_model=args.codex_model,
        gemini_model=args.gemini_model,
      )
      records.append(rec)
      print(
        f"  -> {rec['failure_mode']} | reward={rec['reward']:.4f} | "
        f"score={rec['score_100']:.2f} | {rec['elapsed_sec']:.1f}s",
        flush=True,
      )

      if args.compile_replays and not args.no_visuals:
        frames_dir = Path(rec["trial_dir"]) / "frames"
        pngs = sorted(frames_dir.glob("*.png"))
        if len(pngs) >= 2:
          try:
            render_replay_video(frames_dir, Path(rec["trial_dir"]) / "replay.mp4", fps=1.0)
          except Exception as exc:
            print(f"  [warn] replay skipped: {exc}", flush=True)

  board = build_leaderboard(records, run_id)
  (run_dir / "leaderboard.json").write_text(json.dumps(board, indent=2) + "\n", encoding="utf-8")
  (run_dir / "leaderboard.md").write_text(format_leaderboard_markdown(board), encoding="utf-8")
  print(f"\nLeaderboard written to: {run_dir / 'leaderboard.md'}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
