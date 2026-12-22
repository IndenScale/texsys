"""End-to-end tests for Agent-first PDK catalog, Novel PDK scaffolding, guarded spec authoring, and derived BOM."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from texsys.dependencies import lock_project
from texsys.mcp_server import TexsysMcpServer

REPO_ROOT = Path(__file__).resolve().parents[1]


def _call_tool(server: TexsysMcpServer, name: str, arguments: dict) -> dict:
  resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {"name": name, "arguments": arguments},
  })
  assert resp is not None and "result" in resp, f"Unexpected RPC response: {resp}"
  result = resp["result"]
  payload = json.loads(result["content"][0]["text"])
  return {"isError": result.get("isError", False), "data": payload}


def _copy_s2_standalone(tmp_path: Path) -> Path:
  proj = tmp_path / "standalone-10mw"
  shutil.copytree(REPO_ROOT / "examples/aidc-judge-benchmarks/s2-10mw-liquid-superpod", proj)
  toml_text = (proj / "texsys.toml").read_text(encoding="utf-8")
  toml_text = toml_text.replace("../../../packages/", f"{REPO_ROOT / 'packages'}/")
  (proj / "texsys.toml").write_text(toml_text, encoding="utf-8")
  lock_project(proj)
  return proj


def test_mcp_pdk_catalog_scaffold_inspect_and_spec_write_loop(tmp_path: Path) -> None:
  proj = _copy_s2_standalone(tmp_path)
  server = TexsysMcpServer(tmp_path)

  # 1. Verify all new MCP tools are registered
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
  for expected in (
    "texsys_pdk_catalog",
    "texsys_pdk_scaffold",
    "texsys_pdk_inspect",
    "texsys_package_add",
    "texsys_spec_read",
    "texsys_spec_write",
  ):
    assert expected in tool_names

  # 2. Discover Registry PDK families via MCP
  cat = _call_tool(server, "texsys_pdk_catalog", {"path": "standalone-10mw", "query": "vertiv"})
  assert not cat["isError"]
  assert cat["data"]["count"] >= 1
  assert any(m["slug"] == "vertiv-liebert-xdu1350-cdu" for m in cat["data"]["modules"])

  # 3. Scaffold a Novel 2 MW CDU PDK module via MCP & evaluate its Liberty table
  scaf = _call_tool(
    server,
    "texsys_pdk_scaffold",
    {
      "path": "standalone-10mw",
      "spec": {
        "slug": "novel-hypercool-cdu-2000kw",
        "name": "Novel HyperCool 2000 kW 液-液 CDU",
        "category": "cdu",
        "vendor": "NovelThermal",
        "dimensions_mm": [1000, 1300, 2150],
        "mass_kg": 820.0,
        "rated_capacity_kw": 2000.0,
        "nominal_approach_k": 3.2,
        "nominal_pump_kw": 15.0,
        "nominal_ext_dp_kpa": 270.0,
      },
    },
  )
  assert not scaf["isError"]
  assert scaf["data"]["validated"] is True
  assert scaf["data"]["views"]["liberty"] is True
  assert scaf["data"]["views"]["lef"] is True

  insp = _call_tool(
    server,
    "texsys_pdk_inspect",
    {
      "path": "standalone-10mw",
      "module_ref": scaf["data"]["relative_dir"],
      "evaluate_inputs": {"load_fraction": 0.8, "fws_supply_c": 26.0},
    },
  )
  assert not insp["isError"]
  assert insp["data"]["liberty_evaluation"]["status"] == "calibrated-reference"
  assert insp["data"]["liberty_evaluation"]["outputs"]["max_cooling_kw"]["value"] >= 1900.0

  # 4. Write enterprise cost-quota & tight rule-profile via guarded MCP spec writer
  quota = _call_tool(
    server,
    "texsys_spec_write",
    {
      "path": "standalone-10mw",
      "file": "src/enterprise.cost-quota.json",
      "kind": "cost-quota",
      "content": {
        "schema_version": 1,
        "kind": "aidc-cost-quota-profile",
        "currency": "CNY",
        "electricity_price_per_kwh": 0.72,
        "unit_prices": {"cdu_per_kw": 1100.0},
      },
    },
  )
  assert not quota["isError"]
  assert quota["data"]["validation"]["validated"] is True

  # Invalid cost quota (negative price) must be rejected without writing
  bad_quota = _call_tool(
    server,
    "texsys_spec_write",
    {
      "path": "standalone-10mw",
      "file": "src/bad.cost-quota.json",
      "kind": "cost-quota",
      "content": {"schema_version": 1, "unit_prices": {"cdu_per_kw": -100.0}},
    },
  )
  assert bad_quota["isError"] is True
  assert not (proj / "src/bad.cost-quota.json").exists()

  # Tighten max_tcs_supply_c to 30.0 (below current 33.0) -> must FAIL hard gate!
  rule_tight = _call_tool(
    server,
    "texsys_spec_write",
    {
      "path": "standalone-10mw",
      "file": "src/enterprise.rule-profile.json",
      "kind": "rule-profile",
      "content": {
        "schema_version": 1,
        "kind": "rule-profile",
        "thresholds": {
          "max_tcs_supply_c": {"value": 30.0, "direction": "max", "severity": "MANDATORY"},
        },
      },
    },
  )
  assert not rule_tight["isError"]

  # 5. Bind Novel CDU into derived-design.json (using portable pdk_refs) via texsys_spec_read / write
  read_dd = _call_tool(server, "texsys_spec_read", {"path": "standalone-10mw", "file": "src/derived-design.json"})
  assert not read_dd["isError"]
  dd_doc = read_dd["data"]["content"]
  dd_doc["pdk_refs"]["cdu"] = scaf["data"]["relative_dir"]
  from texsys.locked_assets import project_module_digest
  ref = dd_doc["pdk_refs"]["cdu"]
  with (proj / "texsys.toml").open("a") as manifest:
    manifest.write(f'\n[project.pdk_sources]\n"{Path(ref).name}" = "{project_module_digest(proj, ref)}"\n')
  lock_project(proj)
  write_dd = _call_tool(
    server,
    "texsys_spec_write",
    {
      "path": "standalone-10mw",
      "file": "src/derived-design.json",
      "kind": "derived-design",
      "content": dd_doc,
      "expected_digest": read_dd["data"]["digest"],
    },
  )
  assert not write_dd["isError"]

  # 6. Run judge -> must FAIL because tcs_supply_c (33.0) > enterprise limit (30.0)
  j_fail = _call_tool(
    server,
    "texsys_judge",
    {
      "path": "standalone-10mw",
      "mode": "full",
      "pdk_overlay": "pdk-overlays",
      "cost_quota": "src/enterprise.cost-quota.json",
      "rule_profile": "src/enterprise.rule-profile.json",
      "climate_profile": "cold-dry",
    },
  )
  assert not j_fail["isError"]
  assert j_fail["data"]["verdict"] == "fail"
  assert any(v["rule"] == "RULE-PROFILE-MAX_TCS_SUPPLY_C" for v in j_fail["data"]["violations"])

  # 7. Repair tcs_supply_c to 29.0 using sensitivity guidance & re-run judge -> PASS + derived_bom!
  dd_doc["site_conditions"]["tcs_supply_c"] = 29.0
  write_fix = _call_tool(
    server,
    "texsys_spec_write",
    {
      "path": "standalone-10mw",
      "file": "src/derived-design.json",
      "kind": "derived-design",
      "content": dd_doc,
      "expected_digest": write_dd["data"]["new_digest"],
    },
  )
  assert not write_fix["isError"]

  j_pass = _call_tool(
    server,
    "texsys_judge",
    {
      "path": "standalone-10mw",
      "mode": "full",
      "pdk_overlay": "pdk-overlays",
      "cost_quota": "src/enterprise.cost-quota.json",
      "rule_profile": "src/enterprise.rule-profile.json",
      "climate_profile": "cold-dry",
    },
  )
  assert not j_pass["isError"]
  assert j_pass["data"]["verdict"] == "pass"
  assert j_pass["data"]["score_100"] > 60.0
  bom = j_pass["data"]["derived_bom"]
  assert len(bom) >= 8
  cdu_line = next(item for item in bom if item["category"] == "cdu_unit")
  assert cdu_line["pdk_slug"] == "novel-hypercool-cdu-2000kw"
  assert cdu_line["pdk_source"] == "novel_overlay"
  assert cdu_line["rated_power_kw"] == 2000.0
