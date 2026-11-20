"""Tests for unified dual-anchored diagnostics (Tier 1 / Tier 2 / Tier 3)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typer.testing import CliRunner

from texsys.cli import app
from texsys.diagnostics import (
  JsonSourceIndex,
  collect_tier1_diagnostics,
  collect_tier3_diagnostics,
  write_build_diagnostics,
)

runner = CliRunner()


def _init_minimal_project(root: Path) -> Path:
  (root / "src").mkdir(parents=True, exist_ok=True)
  (root / "assets").mkdir(parents=True, exist_ok=True)
  (root / "build").mkdir(parents=True, exist_ok=True)
  (root / "texsys.toml").write_text(
    'schema_version = 1\n\n[project]\nname = "diag-demo"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n',
    encoding="utf-8",
  )
  sdl = {
    "schema_version": 1,
    "root": "Plant",
    "components": {
      "Pump": {
        "ports": {
          "in": {"kind": "chilled_water", "direction": "in"},
          "out": {"kind": "chilled_water", "direction": "out"},
        }
      },
      "Plant": {
        "instances": {
          "p1": {"component": "Pump"},
          "p2": {"component": "Pump"},
        },
        "connections": [
          {"from": "p1.out", "to": "p2.in"},
        ],
      },
    },
  }
  (root / "src" / "system.sdl.json").write_text(
    json.dumps(sdl, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
  )
  return root


def test_json_source_index_resolves_dotted_pointer_and_entity_id() -> None:
  doc = {
    "project": {"name": "hall-407"},
    "aisles": [
      {"id": "CA-01", "kind": "cold", "width_m": 1.1},
      {"id": "HA-01", "kind": "hot", "width_m": 1.4},
    ],
    "racks": [
      {"id": "11-01", "power_kw": 38.5},
    ],
  }
  text = json.dumps(doc, indent=2)
  idx = JsonSourceIndex(text)

  aisle_span = idx.resolve(entity_id="CA-01")
  assert aisle_span is not None
  assert '"CA-01"' in text.splitlines()[aisle_span.line - 1]

  rack_span = idx.resolve(entity_id="11-01")
  assert rack_span is not None
  assert '"11-01"' in text.splitlines()[rack_span.line - 1]

  ptr_span = idx.resolve(json_pointer="/racks/0/power_kw")
  assert ptr_span is not None
  assert "38.5" in text.splitlines()[ptr_span.line - 1]

  dotted_span = idx.resolve(object_path="project.name")
  assert dotted_span is not None
  assert '"name"' in text.splitlines()[dotted_span.line - 1]


def test_tier1_in_memory_override_detects_and_locates_sdl_error(tmp_path: Path) -> None:
  _init_minimal_project(tmp_path)
  assert collect_tier1_diagnostics(tmp_path) == []

  broken_sdl = json.loads((tmp_path / "src" / "system.sdl.json").read_text(encoding="utf-8"))
  broken_sdl["components"]["Plant"]["instances"]["p2"]["component"] = "MissingChiller"
  broken_text = json.dumps(broken_sdl, indent=2, sort_keys=True) + "\n"

  diags = collect_tier1_diagnostics(tmp_path, overrides={"src/system.sdl.json": broken_text})
  assert len(diags) >= 1
  first = diags[0]
  assert first.tier == "tier1"
  assert first.severity == "error"
  assert first.file == "src/system.sdl.json"
  assert first.span is not None
  assert first.span.line > 1
  lsp_diag = first.to_lsp_diagnostic()
  assert lsp_diag["severity"] == 1
  assert lsp_diag["data"]["tier"] == "tier1"


def test_tier3_drc_signoff_projects_dual_anchored_diagnostics_to_ir(tmp_path: Path) -> None:
  _init_minimal_project(tmp_path)
  ir_doc = {
    "project": {"id": "AIDC-HALL-407"},
    "aisles": [
      {"id": "CA-01", "kind": "cold", "width_m": 1.05},
    ],
    "racks": [
      {"id": "11-01", "power_kw": 42.0},
    ],
  }
  ir_text = json.dumps(ir_doc, indent=2) + "\n"
  (tmp_path / "src" / "hall-407.ir.json").write_text(ir_text, encoding="utf-8")

  checks_dir = tmp_path / "build" / "checks"
  checks_dir.mkdir(parents=True, exist_ok=True)
  drc_report = {
    "project_id": "AIDC-HALL-407",
    "rules": [
      {
        "rule_id": "DRC-01",
        "category": "空间净距 (GB 50174)",
        "severity": "MANDATORY",
        "status": "FAIL",
        "summary": "冷通道净宽不足 1.2 m",
        "suggested_fix": "将冷通道 CA-01 宽度调整至 >= 1.2 m",
        "violations": [{"aisle": "CA-01", "width_m": 1.05, "limit_m": 1.2}],
      },
      {
        "rule_id": "DRC-10",
        "category": "USD 三维几何穿模与共面门禁",
        "severity": "MANDATORY",
        "status": "FAIL",
        "summary": "检出 1 处三维穿模",
        "suggested_fix": "调整违例 Prim 间隙 >= 6 mm",
        "violations": [{"type": "CLASH", "prim_a": "/World/Racks/11-01", "prim_b": "/World/Columns/C1"}],
      },
      {
        "rule_id": "DRC-02",
        "category": "结构避障碰撞",
        "severity": "MANDATORY",
        "status": "PASS",
        "summary": "无碰撞",
        "violations": [],
      },
    ],
  }
  (checks_dir / "drc-signoff-report.json").write_text(
    json.dumps(drc_report, ensure_ascii=False, indent=2),
    encoding="utf-8",
  )

  tier3 = collect_tier3_diagnostics(tmp_path)
  assert len(tier3) == 2

  drc01 = next(item for item in tier3 if item.rule_id == "DRC-01")
  assert drc01.tier == "tier3"
  assert drc01.severity == "error"
  assert drc01.file == "src/hall-407.ir.json"
  assert drc01.span is not None
  assert '"CA-01"' in ir_text.splitlines()[drc01.span.line - 1]
  assert drc01.anchor is not None and drc01.anchor.entity_id == "CA-01"
  assert drc01.standard_clause == "GB 50174"
  assert drc01.evidence_ref == "build/checks/drc-signoff-report.json"
  assert drc01.suggested_fix == "将冷通道 CA-01 宽度调整至 >= 1.2 m"

  drc10 = next(item for item in tier3 if item.rule_id == "DRC-10")
  assert drc10.file == "src/hall-407.ir.json"
  assert drc10.anchor is not None
  assert drc10.anchor.prim_path == "/World/Racks/11-01"
  assert drc10.anchor.entity_id == "11-01"
  assert drc10.span is not None
  assert '"11-01"' in ir_text.splitlines()[drc10.span.line - 1]

  # Writing canonical build/diagnostics.json does not cause duplicates when re-collecting.
  written = write_build_diagnostics(tmp_path, tier3)
  assert written.is_file()
  assert len(collect_tier3_diagnostics(tmp_path)) == 2

  # CLI `texsys diagnostics --json` surfaces the same diagnostics and exits 1 on error.
  res = runner.invoke(app, ["diagnostics", "-p", str(tmp_path), "--json"])
  assert res.exit_code == 1
  payload = json.loads(res.stdout)
  assert payload["schema_version"] == 1
  assert payload["count"] == 2
  assert {item["rule_id"] for item in payload["diagnostics"]} == {"DRC-01", "DRC-10"}


def test_tier2_hvac_linter_diagnostics_on_invalid_hvac_json(tmp_path: Path) -> None:
  _init_minimal_project(tmp_path)
  repo_root = Path(__file__).resolve().parents[1]
  linter_pkg = repo_root / "packages" / "hvac-linter"
  (tmp_path / "texsys.toml").write_text(
    'schema_version = 1\n\n[project]\nname = "hvac-diag"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n\n'
    f'[dependencies]\nhvac-linter = {{ path = "{linter_pkg.as_posix()}", version = "0.1.0" }}\n',
    encoding="utf-8",
  )
  # Sync lock so project_packages loads hvac-linter cleanly.
  lock_res = runner.invoke(app, ["lock", "-p", str(tmp_path)])
  assert lock_res.exit_code == 0, lock_res.stdout + lock_res.stderr
  sync_res = runner.invoke(app, ["sync", "-p", str(tmp_path)])
  assert sync_res.exit_code == 0, sync_res.stdout + sync_res.stderr

  (tmp_path / "src" / "hvac.json").write_text("{ invalid json", encoding="utf-8")
  # Run in a fresh subprocess so locked package modules never collide with other pytest modules.
  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "diagnostics", "-p", str(tmp_path), "--tier", "2", "--json"],
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 1, proc.stdout + proc.stderr
  payload = json.loads(proc.stdout)
  assert any(
    item["rule_id"] == "H001" and item["tier"] == "tier2" and item["file"] == "src/hvac.json"
    for item in payload["diagnostics"]
  )
