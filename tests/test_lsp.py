"""End-to-end tests for `texsys lsp` (LSP 3.17 server over stdio)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

from texsys.lsp.server import path_to_uri
from texsys.lsp.transport import JsonRpcTransport


def _make_project(root: Path) -> Path:
  (root / "src").mkdir(parents=True, exist_ok=True)
  (root / "assets").mkdir(parents=True, exist_ok=True)
  (root / "build" / "checks").mkdir(parents=True, exist_ok=True)
  (root / "texsys.toml").write_text(
    'schema_version = 1\n\n[project]\nname = "lsp-demo"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n',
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
  ir = {
    "project": {"id": "HALL-407"},
    "aisles": [{"id": "CA-01", "kind": "cold", "width_m": 1.0}],
    "racks": [{"id": "11-01", "power_kw": 35.0}],
  }
  (root / "src" / "hall.ir.json").write_text(json.dumps(ir, indent=2) + "\n", encoding="utf-8")
  drc = {
    "project_id": "HALL-407",
    "rules": [
      {
        "rule_id": "DRC-01",
        "category": "空间净距 (GB 50174)",
        "severity": "MANDATORY",
        "status": "FAIL",
        "summary": "冷通道宽度 1.0 m < 1.2 m",
        "suggested_fix": "加宽冷通道 CA-01 至 1.2 m 以上",
        "violations": [{"aisle": "CA-01", "width_m": 1.0}],
      }
    ],
  }
  (root / "build" / "checks" / "drc-signoff-report.json").write_text(
    json.dumps(drc, ensure_ascii=False, indent=2),
    encoding="utf-8",
  )
  return root


class _LspClientHarness:
  def __init__(self, root: Path) -> None:
    self.proc = subprocess.Popen(
      [sys.executable, "-m", "texsys", "lsp", "--path", str(root)],
      stdin=subprocess.PIPE,
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
    )
    assert self.proc.stdin is not None and self.proc.stdout is not None
    self.transport = JsonRpcTransport(self.proc.stdout, self.proc.stdin)
    self._next_id = 1
    self.notifications: list[dict[str, Any]] = []

  def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
    req_id = self._next_id
    self._next_id += 1
    self.transport.write_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
    while True:
      msg = self.transport.read_message()
      assert msg is not None, "LSP server closed stdout unexpectedly"
      if msg.get("id") == req_id:
        assert "error" not in msg, f"LSP error: {msg['error']}"
        return msg.get("result")
      self.notifications.append(msg)

  def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
    self.transport.write_message({"jsonrpc": "2.0", "method": method, "params": params or {}})

  def wait_for_diagnostics(self, uri: str, predicate, timeout: float = 5.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
      for note in list(self.notifications):
        if note.get("method") == "textDocument/publishDiagnostics":
          params = note.get("params") or {}
          if params.get("uri") == uri and predicate(params.get("diagnostics", [])):
            self.notifications.remove(note)
            return params["diagnostics"]
      # Read next incoming message via a small non-blocking-friendly request ping if needed
      msg = self.transport.read_message()
      if msg is None:
        break
      self.notifications.append(msg)
    raise AssertionError(f"Timed out waiting for diagnostics on {uri}; seen={self.notifications!r}")

  def close(self) -> None:
    try:
      self.request("shutdown")
      self.notify("exit")
      self.proc.wait(timeout=3)
    finally:
      if self.proc.poll() is None:
        self.proc.kill()


def test_texsys_lsp_tiered_diagnostics_and_language_features(tmp_path: Path) -> None:
  _make_project(tmp_path)
  sdl_path = tmp_path / "src" / "system.sdl.json"
  ir_path = tmp_path / "src" / "hall.ir.json"
  sdl_uri = path_to_uri(sdl_path)
  ir_uri = path_to_uri(ir_path)

  client = _LspClientHarness(tmp_path)
  try:
    init = client.request("initialize", {"rootUri": path_to_uri(tmp_path), "capabilities": {}})
    assert init["serverInfo"]["name"] == "texsys-lsp"
    assert init["capabilities"]["hoverProvider"] is True
    assert init["capabilities"]["definitionProvider"] is True
    assert init["capabilities"]["codeActionProvider"]

    client.notify("initialized", {})

    # 1. Tier 3 DRC diagnostic is pushed automatically on workspace initialization!
    ir_diags = client.wait_for_diagnostics(
      ir_uri,
      lambda items: any(item.get("code") == "DRC-01" for item in items),
    )
    drc_item = next(item for item in ir_diags if item.get("code") == "DRC-01")
    assert drc_item["severity"] == 1
    assert drc_item["data"]["tier"] == "tier3"
    assert drc_item["data"]["entity_id"] == "CA-01"

    # 2. Hover on IR entity shows metadata + active DRC diagnostic!
    ir_text = ir_path.read_text(encoding="utf-8")
    ca_line = next(i for i, ln in enumerate(ir_text.splitlines()) if '"CA-01"' in ln)
    ca_col = ir_text.splitlines()[ca_line].index("CA-01") + 1
    ir_hover = client.request(
      "textDocument/hover",
      {"textDocument": {"uri": ir_uri}, "position": {"line": ca_line, "character": ca_col}},
    )
    assert ir_hover is not None
    assert "CA-01" in ir_hover["contents"]["value"]
    assert "DRC-01" in ir_hover["contents"]["value"]

    # 3. Code Action surfaces DRC suggested_fix!
    actions = client.request(
      "textDocument/codeAction",
      {
        "textDocument": {"uri": ir_uri},
        "range": drc_item["range"],
        "context": {"diagnostics": [drc_item]},
      },
    )
    assert any("DRC-01" in act["title"] and "1.2 m" in act["title"] for act in actions)

    # 4. Open SDL, test Hover, Go-to-Definition, DocumentSymbol, Completion!
    sdl_text = sdl_path.read_text(encoding="utf-8")
    client.notify(
      "textDocument/didOpen",
      {"textDocument": {"uri": sdl_uri, "languageId": "json", "version": 1, "text": sdl_text}},
    )
    client.wait_for_diagnostics(sdl_uri, lambda items: items == [])

    # Hover on "Pump" component
    pump_ref_line = next(i for i, ln in enumerate(sdl_text.splitlines()) if '"component": "Pump"' in ln)
    pump_ref_col = sdl_text.splitlines()[pump_ref_line].index('"Pump"') + 2
    sdl_hover = client.request(
      "textDocument/hover",
      {"textDocument": {"uri": sdl_uri}, "position": {"line": pump_ref_line, "character": pump_ref_col}},
    )
    assert sdl_hover is not None
    assert "SDL Component `Pump`" in sdl_hover["contents"]["value"]

    # Go-to-Definition from "component": "Pump" -> components.Pump
    defn = client.request(
      "textDocument/definition",
      {"textDocument": {"uri": sdl_uri}, "position": {"line": pump_ref_line, "character": pump_ref_col}},
    )
    assert defn is not None
    assert defn["uri"] == sdl_uri
    pump_def_line = next(i for i, ln in enumerate(sdl_text.splitlines()) if '"Pump": {' in ln)
    assert defn["range"]["start"]["line"] == pump_def_line

    # DocumentSymbol lists Plant and Pump
    symbols = client.request("textDocument/documentSymbol", {"textDocument": {"uri": sdl_uri}})
    assert {sym["name"] for sym in symbols} == {"Plant", "Pump"}

    # Completion on "component": "
    comp_col = sdl_text.splitlines()[pump_ref_line].index('"Pump"') + 1
    completion = client.request(
      "textDocument/completion",
      {"textDocument": {"uri": sdl_uri}, "position": {"line": pump_ref_line, "character": comp_col}},
    )
    assert any(item["label"] == "Pump" for item in completion["items"])

    # 5. Live Tier 1 diagnostic on didChange (broken component ref) + clears on fix!
    broken_text = sdl_text.replace('"component": "Pump"', '"component": "GhostPump"', 1)
    client.notify(
      "textDocument/didChange",
      {
        "textDocument": {"uri": sdl_uri, "version": 2},
        "contentChanges": [{"text": broken_text}],
      },
    )
    broken_diags = client.wait_for_diagnostics(sdl_uri, lambda items: len(items) > 0)
    assert any(item["data"]["tier"] == "tier1" for item in broken_diags)

    client.notify(
      "textDocument/didChange",
      {
        "textDocument": {"uri": sdl_uri, "version": 3},
        "contentChanges": [{"text": sdl_text}],
      },
    )
    client.wait_for_diagnostics(sdl_uri, lambda items: items == [])

    # 6. Formatting canonicalizes non-canonical SDL JSON
    ugly_text = json.dumps(json.loads(sdl_text))
    client.notify(
      "textDocument/didChange",
      {"textDocument": {"uri": sdl_uri, "version": 4}, "contentChanges": [{"text": ugly_text}]},
    )
    edits = client.request("textDocument/formatting", {"textDocument": {"uri": sdl_uri}, "options": {}})
    assert len(edits) == 1
    assert edits[0]["newText"] == sdl_text
  finally:
    client.close()
