"""Tests for ADR-0038 / DDR-0037 cross-IDE and headless interoperability protocols."""

from __future__ import annotations

import importlib.util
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


def test_schema_export_and_mcp_ide_sync(tmp_path: Path) -> None:
  out_dir = tmp_path / "schemas"
  res = runner.invoke(app, ["schema", "export", "-o", str(out_dir), "--json"])
  assert res.exit_code == 0, res.output
  payload = json.loads(res.output)
  assert len(payload["written"]) == 10
  for name in (
    "sdl.schema.json",
    "placement.schema.json",
    "routing.schema.json",
    "intent.schema.json",
    "ir.schema.json",
    "requirements.schema.json",
    "signoff-deck.schema.json",
    "fsm.schema.json",
    "control-graph.schema.json",
    "mpc.schema.json",
  ):
    schema_data = json.loads((out_dir / name).read_text(encoding="utf-8"))
    assert schema_data["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema_data["type"] == "object"

  proj = _copy_minimal(tmp_path)
  sync_res = runner.invoke(app, ["ide", "sync", "-p", str(proj), "--vscode", "--mcp", "--json"])
  assert sync_res.exit_code == 0, sync_res.output
  sync_data = json.loads(sync_res.output)
  assert ".vscode/mcp.json" in sync_data["written"]
  mcp_cfg = json.loads((proj / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
  assert mcp_cfg["servers"]["texsys"]["type"] == "stdio"
  assert mcp_cfg["servers"]["texsys"]["args"] == ["mcp", "-p", "${workspaceFolder}"]


def test_scene_inspect_cli_and_mcp_and_containerfile(tmp_path: Path) -> None:
  proj = _copy_minimal(tmp_path)
  scene_path = proj / "build" / "scenes" / "sample.usda"
  scene_path.parent.mkdir(parents=True, exist_ok=True)
  scene_path.write_text(
    """#usda 1.0
(
  upAxis = "Z"
  metersPerUnit = 1.0
)

def Xform "World" {
  def Cube "Rack_A1" {
    double size = 1.0
    custom string texsys:identity = "Hall.Rack_A1"
  }
}
""",
    encoding="utf-8",
  )

  res = runner.invoke(app, ["scene", "inspect", "build/scenes/sample.usda", "-p", str(proj), "--json"])
  assert res.exit_code == 0, res.output
  payload = json.loads(res.output)
  assert payload["status"] == "ready"
  assert len(payload["objects"]) == 1
  assert payload["objects"][0]["prim_path"] == "/World/Rack_A1"
  assert payload["objects"][0]["semantic_ref"] == "Hall.Rack_A1"

  server = TexsysMcpServer(proj)
  mcp_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 99,
      "method": "tools/call",
      "params": {"name": "texsys_scene_inspect", "arguments": {"scene_file": "build/scenes/sample.usda"}},
    }
  )
  assert mcp_resp is not None and not mcp_resp["result"]["isError"]
  mcp_data = json.loads(mcp_resp["result"]["content"][0]["text"])
  assert mcp_data["object_count"] == 1
  assert mcp_data["objects"][0]["prim_path"] == "/World/Rack_A1"

  containerfile = REPO_ROOT / "integrations" / "ci" / "Containerfile"
  assert containerfile.is_file()
  assert 'ENTRYPOINT ["texsys"]' in containerfile.read_text(encoding="utf-8")


def test_semantic_diff_cli_and_mcp(tmp_path: Path) -> None:
  base = tmp_path / "base"
  head = tmp_path / "head"
  shutil.copytree(REPO_ROOT / "examples" / "minimal", base)
  shutil.copytree(REPO_ROOT / "examples" / "minimal", head)

  # Modify SDL, IR, layout, and dependencies in head
  sdl_path = head / "src" / "system.sdl.json"
  sdl = json.loads(sdl_path.read_text(encoding="utf-8"))
  root_name = sdl["root"]
  sdl["components"][root_name]["instances"]["P3"] = {"component": "Pump"}
  sdl_path.write_text(json.dumps(sdl, indent=2), encoding="utf-8")

  (base / "src" / "hall.ir.json").write_text(
    json.dumps({"racks": [{"id": "R1", "power_kw": 40.0}], "cdus": [{"id": "C1"}]}),
    encoding="utf-8",
  )
  (head / "src" / "hall.ir.json").write_text(
    json.dumps({"racks": [{"id": "R1", "power_kw": 60.0}, {"id": "R2", "power_kw": 60.0}], "cdus": [{"id": "C1"}, {"id": "C2"}]}),
    encoding="utf-8",
  )
  (base / "src" / "hall.placement.json").write_text(
    json.dumps({
      "schema_version": 1,
      "component": "Hall",
      "frame": {"reference": "hall", "units": "m", "up_axis": "Z"},
      "placements": {"R1": {"state": "fixed", "position": [1.0, 2.0, 0.0]}},
    }),
    encoding="utf-8",
  )
  (head / "src" / "hall.placement.json").write_text(
    json.dumps({
      "schema_version": 1,
      "component": "Hall",
      "frame": {"reference": "hall", "units": "m", "up_axis": "Z"},
      "placements": {
        "R1": {
          "state": "fixed",
          "position": [3.0, 2.0, 0.0],
          "detached_from": {"generator": "pkg:gen", "files": ["src/system.sdl.json"], "inputs": "abc"},
        }
      },
    }),
    encoding="utf-8",
  )

  res_json = runner.invoke(app, ["diff", "-p", str(head), "--base-dir", str(base), "--format", "json"])
  assert res_json.exit_code == 0, res_json.output
  data = json.loads(res_json.output)
  assert data["has_changes"] is True
  assert any(ic["instance"] == "P3" and ic["change"] == "added" for item in data["sdl"] for ic in item["instance_changes"])
  assert data["ir"][0]["deltas"]["rack_count"] == 1
  assert data["ir"][0]["deltas"]["total_it_power_kw"] == 80.0
  assert data["layouts"][0]["newly_detached"] == ["R1"]

  res_md = runner.invoke(app, ["diff", "-p", str(head), "--base-dir", str(base), "--format", "markdown"])
  assert res_md.exit_code == 0, res_md.output
  assert "## Texsys Semantic Diff" in res_md.output
  assert "newly_detached=R1" in res_md.output


def test_design_index_cli_mcp_and_sidecar_domain_tasks(tmp_path: Path) -> None:
  from texsys.studio.sidecar import DomainService

  proj = _copy_minimal(tmp_path)

  idx_res = runner.invoke(app, ["design", "index", "-p", str(proj), "--json"])
  assert idx_res.exit_code == 0, idx_res.output
  idx_data = json.loads(idx_res.output)
  assert "definitions" in idx_data and len(idx_data["definitions"]) >= 1

  server = TexsysMcpServer(proj)
  mcp_idx = server.handle_message(
    {"jsonrpc": "2.0", "id": 50, "method": "tools/call", "params": {"name": "texsys_design_index", "arguments": {}}}
  )
  assert mcp_idx is not None and not mcp_idx["result"]["isError"]
  assert "definitions" in json.loads(mcp_idx["result"]["content"][0]["text"])

  res_read = server.handle_message(
    {"jsonrpc": "2.0", "id": 51, "method": "resources/read", "params": {"uri": "texsys://project/design-index"}}
  )
  assert res_read is not None and "definitions" in res_read["result"]["contents"][0]["text"]

  # Verify Sidecar exposes single-source-of-truth `domain.tasks`
  service = DomainService()
  try:
    service.dispatch("initialize", {"protocolVersion": 1})
    service.dispatch("workspace.attach", {"contextId": "ctx-1", "root": str(proj)})
    tasks_resp = service.dispatch("domain.tasks", {"contextId": "ctx-1", "query": {}, "body": {}})
    assert tasks_resp["count"] >= 4
    assert any(t["id"] == "auto:verify:sarif" for t in tasks_resp["tasks"])
  finally:
    service.close()


def test_custom_dap_adapter_removed() -> None:
  assert importlib.util.find_spec("texsys.dap_server") is None
  res = runner.invoke(app, ["dap"])
  assert res.exit_code != 0


def test_diagnostics_agent_feedback_actionable_and_cli_format(tmp_path: Path) -> None:
  from texsys.diagnostics import diagnostics_to_agent_feedback

  proj = _copy_minimal(tmp_path)
  sample = [
    EngineeringDiagnostic(
      rule_id="F003",
      tier="tier1",
      severity="error",
      status="fail",
      file="src/system.sdl.json",
      message="Unknown component referenced by instance p3: MissingPump",
      span=SourceSpan(line=10, column=5, end_line=10, end_column=25, json_pointer="/components/Plant/instances/p3"),
      anchor=EntityAnchor(entity_id="Plant.p3", object_path="Plant.p3"),
    ),
    EngineeringDiagnostic(
      rule_id="PEX-BUDGET-01",
      tier="tier3",
      severity="error",
      status="fail",
      file="src/fws-routing.json",
      message="Supply header pressure drop exceeds budget",
      category="hydraulic",
      suggested_fix="Increase DN100 header to DN125",
    ),
    EngineeringDiagnostic(
      rule_id="GB50174-8.1.15",
      tier="tier3",
      severity="warning",
      status="indeterminate",
      file="src/fuel-system.json",
      message="Missing fuel endurance schedule evidence",
    ),
  ]

  feedback = diagnostics_to_agent_feedback(proj, sample)
  assert feedback["verdict"] == "fail"
  assert feedback["is_blocking"] is True
  assert feedback["summary"]["total"] == 3
  assert feedback["summary"]["by_status"]["indeterminate"] == 1

  sdl_item = feedback["items"][0]["actionable"]
  assert sdl_item["edit_target"]["is_structured_sdl"] is True
  assert sdl_item["edit_target"]["json_pointer"] == "/components/Plant/instances/p3"
  sdl_ops = {op["op"] for op in sdl_item["candidate_operations"]}
  assert {"declare-component", "import-component"}.issubset(sdl_ops)

  pex_item = feedback["items"][1]["actionable"]
  assert pex_item["next_verification"] == "texsys_run_task"
  assert any(op["op"] == "adjust-upstream-parameter" for op in pex_item["candidate_operations"])

  indet_item = feedback["items"][2]["actionable"]
  assert any(op["op"] == "provide-missing-evidence" for op in indet_item["candidate_operations"])

  # Indeterminate-only verdict must not be conflated with pass
  indet_only = diagnostics_to_agent_feedback(proj, [sample[2]])
  assert indet_only["verdict"] == "indeterminate"
  assert indet_only["is_blocking"] is True

  # CLI --format agent parity on clean project
  cli_res = runner.invoke(app, ["diagnostics", "-p", str(proj), "--format", "agent"])
  assert cli_res.exit_code == 0, cli_res.output
  cli_data = json.loads(cli_res.output)
  assert cli_data["verdict"] == "pass"
  assert cli_data["is_blocking"] is False


def test_mcp_design_capabilities_and_closed_loop_apply_and_check(tmp_path: Path) -> None:
  proj = _copy_minimal(tmp_path)
  server = TexsysMcpServer(proj)

  # 1. Inspect capabilities via tool and resource
  cap_resp = server.handle_message(
    {"jsonrpc": "2.0", "id": 60, "method": "tools/call", "params": {"name": "texsys_design_capabilities", "arguments": {}}}
  )
  assert cap_resp is not None and not cap_resp["result"]["isError"]
  caps = json.loads(cap_resp["result"]["content"][0]["text"])
  sdl_op_names = {item["op"] for item in caps["sdl_operations"]}
  layout_op_names = {item["op"] for item in caps["layout_operations"]}
  assert {"declare-component", "add-instance", "add-connection", "remove-connection"}.issubset(sdl_op_names)
  assert {"place", "unplace", "detach"}.issubset(layout_op_names)
  assert any(s["source"] == "system.sdl.json" and s["kind"] == "sdl" for s in caps["editable_sources"])
  assert caps["revision"].startswith("sha256:")

  res_cap = server.handle_message(
    {"jsonrpc": "2.0", "id": 61, "method": "resources/read", "params": {"uri": "texsys://project/edit-capabilities"}}
  )
  assert res_cap is not None and "sdl_operations" in res_cap["result"]["contents"][0]["text"]

  # 2. Invalid semantic operation must fail without modifying disk
  before_text = (proj / "src" / "system.sdl.json").read_text(encoding="utf-8")
  bad_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 62,
      "method": "tools/call",
      "params": {
        "name": "texsys_design_apply_and_check",
        "arguments": {
          "source": "system.sdl.json",
          "operations": [{"op": "add-instance", "id": "p_bad", "component": "NoSuchPump"}],
          "tiers": ["tier1"],
        },
      },
    }
  )
  assert bad_resp is not None and not bad_resp["result"]["isError"]
  bad_data = json.loads(bad_resp["result"]["content"][0]["text"])
  assert bad_data["status"] == "fail"
  assert bad_data["applied"] is False
  assert len(bad_data["plan_diagnostics"]) >= 1
  assert (proj / "src" / "system.sdl.json").read_text(encoding="utf-8") == before_text

  # 3. Valid dry_run previews diff without writing disk
  dry_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 63,
      "method": "tools/call",
      "params": {
        "name": "texsys_design_apply_and_check",
        "arguments": {
          "source": "system.sdl.json",
          "operations": [{"op": "add-instance", "id": "p3", "component": "Pump"}],
          "dry_run": True,
          "tiers": ["tier1"],
        },
      },
    }
  )
  assert dry_resp is not None and not dry_resp["result"]["isError"]
  dry_data = json.loads(dry_resp["result"]["content"][0]["text"])
  assert dry_data["status"] == "pass"
  assert dry_data["applied"] is False
  assert dry_data["dry_run"] is True
  assert "p3" in dry_data["diff"]
  assert (proj / "src" / "system.sdl.json").read_text(encoding="utf-8") == before_text

  # 4. Valid apply writes atomically and returns agent_feedback + diagnostic_delta
  ok_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 64,
      "method": "tools/call",
      "params": {
        "name": "texsys_design_apply_and_check",
        "arguments": {
          "source": "system.sdl.json",
          "operations": [{"op": "add-instance", "id": "p3", "component": "Pump"}],
          "tiers": ["tier1"],
        },
      },
    }
  )
  assert ok_resp is not None and not ok_resp["result"]["isError"]
  ok_data = json.loads(ok_resp["result"]["content"][0]["text"])
  assert ok_data["status"] == "pass"
  assert ok_data["applied"] is True
  assert ok_data["diagnostic_delta"]["introduced_count"] == 0
  assert ok_data["agent_feedback"]["verdict"] == "pass"
  updated_sdl = json.loads((proj / "src" / "system.sdl.json").read_text(encoding="utf-8"))
  assert "p3" in updated_sdl["components"][updated_sdl["root"]]["instances"]

  # 5. MCP texsys_diagnostics with format="agent"
  agent_diag_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 65,
      "method": "tools/call",
      "params": {"name": "texsys_diagnostics", "arguments": {"format": "agent", "tiers": ["tier1"]}},
    }
  )
  assert agent_diag_resp is not None and not agent_diag_resp["result"]["isError"]
  agent_diag = json.loads(agent_diag_resp["result"]["content"][0]["text"])
  assert agent_diag["verdict"] == "pass"
  assert agent_diag["summary"]["total"] == 0



