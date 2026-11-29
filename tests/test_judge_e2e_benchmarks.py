"""End-to-end tests for the 4 open-source synthetic AIDC benchmarks, incremental caching, CLI & MCP."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH_DIR = ROOT / "examples" / "aidc-judge-benchmarks"
BENCHMARKS = (
  "s1-2mw-brownfield-hybrid",
  "s2-10mw-liquid-superpod",
  "s3-40mw-multifloor-building",
  "s4-100mw-campus-phased",
)


def _copy_benchmark(name: str, destination: Path) -> Path:
  proj = destination / name
  shutil.copytree(BENCH_DIR / name, proj, ignore=shutil.ignore_patterns("build"))
  # Copied projects must keep using their declared workspace packages, not the
  # former ambient-entry-point fallback.
  for filename in ("texsys.toml", "texsys.lock"):
    path = proj / filename
    path.write_text(
      path.read_text(encoding="utf-8").replace('"../../../packages/', f'"{ROOT.as_posix()}/packages/'),
      encoding="utf-8",
    )
  from texsys.dependencies import lock_project
  lock_project(proj)
  return proj


@pytest.fixture(scope="module", autouse=True)
def _isolate_runtime_state():
  import texsys.package_runtime as pr
  before_mods = set(sys.modules)
  before_owners = dict(pr._OWNERS)
  before_loaded = dict(pr._LOADED)
  before_sources = dict(pr._SOURCES)
  displaced = {}
  for name, module in tuple(sys.modules.items()):
    file = getattr(module, "__file__", None)
    if name.startswith("texsys_") and file and Path(file).resolve().is_relative_to(ROOT / "packages"):
      displaced[name] = module
      sys.modules.pop(name, None)
  pr._OWNERS.clear()
  pr._LOADED.clear()
  pr._SOURCES.clear()
  yield
  pr._OWNERS.clear()
  pr._OWNERS.update(before_owners)
  pr._LOADED.clear()
  pr._LOADED.update(before_loaded)
  pr._SOURCES.clear()
  pr._SOURCES.update(before_sources)
  sys.modules.update(displaced)
  for name in list(sys.modules):
    if name not in before_mods and name.startswith("texsys_"):
      sys.modules.pop(name, None)


@pytest.mark.parametrize("name", BENCHMARKS)
def test_benchmark_compatibility_judge_passes_with_zero_custom_python(name: str, tmp_path: Path):
  proj = _copy_benchmark(name, tmp_path)

  # Verify zero project-specific Python files inside the benchmark
  assert list(proj.rglob("*.py")) == []

  from texsys.judge_engine import run_judge

  r1 = run_judge(proj, mode="full", write_outputs=True)
  assert r1["verdict"] == "pass"
  assert r1["exit_code"] == 0
  assert r1["hard_gate"] is True
  assert r1["score_100"] > 60.0
  assert r1["design_source"]["authority"] == "authoritative-derived-input"
  assert r1["design_source"]["path"] == "src/derived-design.json"
  assert r1["derivation_digest"].startswith("sha256:")
  assert r1["incremental_cache_hits"] == 0
  assert (proj / "build" / "judge" / "judge-report.json").is_file()
  review_text = (proj / "build" / "judge" / "chief-engineer-review.md").read_text(encoding="utf-8")
  assert "工程设计校审简报" in review_text
  assert "五维工程价值评价" in review_text

  # Second run must hit incremental cache
  r2 = run_judge(proj, mode="full", write_outputs=True)
  assert r2["incremental_cache_hits"] >= 1
  assert r2["cache_key"] == r1["cache_key"]

  # Switching weight profile invalidates cache cleanly
  r3 = run_judge(proj, mode="full", weights="time-to-token-first", write_outputs=True)
  assert r3["cache_key"] != r1["cache_key"]
  assert r3["incremental_cache_hits"] == 0
  assert r3["weight_profile_name"] == "time-to-token-first"


def test_cli_texsys_judge_and_mcp_tool_integration(tmp_path: Path):
  proj = _copy_benchmark("s2-10mw-liquid-superpod", tmp_path)

  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "judge", str(proj), "--mode", "full", "--json"],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0, proc.stderr
  payload = json.loads(proc.stdout)
  assert payload["verdict"] == "pass"
  assert payload["hard_gate"] is True

  # MCP server integration
  from texsys.mcp_server import TexsysMcpServer

  server = TexsysMcpServer(proj)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  assert tools_resp is not None
  tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
  assert "texsys_judge" in tool_names

  call_resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "texsys_judge", "arguments": {"mode": "full"}},
  })
  assert call_resp is not None
  assert call_resp["result"]["isError"] is False
  mcp_payload = json.loads(call_resp["result"]["content"][0]["text"])
  assert mcp_payload["verdict"] == "pass"
  assert mcp_payload["incremental_cache_hits"] >= 1


def test_historical_benchmark_fails_closed_in_strict_derived_mode(tmp_path: Path):
  from texsys.judge_engine import run_judge

  proj = _copy_benchmark("s2-10mw-liquid-superpod", tmp_path)
  report = run_judge(proj, mode="strict-derived", write_outputs=False)
  assert report["verdict"] == "fail"
  assert report["hard_gate"] is False
  assert any(item["reason"] == "MISSING-PDK-LOCKED-VALUE" for item in report["unresolved"])
  assert any(item["rule"] == "TRUST-SELF-REPORT-001" for item in report["violations"])
