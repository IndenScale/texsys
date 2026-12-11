"""Tiered parallel CI orchestrator for TexSys on multi-core workstations."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class CheckSpec:
  name: str
  commands: tuple[list[str], ...]
  skip_reason: str | None = None


@dataclass(frozen=True)
class CheckResult:
  name: str
  status: str
  elapsed_s: float
  output: str = ""


def _resolve_bun() -> str:
  return shutil.which("bun") or "bun"


def _resolve_uv() -> str:
  return shutil.which("uv") or "uv"


def _run_check(spec: CheckSpec) -> CheckResult:
  if spec.skip_reason is not None:
    return CheckResult(name=spec.name, status=f"SKIPPED ({spec.skip_reason})", elapsed_s=0.0)
  started = time.monotonic()
  logs: list[str] = []
  env = dict(os.environ)
  for cmd in spec.commands:
    proc = subprocess.run(
      cmd,
      cwd=REPO_ROOT,
      env=env,
      capture_output=True,
      text=True,
    )
    if proc.stdout:
      logs.append(proc.stdout.rstrip())
    if proc.stderr:
      logs.append(proc.stderr.rstrip())
    if proc.returncode != 0:
      return CheckResult(
        name=spec.name,
        status=f"FAIL (exit {proc.returncode})",
        elapsed_s=time.monotonic() - started,
        output="\n".join(part for part in logs if part),
      )
  return CheckResult(
    name=spec.name,
    status="PASS",
    elapsed_s=time.monotonic() - started,
    output="\n".join(part for part in logs if part),
  )


def _run_wave(title: str, specs: list[CheckSpec], max_workers: int) -> list[CheckResult]:
  print(f"=== Wave: {title} ({len(specs)} task(s), max_workers={max_workers}) ===", flush=True)
  order = {spec.name: idx for idx, spec in enumerate(specs)}
  results: list[CheckResult] = []
  with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(specs)))) as pool:
    future_map = {pool.submit(_run_check, spec): spec.name for spec in specs}
    for future in as_completed(future_map):
      result = future.result()
      results.append(result)
      print(f"  [{result.status}] {result.name} ({result.elapsed_s:.2f}s)", flush=True)
      if result.status.startswith("FAIL") and result.output:
        print(f"--- Output: {result.name} ---\n{result.output}\n--- End {result.name} ---", flush=True)
  results.sort(key=lambda item: order[item.name])
  return results


def _build_waves(tier: str, pytest_jobs: int) -> list[tuple[str, list[CheckSpec]]]:
  uv = _resolve_uv()
  bun = _resolve_bun()

  fast_workers = max(1, min(pytest_jobs, 16))
  e2e_workers = max(1, min(pytest_jobs, 12))
  harbor_workers = max(1, min(pytest_jobs, 8))

  wave1 = [
    CheckSpec("ruff-check", ([uv, "run", "--locked", "ruff", "check", "."],)),
    CheckSpec("eslint", ([bun, "node_modules/eslint/bin/eslint.js", "."],)),
    CheckSpec("prettier-check", ([bun, "node_modules/prettier/bin/prettier.cjs", "--check", "."],)),
    CheckSpec("markdownlint", ([bun, "node_modules/markdownlint-cli2/markdownlint-cli2.mjs", "**/*.md"],)),
    CheckSpec(
      "md-command-policy",
      ([bun, "tools/run-node-tests.mjs", "tools/markdownlint-rules/no-python-pip-commands.test.cjs"],),
    ),
    CheckSpec("sync-locks", ([uv, "run", "--locked", "tools/sync_locks.py", "--include-harbor", "--check"],)),
    CheckSpec(
      "distribution-policy",
      ([uv, "run", "--locked", "python", "src/texsys/distribution.py", "--revision", "HEAD"],),
    ),
    CheckSpec(
      "pytest-fast",
      (
        [
          uv,
          "run",
          "--locked",
          "pytest",
          "-n",
          str(fast_workers),
          "--dist=worksteal",
          "-m",
          "not e2e and not harbor and not visual and not studio",
        ],
      ),
    ),
  ]

  waves: list[tuple[str, list[CheckSpec]]] = [("fast", wave1)]
  if tier in {"pr", "full"}:
    wave2 = [
      CheckSpec(
        "pytest-e2e",
        ([uv, "run", "--locked", "pytest", "-n", str(e2e_workers), "--dist=worksteal", "-m", "e2e and not studio"],),
      ),
      CheckSpec(
        "harbor-validate",
        ([uv, "run", "--locked", "python", "benchmarks/harbor/validate_tasks.py", "--workers", str(harbor_workers)],),
      ),
      CheckSpec(
        "pytest-harbor",
        ([uv, "run", "--locked", "pytest", "-n", str(harbor_workers), "--dist=worksteal", "-m", "harbor and not studio"],),
      ),
    ]
    waves.append(("pr", wave2))

  if tier == "full":
    playwright_installed = (REPO_ROOT / "node_modules" / "playwright").exists()
    wave3 = [
      CheckSpec(
        "pytest-visual",
        ([uv, "run", "--locked", "pytest", "-m", "visual and not studio"],),
        skip_reason=None if playwright_installed else "playwright not installed",
      ),
    ]
    waves.append(("full", wave3))

  return waves


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="Run tiered parallel CI checks for TexSys.")
  parser.add_argument(
    "--tier",
    choices=("fast", "pr", "full"),
    default="fast",
    help="CI tier to run (default: fast).",
  )
  parser.add_argument(
    "--workers",
    type=int,
    default=min(os.cpu_count() or 8, 16),
    help="Worker budget for parallel task/test waves (default: min(cpu_count, 16)).",
  )
  args = parser.parse_args(argv)

  wall_start = time.monotonic()
  all_results: list[CheckResult] = []
  for title, specs in _build_waves(args.tier, args.workers):
    wave_workers = min(args.workers, len(specs))
    all_results.extend(_run_wave(title, specs, wave_workers))

  wall_elapsed = time.monotonic() - wall_start
  print("\n=== CI Summary ===")
  name_width = max(len(r.name) for r in all_results)
  for r in all_results:
    print(f"  {r.name:<{name_width}}  {r.elapsed_s:6.2f}s  {r.status}")
  print(f"Total wall time ({args.tier}): {wall_elapsed:.2f}s")

  failed = [r for r in all_results if r.status.startswith("FAIL")]
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
