"""End-to-end tests for ADR-0041 Sign-Off Deck packaging, attestation, verification, and ECN diff."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from cli_process import ProjectCliRunner
from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.mcp_server import TexsysMcpServer
from texsys.runner import discover_project_tasks
from texsys.schemas import all_schemas
from texsys.signoff import (
  SignoffGateError,
  attest_signoff_deck,
  diff_signoff_decks,
  generate_signoff_keypair,
  load_signoff_decks,
  pack_signoff_deck,
  verify_signoff_deck,
)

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


def _write_station_deck_spec(
  root: Path,
  *,
  expected_chief_fp: str | None = None,
  allow_assumed: bool = True,
) -> Path:
  spec = {
    "$schema": "https://indenscale.github.io/texsys/schemas/signoff-deck.schema.json",
    "schema_version": 1,
    "deck_id": "cold-station-pr-signoff",
    "title": "冷站动态验证与同源交付签核卷宗",
    "milestone": "preliminary-greybox",
    "commitment_level": "engineering",
    "scope": {
      "summary": "覆盖冷站设备 BOM、系统原理图、负荷阶跃热力动态求解及性能预算门禁。",
      "boundaries": {"system": "ColdStation", "nominal_load_kw": 80.0},
      "operating_corners": ["load-step-40-to-80kw"],
      "exclusions": ["施工安装与现场水压试验记录"],
      "approved_open_items": ["冷却塔实测风扇特性曲线待厂家定标后替换"],
    },
    "disciplines": {
      "hvac": {
        "name": "暖通空调",
        "current_stage": "hvac:preliminary",
        "lead_role": "hvac-lead",
        "required_artifacts": [
          "build/drawings/sheets/system.svg",
          "build/drawings/schematics/system.json",
        ],
        "open_items": ["板换污垢系数按第 8 年工况复核"],
      },
      "controls": {
        "name": "自控与联锁",
        "current_stage": "controls:preliminary",
        "lead_role": "controls-lead",
        "required_artifacts": [
          "build/drawings/topology/system.json",
        ],
        "open_items": [],
      },
    },
    "principals": [
      {"role": "hvac-lead", "title": "暖通专业负责人", "discipline": "hvac", "required": True},
      {
        "role": "chief-engineer",
        "title": "项目总工程师",
        "required": True,
        **({"expected_key_fingerprint": expected_chief_fp} if expected_chief_fp else {}),
      },
    ],
    "verification_plan": {
      "formal_check": True,
      "build_targets": ["hvac:equipment-bom", "system-schematic", "system-topology", "drawing-system"],
      "engineering_adapters": ["hvac:capacity-change"],
      "requirements_profile": "pr",
      "scenarios": [{"scenario": "assets/scenarios/load-step.json", "backend": "scipy"}],
      "rule_reports": [],
    },
    "interface_bindings": [
      {
        "contract": "hvac:topology-control-points",
        "provider_discipline": "hvac",
        "consumer_discipline": "controls",
        "artifact": "build/drawings/topology/system.json",
        "description": "冷站设备与测点拓扑接口快照",
      }
    ],
    "deliverables": [],
    "policy": {
      "require_clean_git": False,
      "allow_assumed_parameters": allow_assumed,
    },
  }
  dest = root / "src" / "signoff.deck.json"
  dest.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  return dest


def test_schema_init_list_and_task_discovery(tmp_path: Path) -> None:
  assert "signoff-deck.schema.json" in all_schemas()
  station = _copy_hvac(tmp_path)

  init_res = runner.invoke(
    app,
    ["signoff", "init", "-p", str(station), "--deck", "hvac-init-test", "--milestone", "concept", "--json"],
  )
  assert init_res.exit_code == 0, init_res.output
  decks = load_signoff_decks(station)
  assert len(decks) == 1
  assert decks[0]["deck_id"] == "hvac-init-test"
  assert "hvac:capacity-change" in decks[0]["verification_plan"]["engineering_adapters"]

  tasks = discover_project_tasks(station)
  assert any(t.id == "auto:signoff:pack" and t.badge == "SEAL" for t in tasks)

  # Reject runtime fields injected into declarative spec
  bad_spec = json.loads((station / "src" / "signoff.deck.json").read_text(encoding="utf-8"))
  bad_spec["deck_digest"] = "sha256:" + ("0" * 64)
  (station / "src" / "signoff.deck.json").write_text(json.dumps(bad_spec), encoding="utf-8")
  with pytest.raises(Exception, match="declarative"):
    load_signoff_decks(station)


def test_end_to_end_pack_sanitization_ed25519_attestation_and_offline_verify(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)
  keys_dir = tmp_path / "keys"
  chief_key = generate_signoff_keypair(keys_dir, name="chief")
  wrong_key = generate_signoff_keypair(keys_dir, name="impostor")

  _write_station_deck_spec(station, expected_chief_fp=chief_key["key_fingerprint"])

  # Pack full Sign-Off Deck + deterministic .tar.gz archive via CLI
  pack_res = runner.invoke(
    app,
    ["signoff", "pack", "-p", str(station), "--archive", "--json"],
  )
  assert pack_res.exit_code == 0, pack_res.output
  packed = json.loads(pack_res.stdout)
  assert packed["status"] == "pass"
  assert packed["release_state"] == "sealed"

  bundle_dir = Path(packed["bundle_path"])
  archive_file = Path(packed["archive_path"])
  assert bundle_dir.is_dir()
  assert archive_file.is_file()

  deck_json = json.loads((bundle_dir / "deck.json").read_text(encoding="utf-8"))
  original_digest = deck_json["deck_digest"]

  # 1. Verify all 6 dimensions are populated & toolchain has ZERO host absolute paths
  assert deck_json["baseline"]["epistemic_census"]["total_tagged_parameters"] > 0
  assert deck_json["scope"]["operating_corners"] == ["load-step-40-to-80kw"]
  assert {d["id"] for d in deck_json["disciplines"]} == {"controls", "hvac"}
  assert deck_json["interface_bindings"][0]["status"] == "pass"
  assert len(deck_json["tooling_and_rules"]["packages"]) >= 4
  assert deck_json["verification_and_reports"]["engineering_checks"][0]["status"] == "pass"
  assert deck_json["verification_and_reports"]["requirements_trace"]["status"] == "pass"

  prov = json.loads((bundle_dir / "provenance" / "toolchain.json").read_text(encoding="utf-8"))
  assert len(prov["toolchain_sources"]) > 10
  for src_entry in prov["toolchain_sources"]:
    assert not src_entry["path"].startswith("/"), f"Leaked absolute path: {src_entry}"
    assert "Users/" not in src_entry["path"]

  for deliv in deck_json["deliverables"]:
    assert ".stage-" not in deliv["path"]

  # 2. Requiring attestations before signing -> exit code 3 (indeterminate)
  ver_unattested = runner.invoke(
    app,
    ["signoff", "verify", str(archive_file), "--require-attestations", "--json"],
  )
  assert ver_unattested.exit_code == 3, ver_unattested.output

  # 3. Signing chief-engineer with wrong key must be rejected!
  bad_attest = runner.invoke(
    app,
    [
      "signoff",
      "attest",
      str(archive_file),
      "--role",
      "chief-engineer",
      "--principal",
      "Zhang Zong",
      "--key",
      wrong_key["private_key"],
    ],
  )
  assert bad_attest.exit_code == 2

  # 4. Attest archive directly: hvac-lead (statement) + chief-engineer (Ed25519 key)
  att1 = attest_signoff_deck(
    archive_file,
    role="hvac-lead",
    principal="Li Gong",
    organization="Design Institute",
    discipline="hvac",
    comment="暖通原理图与负荷阶跃预算复核通过",
  )
  assert att1["verification_level"] == "declared-statement"
  assert att1["deck_digest"] == original_digest

  att2_res = runner.invoke(
    app,
    [
      "signoff",
      "attest",
      str(archive_file),
      "--role",
      "chief-engineer",
      "--principal",
      "Zhang Zong",
      "--qualification-id",
      "REG-MEP-2026-0081",
      "--key",
      chief_key["private_key"],
      "--comment",
      "同意作为初设灰盒基线签发",
      "--json",
    ],
  )
  assert att2_res.exit_code == 0, att2_res.output
  att2 = json.loads(att2_res.stdout)
  assert att2["verification_level"] == "cryptographic-signature"
  assert att2["deck_digest"] == original_digest  # Detached signature NEVER mutates deck_digest!

  # 5. Copy archive & bundle outside workspace, then delete original project workspace completely to prove 100% offline verification!
  svg_copy = tmp_path / "external-system.svg"
  offline_archive = tmp_path / "archived-release.txdeck.tar.gz"
  offline_bundle = tmp_path / "unpacked-release.txdeck"
  shutil.copyfile(station / "build" / "drawings" / "sheets" / "system.svg", svg_copy)
  shutil.copyfile(archive_file, offline_archive)
  shutil.copytree(bundle_dir, offline_bundle)
  shutil.rmtree(station)

  ver_offline = runner.invoke(
    app,
    [
      "signoff",
      "verify",
      str(offline_archive),
      "--require-attestations",
      "--artifact",
      str(svg_copy),
      "--json",
    ],
  )
  assert ver_offline.exit_code == 0, ver_offline.output
  ver_payload = json.loads(ver_offline.stdout)
  assert ver_payload["valid"] is True
  assert ver_payload["artifact_match"]["matched"] is True
  assert len(ver_payload["attestations"]) == 2

  # --require-crypto must return 3 because hvac-lead used declared-statement instead of Ed25519 key
  ver_crypto = verify_signoff_deck(offline_archive, require_attestations=True, require_crypto=True)
  assert ver_crypto["status"] == "indeterminate"

  # 6. Tampering with external SVG copy must fail reverse deliverable verification (exit code 1)
  svg_copy.write_text(svg_copy.read_text(encoding="utf-8") + "\n<!-- hand edited -->\n", encoding="utf-8")
  ver_tampered_art = runner.invoke(
    app,
    ["signoff", "verify", str(offline_archive), "--artifact", str(svg_copy)],
  )
  assert ver_tampered_art.exit_code == 1

  # 7. Tampering with a file inside unpacked bundle must fail verification!
  target_bundled = offline_bundle / "deliverables" / "build" / "drawings" / "sheets" / "system.svg"
  target_bundled.write_text(target_bundled.read_text(encoding="utf-8") + " ", encoding="utf-8")
  tamper_check = verify_signoff_deck(offline_bundle)
  assert tamper_check["status"] == "fail"
  assert any(i["code"] == "E_FILE_TAMPERED" for i in tamper_check["issues"])


def test_gate_blocking_waiver_recovery_manifest_only_and_ecn_diff(tmp_path: Path) -> None:
  station = _copy_hvac(tmp_path)
  _write_station_deck_spec(station)

  # Pack baseline v1 (120 kW chiller -> passes)
  v1_dir = tmp_path / "decks" / "v1.txdeck"
  v1 = pack_signoff_deck(station, output=v1_dir, mode="manifest-only")
  assert v1["status"] == "pass"
  assert verify_signoff_deck(v1_dir)["status"] == "pass"

  # Degrade chiller capacity 120 -> 60 kW -> gate fails!
  _set_chiller_capacity(station, 60.0)
  with pytest.raises(SignoffGateError) as exc_info:
    pack_signoff_deck(station, output=tmp_path / "decks" / "blocked.txdeck")
  assert exc_info.value.status == "fail"

  # Diagnostic draft allowed explicitly, but verify reports indeterminate (W_DIAGNOSTIC_DRAFT)
  draft_dir = tmp_path / "decks" / "draft.txdeck"
  draft = pack_signoff_deck(station, output=draft_dir, allow_draft=True, mode="manifest-only")
  assert draft["release_state"] == "diagnostic-draft"
  assert verify_signoff_deck(draft_dir)["status"] == "indeterminate"

  # Upgrade chiller capacity to 150 kW and tighten temperature budget 12.0 -> 11.5 degC (ECO v2)
  _set_chiller_capacity(station, 150.0)
  req_path = station / "src" / "station.requirements.json"
  req_doc = json.loads(req_path.read_text(encoding="utf-8"))
  req_doc["budgets"][0]["limit"] = 11.5
  req_path.write_text(json.dumps(req_doc, indent=2) + "\n", encoding="utf-8")
  v2_dir = tmp_path / "decks" / "v2.txdeck"
  v2 = pack_signoff_deck(station, output=v2_dir, mode="manifest-only")
  assert v2["status"] == "pass"

  # Compare v1 vs v2 via signoff diff
  diff_res = runner.invoke(app, ["signoff", "diff", str(v1_dir), str(v2_dir), "--format", "markdown"])
  assert diff_res.exit_code == 0, diff_res.output
  assert "src/system.sdl.json" in diff_res.stdout
  assert "REQ-HVAC-002" in diff_res.stdout

  diff_json = diff_signoff_decks(v1_dir, v2_dir)
  assert diff_json["identical_digest"] is False
  assert any(m["path"] == "src/system.sdl.json" for m in diff_json["inputs_delta"]["modified"])
  assert any(b["requirement_id"] == "REQ-HVAC-002" for b in diff_json["budget_deltas"])
  assert len(diff_json["deliverables_delta"]["modified"]) >= 1

  # Verify MCP tools exposure (within MCP workspace boundary)
  mcp = TexsysMcpServer(tmp_path)
  tools_resp = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
  tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
  assert {"texsys_signoff_pack", "texsys_signoff_verify"}.issubset(tool_names)
  ver_mcp = mcp.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 2,
      "method": "tools/call",
      "params": {"name": "texsys_signoff_verify", "arguments": {"deck_path": "decks/v2.txdeck"}},
    }
  )
  assert ver_mcp["result"]["isError"] is False, ver_mcp
  assert json.loads(ver_mcp["result"]["content"][0]["text"])["valid"] is True


def test_parse_rule_report_supports_ocp_domain_rc_and_rejects_unknown_shapes(tmp_path: Path) -> None:
  from texsys.signoff import _parse_rule_report

  (tmp_path / "build" / "checks").mkdir(parents=True)

  # 1. OCP compliance report with a failing finding must report fail (never 0-rule pass)
  (tmp_path / "build" / "checks" / "ocp-fail.json").write_text(
    json.dumps({
      "schema_version": 1,
      "standard_package": "ocp-standards",
      "status": "fail",
      "findings": [
        {"rule_id": "OCP-LC-CDU-001", "spec": "OCP ACS", "status": "fail", "message": "Installed CDUs < N+1"}
      ],
    }),
    encoding="utf-8",
  )
  ocp_parsed = _parse_rule_report(tmp_path, "build/checks/ocp-fail.json")
  assert ocp_parsed["status"] == "fail"
  assert ocp_parsed["summary"]["failed"] == 1

  # 2. domain-rc aidc-safety-study with dict checks + violation -> fail
  (tmp_path / "build" / "checks" / "aidc-fail.json").write_text(
    json.dumps({
      "schema_version": 1,
      "kind": "aidc-safety-study",
      "domain": "multi",
      "status": "fail",
      "checks": {"electrical_arc_dc": {"BUSWAY": {"tau_ms": 4000.0}}},
      "violations": [{"rule": "EEO-DCINT-002", "domain": "EEO-RC", "target": "BUSWAY", "message": "4000 ms > 10 ms"}],
      "unresolved": [],
    }),
    encoding="utf-8",
  )
  aidc_parsed = _parse_rule_report(tmp_path, "build/checks/aidc-fail.json")
  assert aidc_parsed["status"] == "fail"
  assert aidc_parsed["summary"]["failed"] == 1

  # 3. domain-rc eeo-interconnect-study with unresolved item -> indeterminate
  (tmp_path / "build" / "checks" / "eeo-ind.json").write_text(
    json.dumps({
      "schema_version": 1,
      "kind": "eeo-interconnect-study",
      "domain": "eeo",
      "status": "indeterminate",
      "violations": [],
      "unresolved": [{"reason": "uncalibrated-copper-profile", "target": "up-1", "message": "Missing AWG 30"}],
    }),
    encoding="utf-8",
  )
  eeo_parsed = _parse_rule_report(tmp_path, "build/checks/eeo-ind.json")
  assert eeo_parsed["status"] == "indeterminate"
  assert eeo_parsed["summary"]["indeterminate"] == 1

  # 4. Unrecognized JSON report shape must return error (never silent pass!)
  (tmp_path / "build" / "checks" / "alien.json").write_text(
    json.dumps({"unexpected": [1, 2, 3], "status": "pass"}),
    encoding="utf-8",
  )
  alien_parsed = _parse_rule_report(tmp_path, "build/checks/alien.json")
  assert alien_parsed["status"] == "error"

  # 5. Malformed non-dict entries inside violations/findings must yield error
  (tmp_path / "build" / "checks" / "malformed-item.json").write_text(
    json.dumps({
      "schema_version": 1,
      "kind": "aidc-safety-study",
      "domain": "multi",
      "status": "fail",
      "checks": {"electrical_arc_dc": {"BUS-1": {"tau_ms": 1.0}}},
      "violations": [None],
      "unresolved": [],
    }),
    encoding="utf-8",
  )
  malformed_parsed = _parse_rule_report(tmp_path, "build/checks/malformed-item.json")
  assert malformed_parsed["status"] == "error"

  # 6. Empty study report claiming status="pass" must downgrade to indeterminate
  (tmp_path / "build" / "checks" / "empty-pass.json").write_text(
    json.dumps({
      "schema_version": 1,
      "kind": "aidc-safety-study",
      "domain": "multi",
      "status": "pass",
      "checks": {},
      "violations": [],
      "unresolved": [],
    }),
    encoding="utf-8",
  )
  empty_parsed = _parse_rule_report(tmp_path, "build/checks/empty-pass.json")
  assert empty_parsed["status"] == "indeterminate"

  # 7. Advisory-severity rule with status="error" must propagate as error
  (tmp_path / "build" / "checks" / "advisory-err.json").write_text(
    json.dumps({
      "schema_version": 1,
      "rules": [{"id": "ADV-1", "severity": "advisory", "status": "error"}],
    }),
    encoding="utf-8",
  )
  adv_err_parsed = _parse_rule_report(tmp_path, "build/checks/advisory-err.json")
  assert adv_err_parsed["status"] == "error"
