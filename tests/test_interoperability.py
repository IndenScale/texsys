"""Tests for ADR-0038 / DDR-0037 cross-IDE and headless interoperability protocols."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET

from typer.testing import CliRunner

from texsys.cli import app
from texsys.diagnostics import (
  EngineeringDiagnostic,
  EntityAnchor,
  RelatedLocation,
  SourceSpan,
  diagnostics_to_sarif,
)
from texsys.lsp.server import TexsysLanguageServer, path_to_uri
from texsys.lsp.transport import JsonRpcTransport
from texsys.mcp_server import TexsysMcpServer, serve_stdio
from texsys.runner import discover_project_tasks, sync_ide_configs, write_junit_xml
from texsys.solver import Assertion, AssertionResult, Solution, TestResult as SolverTestResult

REPO_ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def _copy_minimal(tmp_path: Path) -> Path:
  dest = tmp_path / "minimal-copy"
  shutil.copytree(REPO_ROOT / "examples" / "minimal", dest)
  return dest


def test_diagnostics_to_sarif_preserves_dual_anchors_and_cli_export(tmp_path: Path) -> None:
  sample = [
    EngineeringDiagnostic(
      rule_id="PEX-BUDGET-01",
      tier="tier3",
      severity="error",
      status="fail",
      file="src/system.sdl.json",
      message="Supply header pressure drop 185 kPa exceeds budget 150 kPa",
      source="texsys-pex",
      span=SourceSpan(line=12, column=5, end_line=12, end_column=25, json_pointer="/components/Loop/behavior/dp_max"),
      anchor=EntityAnchor(entity_id="Loop.Pipe-1", object_path="Loop.Pipe-1", prim_path="/World/Piping/Pipe_1"),
      standard_clause="GB 50174-2017 §7.3.1",
      category="hydraulic",
      evidence_ref="build/pex/hvac.pex.json",
      suggested_fix="Increase DN100 supply header to DN125",
      related=(
        RelatedLocation(
          file="src/piping.routing.json",
          span=SourceSpan(line=8, column=3, end_line=8, end_column=20),
          message="Spatial route segment causing excess pressure drop",
        ),
      ),
    )
  ]

  sarif = diagnostics_to_sarif(sample)
  assert sarif["version"] == "2.1.0"
  assert len(sarif["runs"]) == 1
  run = sarif["runs"][0]
  assert run["tool"]["driver"]["name"] == "texsys"
  assert run["tool"]["driver"]["rules"][0]["id"] == "PEX-BUDGET-01"
  assert run["tool"]["driver"]["rules"][0]["properties"]["standard_clause"] == "GB 50174-2017 §7.3.1"

  res = run["results"][0]
  assert res["ruleId"] == "PEX-BUDGET-01"
  assert res["level"] == "error"
  loc = res["locations"][0]
  assert loc["physicalLocation"]["artifactLocation"]["uri"] == "src/system.sdl.json"
  assert loc["physicalLocation"]["region"]["startLine"] == 12
  logical_kinds = {item["kind"]: item["fullyQualifiedName"] for item in loc["logicalLocations"]}
  assert logical_kinds["engineeringEntity"] == "Loop.Pipe-1"
  assert logical_kinds["usdPrim"] == "/World/Piping/Pipe_1"
  assert res["relatedLocations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "src/piping.routing.json"
  assert res["properties"]["suggested_fix"] == "Increase DN100 supply header to DN125"

  # End-to-end CLI export on a real project copy
  proj = _copy_minimal(tmp_path)
  cli_res = runner.invoke(
    app,
    ["diagnostics", "-p", str(proj), "--format", "sarif", "-o", "build/diagnostics.sarif"],
  )
  assert cli_res.exit_code == 0, cli_res.output
  sarif_file = proj / "build" / "diagnostics.sarif"
  assert sarif_file.is_file()
  parsed = json.loads(sarif_file.read_text(encoding="utf-8"))
  assert parsed["version"] == "2.1.0"
  assert parsed["runs"][0]["results"] == []


def test_junit_xml_export(tmp_path: Path) -> None:
  results = (
    SolverTestResult(
      name="cooling-capacity",
      status="pass",
      solution=Solution(status="solved", solver="scipy", model_digest="abc", values={"cop": 4.2}),
      assertions=(
        AssertionResult(
          assertion=Assertion(metric="cop", operator=">=", expected=3.5, description="Minimum COP"),
          actual=4.2,
          status="pass",
        ),
      ),
    ),
    SolverTestResult(
      name="pressure-drop",
      status="fail",
      solution=Solution(status="solved", solver="scipy", model_digest="def", values={"dp_kpa": 180.0}),
      assertions=(
        AssertionResult(
          assertion=Assertion(metric="dp_kpa", operator="<=", expected=150.0, description="Max header drop"),
          actual=180.0,
          status="fail",
        ),
      ),
    ),
  )
  out_file = tmp_path / "reports" / "junit.xml"
  write_junit_xml(out_file, results, suite_name="texsys:hvac")
  assert out_file.is_file()
  tree = ET.parse(out_file)
  root = tree.getroot()
  assert root.tag == "testsuites"
  assert root.attrib["tests"] == "2"
  assert root.attrib["failures"] == "1"
  suite = root.find("testsuite")
  assert suite is not None
  cases = suite.findall("testcase")
  assert len(cases) == 2
  assert cases[0].find("failure") is None
  assert cases[1].find("failure") is not None


def test_ide_sync_and_headless_run_catalog(tmp_path: Path) -> None:
  proj = _copy_minimal(tmp_path)
  (proj / "src" / "aidc.intent.json").write_text(json.dumps({"project_name": "demo"}), encoding="utf-8")
  (proj / "assets" / "scenarios").mkdir(parents=True, exist_ok=True)
  (proj / "assets" / "scenarios" / "load-step.json").write_text(json.dumps({"name": "load-step"}), encoding="utf-8")

  # Sync standard VS Code + GitHub Actions configs
  sync_res = runner.invoke(app, ["ide", "sync", "-p", str(proj), "--vscode", "--github-actions", "--json"])
  assert sync_res.exit_code == 0, sync_res.output
  sync_payload = json.loads(sync_res.output)
  assert ".vscode/tasks.json" in sync_payload["written"]
  assert ".vscode/launch.json" in sync_payload["written"]
  assert ".github/workflows/texsys-verify.yml" in sync_payload["written"]

  # Verify zero-extension VS Code compatibility: tasks use "shell", launch uses "debugpy"
  tasks_json = json.loads((proj / ".vscode" / "tasks.json").read_text(encoding="utf-8"))
  assert tasks_json["version"] == "2.0.0"
  assert all(t["type"] == "shell" for t in tasks_json["tasks"])
  assert any("problemMatcher" in t for t in tasks_json["tasks"])

  launch_json = json.loads((proj / ".vscode" / "launch.json").read_text(encoding="utf-8"))
  assert launch_json["version"] == "0.2.0"
  assert all(c["type"] == "debugpy" and c["module"] == "texsys" for c in launch_json["configurations"])

  # Second sync without --force skips existing files
  second = sync_ide_configs(proj, vscode=True, github_actions=True, force=False)
  assert second["written"] == []
  assert len(second["skipped"]) == 3

  # Task discovery merges tasks.json, launch.json, and auto kernel tasks
  tasks = discover_project_tasks(proj)
  sources = {t.source for t in tasks}
  assert {"tasks.json", "launch.json", "auto"}.issubset(sources)
  sim_task = next(t for t in tasks if t.id == "auto:sim-scipy:assets/scenarios/load-step.json")
  assert sim_task.command == "texsys test --scenario assets/scenarios/load-step.json --backend scipy"

  # Headless CLI execution of canonical check task
  list_res = runner.invoke(app, ["run", "--list", "--json", "-p", str(proj)])
  assert list_res.exit_code == 0, list_res.output
  listed = json.loads(list_res.output)
  assert listed["count"] == len(tasks)

  run_res = runner.invoke(app, ["run", "auto:verify:check", "-p", str(proj), "--json"])
  assert run_res.exit_code == 0, run_res.output
  run_payload = json.loads(run_res.output)
  assert run_payload["status"] == "pass"
  assert run_payload["returncode"] == 0


def test_mcp_server_stdio_tools_and_resources(tmp_path: Path) -> None:
  proj = _copy_minimal(tmp_path)
  server = TexsysMcpServer(proj)

  init_resp = server.handle_message(
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
  )
  assert init_resp is not None
  assert init_resp["result"]["serverInfo"]["name"] == "texsys-mcp"

  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
  assert tools_resp is not None
  tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
  assert {"texsys_project_info", "texsys_diagnostics", "texsys_list_tasks", "texsys_run_task", "texsys_design_inspect"}.issubset(tool_names)

  # Call project info and diagnostics (SARIF)
  info_resp = server.handle_message(
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "texsys_project_info", "arguments": {}}}
  )
  assert info_resp is not None and not info_resp["result"]["isError"]
  info_data = json.loads(info_resp["result"]["content"][0]["text"])
  assert info_data["initialized"] is True

  sarif_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 4,
      "method": "tools/call",
      "params": {"name": "texsys_diagnostics", "arguments": {"format": "sarif"}},
    }
  )
  assert sarif_resp is not None and not sarif_resp["result"]["isError"]
  sarif_data = json.loads(sarif_resp["result"]["content"][0]["text"])
  assert sarif_data["version"] == "2.1.0"

  # Path traversal outside workspace root must be rejected
  escape_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 5,
      "method": "tools/call",
      "params": {"name": "texsys_project_info", "arguments": {"path": ".."}},
    }
  )
  assert escape_resp is not None and escape_resp["result"]["isError"] is True

  # Test resources/list and resources/read
  res_list = server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "resources/list", "params": {}})
  assert res_list is not None
  uris = {r["uri"] for r in res_list["result"]["resources"]}
  assert {"texsys://project/manifest", "texsys://project/diagnostics", "texsys://project/tasks"}.issubset(uris)

  manifest_read = server.handle_message(
    {"jsonrpc": "2.0", "id": 7, "method": "resources/read", "params": {"uri": "texsys://project/manifest"}}
  )
  assert manifest_read is not None
  assert "[project]" in manifest_read["result"]["contents"][0]["text"]

  # Test newline-delimited stdio loop
  in_stream = io.BytesIO(
    (
      json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}) + "\n"
      + json.dumps({"jsonrpc": "2.0", "id": 11, "method": "shutdown"}) + "\n"
    ).encode("utf-8")
  )
  out_stream = io.BytesIO()
  assert serve_stdio(proj, in_stream, out_stream) == 0
  lines = [json.loads(line) for line in out_stream.getvalue().decode("utf-8").splitlines() if line.strip()]
  assert [line["id"] for line in lines] == [10, 11]


def test_lsp_codelens_and_list_tasks_command(tmp_path: Path) -> None:
  proj = _copy_minimal(tmp_path)
  out = io.BytesIO()
  server = TexsysLanguageServer(JsonRpcTransport(io.BytesIO(), out), root=proj, debounce_seconds=0, watch_interval_seconds=0)

  init = server._handle_request("initialize", {"rootUri": path_to_uri(proj)})
  assert init["capabilities"]["codeLensProvider"] == {"resolveProvider": False}
  assert "texsys.listTasks" in init["capabilities"]["executeCommandProvider"]["commands"]

  sdl_uri = path_to_uri(proj / "src" / "system.sdl.json")
  lenses = server._handle_request("textDocument/codeLens", {"textDocument": {"uri": sdl_uri}})
  assert isinstance(lenses, list) and len(lenses) >= 2
  assert any("Formal Check" in lens["command"]["title"] for lens in lenses)

  task_list = server._handle_request("workspace/executeCommand", {"command": "texsys.listTasks"})
  assert task_list["count"] >= 4
  assert any(t["id"] == "auto:verify:sarif" for t in task_list["tasks"])


def test_github_composite_action_exists() -> None:
  action_file = REPO_ROOT / ".github" / "actions" / "texsys-verify" / "action.yml"
  assert action_file.is_file()
  text = action_file.read_text(encoding="utf-8")
  assert 'using: "composite"' in text
  assert "--format sarif" in text
  assert "GITHUB_STEP_SUMMARY" in text
