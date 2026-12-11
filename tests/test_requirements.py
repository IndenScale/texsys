"""Tests for Requirements-as-Code traceability, budgets, waivers, hooks, and CI/Nightly integration."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from cli_process import ProjectCliRunner
from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.diagnostics import collect_project_diagnostics, diagnostics_to_sarif
from texsys.mcp_server import TexsysMcpServer
from texsys.requirements import (
  discover_requirements_files,
  load_requirements_suite,
  plan_requirement_execution,
)
from texsys.runner import discover_project_tasks, sync_ide_configs

pytestmark = pytest.mark.e2e

REPO = Path(__file__).resolve().parents[1]
HVAC_EXAMPLE = REPO / "examples" / "hvac-dynamic-station"
runner = ProjectCliRunner()


def _copy_hvac(tmp_path: Path, name: str = "station") -> Path:
  root = tmp_path / name
  shutil.copytree(
    HVAC_EXAMPLE,
    root,
    ignore=shutil.ignore_patterns("build", ".texsys-write.lock"),
  )
  manifest = root / "texsys.toml"
  manifest.write_text(
    manifest.read_text(encoding="utf-8").replace("../../packages/", f"{(REPO / 'packages').as_posix()}/"),
    encoding="utf-8",
  )
  lock_project(root)
  return root


def _set_chiller_capacity(root: Path, capacity_kw: float) -> None:
  path = root / "src" / "system.sdl.json"
  source = json.loads(path.read_text(encoding="utf-8"))
  source["components"]["Chiller"]["behavior"]["parameters"]["capacity_kw"]["value"] = capacity_kw
  path.write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")


def test_end_to_end_profiles_budgets_object_trace_and_junit(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)

  assert len(discover_requirements_files(station)) == 1
  suite = load_requirements_suite(station)
  assert len(suite["requirements"]) == 6

  # Fast profile executes only formal-check
  fast_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "fast", "--format", "json"])
  assert fast_res.exit_code == 0, fast_res.output
  fast_payload = json.loads(fast_res.stdout)
  assert fast_payload["status"] == "pass"
  assert [r["id"] for r in fast_payload["requirements"]] == ["REQ-HVAC-001"]

  # PR profile executes engineering-check + manual-signoff and writes JUnit + trace artifacts
  junit_path = station / "build" / "reports" / "pr.junit.xml"
  pr_res = runner.invoke(
    app,
    [
      "requirements",
      "verify",
      "-p",
      str(station),
      "--profile",
      "pr",
      "--junit",
      str(junit_path),
      "--format",
      "json",
    ],
  )
  assert pr_res.exit_code == 0, pr_res.output
  pr_payload = json.loads(pr_res.stdout)
  assert pr_payload["status"] == "pass"
  assert pr_payload["summary"]["total"] == 4
  assert pr_payload["summary"]["passed"] == 4
  assert pr_payload["summary"]["coverage_pct"] == 100.0

  req2 = next(r for r in pr_payload["requirements"] if r["id"] == "REQ-HVAC-002")
  assert req2["budget"]["operator"] == "<="
  assert req2["budget"]["limit"] == 12.0
  assert req2["budget"]["actual"] == pytest.approx(10.397438, abs=1e-4)
  assert req2["budget"]["margin"] > 1.5
  assert req2["budget"]["budget_status"] == "ok"

  # Reverse object trace index maps ColdStation.CH-01 -> governing requirements
  assert "ColdStation.CH-01" in pr_payload["object_trace"]
  ch_reqs = {item["requirement_id"] for item in pr_payload["object_trace"]["ColdStation.CH-01"]}
  assert {"REQ-HVAC-002", "REQ-HVAC-003"}.issubset(ch_reqs)

  # Generated artifacts & JUnit XML exist
  assert (station / "build" / "reports" / "requirements-trace.json").is_file()
  assert (station / "build" / "reports" / "requirements-trace.md").is_file()
  tree = ET.parse(junit_path)
  assert tree.getroot().attrib["tests"] == "4"
  assert tree.getroot().attrib["failures"] == "0"

  # Nightly profile includes transient scenarios and deduplicates scenarios
  plan = plan_requirement_execution(station, profile="nightly")
  assert len(plan["scenarios"]) == 2
  nightly_res = runner.invoke(
    app,
    ["requirements", "verify", "-p", str(station), "--profile", "nightly", "--format", "markdown"],
  )
  assert nightly_res.exit_code == 0, nightly_res.output
  assert "## Texsys Requirements & Budget Traceability" in nightly_res.stdout
  assert "REQ-HVAC-005" in nightly_res.stdout
  assert "REQ-HVAC-006" in nightly_res.stdout


def test_counterexample_freshness_invalidation_diagnostics_and_recovery(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)

  baseline = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr"])
  assert baseline.exit_code == 0, baseline.output

  # Mutate capacity_kw from 120 -> 60 without re-running engineering checks
  _set_chiller_capacity(station, 60)

  # Read-only trace must immediately detect stale evidence and return exit code 3 (indeterminate)
  stale_trace = runner.invoke(app, ["requirements", "trace", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert stale_trace.exit_code == 3, stale_trace.output
  stale_data = json.loads(stale_trace.stdout)
  assert stale_data["status"] == "indeterminate"
  req2_stale = next(r for r in stale_data["requirements"] if r["id"] == "REQ-HVAC-002")
  assert req2_stale["freshness"] == "stale"
  assert req2_stale["effective_status"] == "indeterminate"

  # Verify re-runs stale adapter -> fails with exit code 1 and negative budget margin
  failed_verify = runner.invoke(
    app,
    ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"],
  )
  assert failed_verify.exit_code == 1, failed_verify.output
  failed_data = json.loads(failed_verify.stdout)
  assert failed_data["status"] == "fail"
  req2_fail = next(r for r in failed_data["requirements"] if r["id"] == "REQ-HVAC-002")
  assert req2_fail["effective_status"] == "fail"
  assert req2_fail["budget"]["budget_status"] == "exceeded"
  assert req2_fail["budget"]["margin"] < 0

  # Tier 3 diagnostics & SARIF include REQ-HVAC-002
  diags = collect_project_diagnostics(station, tiers=("tier3",))
  assert any(d.rule_id == "REQ-HVAC-002" and d.severity == "error" for d in diags)
  sarif = diagnostics_to_sarif(diags)
  assert any(r["ruleId"] == "REQ-HVAC-002" for r in sarif["runs"][0]["results"])

  # Restore capacity_kw = 120 -> passes again
  _set_chiller_capacity(station, 120)
  recovered = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr"])
  assert recovered.exit_code == 0, recovered.output


def test_failing_scenario_counterexample_and_tighter_budget_override(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)

  # Counterexample 1: pump-trip scenario must fail (exit code 1)
  req_file = station / "src" / "station.requirements.json"
  doc = json.loads(req_file.read_text(encoding="utf-8"))
  doc["requirements"] = [
    {
      "id": "REQ-TRIP-FAIL",
      "title": "水泵跳闸故障工况不得超出负载温度",
      "tier": "nightly",
      "priority": "mandatory",
      "objects": ["ColdStation.LOAD-01"],
      "verification": {
        "kind": "scenario",
        "scenario": "assets/scenarios/pump-trip.json",
        "backend": "scipy",
        "variable": "ColdStation.LOAD-01.outlet_temperature_c",
      },
    }
  ]
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  trip_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "nightly", "--format", "json"])
  assert trip_res.exit_code == 1, trip_res.output
  trip_data = json.loads(trip_res.stdout)
  assert trip_data["requirements"][0]["effective_status"] == "fail"

  # Counterexample 2: pump-speed scenario passes its own <= 12 degC assertion,
  # but a tighter project budget (<= 9.0 degC) must fail the requirement!
  doc["budgets"] = [
    {"id": "BUD-TIGHT-TEMP", "operator": "<=", "limit": 9.0, "unit": "degC", "warn_margin_pct": 10.0}
  ]
  doc["requirements"] = [
    {
      "id": "REQ-TIGHT-BUDGET",
      "title": "项目严苛冷端温度预算 <= 9.0 degC",
      "tier": "nightly",
      "priority": "mandatory",
      "objects": ["ColdStation.LOAD-01"],
      "budget_id": "BUD-TIGHT-TEMP",
      "verification": {
        "kind": "scenario",
        "scenario": "assets/scenarios/pump-speed.json",
        "backend": "scipy",
        "variable": "ColdStation.LOAD-01.outlet_temperature_c",
      },
    }
  ]
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  tight_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "nightly", "--format", "json"])
  assert tight_res.exit_code == 1, tight_res.output
  tight_data = json.loads(tight_res.stdout)
  req = tight_data["requirements"][0]
  assert req["effective_status"] == "fail"
  assert req["budget"]["budget_status"] == "exceeded"
  assert req["budget"]["actual"] > 9.0


def test_waiver_governance_and_manual_signoff(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)
  _set_chiller_capacity(station, 60)  # force REQ-HVAC-002 to fail

  alt_note = station / "assets" / "reviews" / "waiver-evidence.md"
  alt_note.write_text("# 临时豁免替代评估说明\n", encoding="utf-8")

  req_file = station / "src" / "station.requirements.json"
  doc = json.loads(req_file.read_text(encoding="utf-8"))
  req2 = next(r for r in doc["requirements"] if r["id"] == "REQ-HVAC-002")

  # 1. Valid waiver -> effective_status="waived", raw_status="fail", overall pass (exit 0)
  req2["waiver"] = {
    "id": "WVR-2026-001",
    "reason": "临时减容概念演练豁免",
    "approved_by": "Chief Engineer",
    "expires_at": "2099-12-31",
    "alternative_evidence": "assets/reviews/waiver-evidence.md",
  }
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

  waived_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert waived_res.exit_code == 0, waived_res.output
  waived_data = json.loads(waived_res.stdout)
  r2 = next(r for r in waived_data["requirements"] if r["id"] == "REQ-HVAC-002")
  assert r2["raw_status"] == "fail"
  assert r2["effective_status"] == "waived"
  assert waived_data["summary"]["waived"] == 1

  # 2. Expired waiver -> rejected, cannot mask failure (exit 1)
  req2["waiver"]["expires_at"] = "2020-01-01"
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  expired_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert expired_res.exit_code == 1, expired_res.output
  expired_data = json.loads(expired_res.stdout)
  r2_exp = next(r for r in expired_data["requirements"] if r["id"] == "REQ-HVAC-002")
  assert r2_exp["effective_status"] == "fail"
  assert r2_exp["waiver_diagnostic"]["code"] == "REQ_WAIVER_EXPIRED"

  # 3. Missing alternative_evidence -> rejected (exit 1)
  req2["waiver"]["expires_at"] = "2099-12-31"
  req2["waiver"]["alternative_evidence"] = "assets/reviews/does-not-exist.md"
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  missing_ev_res = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert missing_ev_res.exit_code == 1, missing_ev_res.output
  missing_ev_data = json.loads(missing_ev_res.stdout)
  r2_inv = next(r for r in missing_ev_data["requirements"] if r["id"] == "REQ-HVAC-002")
  assert r2_inv["waiver_diagnostic"]["code"] == "REQ_WAIVER_INVALID"

  # 4. Manual signoff tampering & missing digest
  _set_chiller_capacity(station, 120)
  del req2["waiver"]
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  review_file = station / "assets" / "reviews" / "concept-review.md"
  review_file.write_text("# Modified without updating pinned digest\n", encoding="utf-8")
  tampered = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert tampered.exit_code == 1, tampered.output
  tampered_data = json.loads(tampered.stdout)
  r4 = next(r for r in tampered_data["requirements"] if r["id"] == "REQ-HVAC-004")
  assert r4["effective_status"] == "fail"
  assert "REQ_SIGNOFF_DIGEST_MISMATCH" in r4["message"]

  # Unpinned digest -> indeterminate (exit 3)
  req4 = next(r for r in doc["requirements"] if r["id"] == "REQ-HVAC-004")
  del req4["verification"]["evidence_digest"]
  req_file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
  unpinned = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr"])
  assert unpinned.exit_code == 3, unpinned.output


def test_build_target_pex_budget_and_package_test_bindings(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)

  # Write matching 3D routing JSON for PEX budget check (copied from test_pex geometry)
  routing_doc = {
    "schema_version": 1,
    "discipline": "hvac",
    "routes": [
      {
        "net_id": "CHW-SUPPLY-MAIN",
        "target": "PIPE-CHW-01",
        "discipline": "hvac",
        "prim_path": "/World/FWS/CHW_Main",
        "diameter_m": 0.065,
        "fittings_k": 1.2,
        "waypoints": [[0.0, 0.0, 1.0], [30.0, 0.0, 1.0], [30.0, 12.0, 1.0], [0.0, 12.0, 1.0]],
      },
      {
        "net_id": "CW-RETURN-MAIN",
        "target": "PIPE-CW-01",
        "discipline": "hvac",
        "prim_path": "/World/FWS/CW_Main",
        "diameter_m": 0.08,
        "fittings_k": 1.0,
        "waypoints": [[0.0, 0.0, 2.0], [20.0, 0.0, 2.0], [20.0, 10.0, 2.0]],
      },
    ],
  }
  (station / "src" / "piping.routing.json").write_text(json.dumps(routing_doc, indent=2) + "\n", encoding="utf-8")

  req_file = station / "src" / "station.requirements.json"
  req_file.write_text(
    json.dumps(
      {
        "schema_version": 1,
        "suite": "multi-verifier",
        "budgets": [
          {"id": "BUD-CHW-LEN", "operator": "<=", "limit": 80.0, "unit": "m"},
        ],
        "requirements": [
          {
            "id": "REQ-BUILD-BOM",
            "title": "设备清册构建目标通过",
            "tier": "pr",
            "priority": "mandatory",
            "objects": ["ColdStation"],
            "verification": {"kind": "build-target", "target": "hvac:equipment-bom"},
          },
          {
            "id": "REQ-PEX-LVS",
            "title": "HVAC 空间路由 LVS 一致",
            "tier": "pr",
            "priority": "mandatory",
            "objects": ["ColdStation.PIPE-CHW-01"],
            "verification": {"kind": "pex-budget", "discipline": "hvac", "check": "lvs"},
          },
          {
            "id": "REQ-PEX-LEN",
            "title": "冷水主干管空间提取长度 <= 80m",
            "tier": "pr",
            "priority": "mandatory",
            "objects": ["ColdStation.PIPE-CHW-01"],
            "budget_id": "BUD-CHW-LEN",
            "verification": {
              "kind": "pex-budget",
              "discipline": "hvac",
              "entity_id": "PIPE-CHW-01",
              "parameter": "length_m",
            },
          },
          {
            "id": "REQ-PKG-TEST",
            "title": "工程包内置测试（若存在）",
            "tier": "pr",
            "priority": "advisory",
            "verification": {"kind": "package-test", "test_name": "nonexistent"},
          },
        ],
      },
      indent=2,
    )
    + "\n",
    encoding="utf-8",
  )

  # Before build, build-target trace is missing/indeterminate
  pre_trace_proc = runner.invoke(app, ["requirements", "trace", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert pre_trace_proc.exit_code == 3, pre_trace_proc.output
  pre_trace = json.loads(pre_trace_proc.stdout)
  r_build_pre = next(r for r in pre_trace["requirements"] if r["id"] == "REQ-BUILD-BOM")
  assert r_build_pre["freshness"] == "missing"
  assert r_build_pre["effective_status"] == "indeterminate"

  # Verify builds hvac:equipment-bom and extracts PEX
  res_proc = runner.invoke(app, ["requirements", "verify", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert res_proc.exit_code == 0, res_proc.output
  res = json.loads(res_proc.stdout)
  r_build = next(r for r in res["requirements"] if r["id"] == "REQ-BUILD-BOM")
  r_lvs = next(r for r in res["requirements"] if r["id"] == "REQ-PEX-LVS")
  r_len = next(r for r in res["requirements"] if r["id"] == "REQ-PEX-LEN")
  r_pkg = next(r for r in res["requirements"] if r["id"] == "REQ-PKG-TEST")
  assert r_build["effective_status"] == "pass"
  assert r_lvs["effective_status"] == "pass"
  assert r_len["effective_status"] == "pass"
  assert r_len["budget"]["actual"] == pytest.approx(72.0, abs=0.1)
  assert r_pkg["effective_status"] == "indeterminate"  # advisory does not fail mandatory gate
  assert res["status"] == "pass"

  # Edit source after build -> build-target becomes stale on read-only trace
  _set_chiller_capacity(station, 125)
  stale_proc = runner.invoke(app, ["requirements", "trace", "-p", str(station), "--profile", "pr", "--format", "json"])
  assert stale_proc.exit_code == 3, stale_proc.output
  stale_trace = json.loads(stale_proc.stdout)
  r_build_stale = next(r for r in stale_trace["requirements"] if r["id"] == "REQ-BUILD-BOM")
  assert r_build_stale["freshness"] == "stale"
  assert r_build_stale["effective_status"] == "indeterminate"


def test_semantic_diff_detects_budget_direction_and_waivers(tmp_path: Path) -> None:
  base = _copy_hvac(tmp_path, "base")
  head = _copy_hvac(tmp_path, "head")

  head_req_path = head / "src" / "station.requirements.json"
  doc = json.loads(head_req_path.read_text(encoding="utf-8"))
  # Relax <= limit (12 -> 15) and tighten >= limit (4 -> 5)
  doc["budgets"][0]["limit"] = 15.0
  doc["budgets"][1]["limit"] = 5.0
  doc["requirements"][1]["waiver"] = {
    "id": "WVR-TEST",
    "reason": "Temporary allowance",
    "approved_by": "Lead",
  }
  doc["requirements"].append(
    {
      "id": "REQ-HVAC-NEW",
      "title": "新增测试需求",
      "tier": "fast",
      "priority": "advisory",
      "verification": {"kind": "formal-check"},
    }
  )
  head_req_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

  diff_json_res = runner.invoke(
    app,
    ["diff", "-p", str(head), "--base-dir", str(base), "--format", "json"],
  )
  assert diff_json_res.exit_code == 0, diff_json_res.output
  diff = json.loads(diff_json_res.stdout)
  assert diff["has_changes"] is True
  assert len(diff["requirements"]) == 1
  rc = diff["requirements"][0]
  assert rc["added_requirements"] == ["REQ-HVAC-NEW"]
  assert len(rc["waiver_changes"]) == 1
  directions = {b["id"]: b["change"] for b in rc["budget_changes"]}
  assert directions["BUD-LOAD-TEMP"] == "relaxed"
  assert directions["BUD-CHILLER-MIN-TEMP"] == "tightened"

  diff_md_res = runner.invoke(
    app,
    ["diff", "-p", str(head), "--base-dir", str(base), "--format", "markdown"],
  )
  assert diff_md_res.exit_code == 0, diff_md_res.output
  md = diff_md_res.stdout
  assert "### Requirements & Performance Budget Changes" in md
  assert "relaxed" in md and "tightened" in md


def test_ide_sync_hooks_nightly_runner_and_mcp(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)

  # Sync GitHub Actions, Nightly workflow, and Git hooks
  sync_res = runner.invoke(
    app,
    ["ide", "sync", "-p", str(station), "--vscode", "--github-actions", "--nightly", "--git-hooks", "--json"],
  )
  assert sync_res.exit_code == 0, sync_res.output
  written = set(json.loads(sync_res.stdout)["written"])
  assert {
    ".github/workflows/texsys-verify.yml",
    ".github/workflows/texsys-nightly.yml",
    ".githooks/pre-commit",
    ".githooks/pre-push",
  }.issubset(written)

  pre_commit = station / ".githooks" / "pre-commit"
  pre_push = station / ".githooks" / "pre-push"
  assert pre_commit.stat().st_mode & stat.S_IXUSR
  assert pre_push.stat().st_mode & stat.S_IXUSR
  assert "--profile fast" in pre_commit.read_text(encoding="utf-8")
  assert "--profile nightly" not in pre_commit.read_text(encoding="utf-8")
  assert "--profile pr" in pre_push.read_text(encoding="utf-8")

  nightly_yml = (station / ".github" / "workflows" / "texsys-nightly.yml").read_text(encoding="utf-8")
  assert "schedule:" in nightly_yml
  assert "cron:" in nightly_yml
  assert "--profile nightly" in nightly_yml

  # Default sync_ide_configs without nightly/git_hooks preserves existing behavior
  minimal_copy = tmp_path / "minimal"
  shutil.copytree(REPO / "examples" / "minimal", minimal_copy)
  compat = sync_ide_configs(minimal_copy, vscode=True, github_actions=True)
  assert set(compat["written"]) == {".vscode/tasks.json", ".vscode/launch.json", ".github/workflows/texsys-verify.yml"}

  # Runner auto-discovers requirements tasks
  tasks = {t.id: t for t in discover_project_tasks(station)}
  assert {"auto:req:trace", "auto:req:verify:fast", "auto:req:verify:pr", "auto:req:verify:nightly"}.issubset(tasks)

  # MCP exposes texsys_requirements_verify and texsys://project/requirements (via clean stdio process for locked runtime)
  mcp_input = "\n".join(
    [
      json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}),
      json.dumps(
        {
          "jsonrpc": "2.0",
          "id": 2,
          "method": "tools/call",
          "params": {"name": "texsys_requirements_verify", "arguments": {"profile": "fast", "execute": True}},
        }
      ),
      json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}}),
      json.dumps({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "texsys://project/requirements"}}),
      json.dumps({"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": {}}),
    ]
  ) + "\n"
  mcp_proc = subprocess.run(
    [sys.executable, "-B", "-m", "texsys", "mcp", "-p", str(station)],
    input=mcp_input,
    capture_output=True,
    text=True,
    check=False,
    timeout=60,
  )
  assert mcp_proc.returncode == 0, mcp_proc.stderr
  responses = {json.loads(line)["id"]: json.loads(line) for line in mcp_proc.stdout.splitlines() if line.strip()}
  assert "texsys_requirements_verify" in {t["name"] for t in responses[1]["result"]["tools"]}
  assert responses[2]["result"]["isError"] is False
  call_data = json.loads(responses[2]["result"]["content"][0]["text"])
  assert call_data["status"] == "pass"
  assert "texsys://project/requirements" in {r["uri"] for r in responses[3]["result"]["resources"]}
  req_resource = json.loads(responses[4]["result"]["contents"][0]["text"])
  assert req_resource["project"] == "hvac-dynamic-station"

  # Also verify in-process TexsysMcpServer on dependency-free minimal project
  (minimal_copy / "src" / "requirements.json").write_text(
    json.dumps(
      {
        "schema_version": 1,
        "requirements": [
          {
            "id": "REQ-MIN-01",
            "title": "Minimal formal check",
            "tier": "fast",
            "verification": {"kind": "formal-check"},
          }
        ],
      }
    ),
    encoding="utf-8",
  )
  server = TexsysMcpServer(minimal_copy)
  inproc = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 10,
      "method": "tools/call",
      "params": {"name": "texsys_requirements_verify", "arguments": {"profile": "fast", "execute": True}},
    }
  )
  assert inproc is not None and not inproc["result"]["isError"]
  assert json.loads(inproc["result"]["content"][0]["text"])["status"] == "pass"
