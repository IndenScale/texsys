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


@pytest.fixture(scope="module", autouse=True)
def _isolate_runtime_state():
  import texsys.package_runtime as pr
  before_mods = set(sys.modules)
  before_owners = dict(pr._OWNERS)
  before_loaded = dict(pr._LOADED)
  before_sources = dict(pr._SOURCES)
  yield
  pr._OWNERS.clear()
  pr._OWNERS.update(before_owners)
  pr._LOADED.clear()
  pr._LOADED.update(before_loaded)
  pr._SOURCES.clear()
  pr._SOURCES.update(before_sources)
  for name in list(sys.modules):
    if name not in before_mods and name.startswith("texsys_"):
      sys.modules.pop(name, None)


@pytest.mark.parametrize("name", BENCHMARKS)
def test_benchmark_strict_derived_judge_passes_with_zero_custom_python(name: str, tmp_path: Path):
  src_dir = BENCH_DIR / name
  # Copy benchmark into isolated tmp_path to verify clean execution & incremental cache
  proj = tmp_path / name
  shutil.copytree(src_dir, proj, ignore=shutil.ignore_patterns("build"))

  # Verify zero project-specific Python files inside the benchmark
  assert list(proj.rglob("*.py")) == []

  from texsys.judge_engine import run_judge

  r1 = run_judge(proj, mode="strict-derived", write_outputs=True)
  assert r1["verdict"] == "pass"
  assert r1["exit_code"] == 0
  assert r1["hard_gate"] is True
  assert r1["score_100"] > 60.0
  assert r1["derivation_digest"].startswith("sha256:")
  assert r1["incremental_cache_hits"] == 0
  assert (proj / "build" / "judge" / "judge-report.json").is_file()
  review_text = (proj / "build" / "judge" / "chief-engineer-review.md").read_text(encoding="utf-8")
  assert "工程设计校审简报" in review_text
  assert "五维工程价值评价" in review_text

  # Second run must hit incremental cache
  r2 = run_judge(proj, mode="strict-derived", write_outputs=True)
  assert r2["incremental_cache_hits"] >= 1
  assert r2["cache_key"] == r1["cache_key"]

  # Switching weight profile invalidates cache cleanly
  r3 = run_judge(proj, mode="strict-derived", weights="time-to-token-first", write_outputs=True)
  assert r3["cache_key"] != r1["cache_key"]
  assert r3["incremental_cache_hits"] == 0
  assert r3["weight_profile_name"] == "time-to-token-first"


def test_cli_texsys_judge_and_mcp_tool_integration(tmp_path: Path):
  proj = tmp_path / "s2-10mw-liquid-superpod"
  shutil.copytree(BENCH_DIR / "s2-10mw-liquid-superpod", proj, ignore=shutil.ignore_patterns("build"))

  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "judge", str(proj), "--mode", "strict-derived", "--json"],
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
    "params": {"name": "texsys_judge", "arguments": {"mode": "strict-derived"}},
  })
  assert call_resp is not None
  assert call_resp["result"]["isError"] is False
  mcp_payload = json.loads(call_resp["result"]["content"][0]["text"])
  assert mcp_payload["verdict"] == "pass"
  assert mcp_payload["incremental_cache_hits"] >= 1
