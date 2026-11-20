"""End-to-end tests for PEX extraction, LVS, schematic merge, simulation, LSP diagnostics, and CAE overlay."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest
from typer.testing import CliRunner

from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.diagnostics import collect_project_diagnostics
from texsys.execution import evaluate_project
from texsys.lsp.server import TexsysLanguageServer, path_to_uri
from texsys.pex import extract_pex
from texsys.pex_overlay import generate_pex_scene_usda
from texsys.project import initialize_project
from texsys.studio.preview import ProjectPreview
from texsys.studio.scene import ScenePreview

ROOT = Path(__file__).resolve().parents[1]
HVAC_EXAMPLE = ROOT / "examples" / "hvac-dynamic-station"


class _MemoryTransport:
  def __init__(self) -> None:
    self.sent: list[dict] = []

  def send_response(self, request_id, result) -> None:
    self.sent.append({"id": request_id, "result": result})

  def send_error(self, request_id, code, message) -> None:
    self.sent.append({"id": request_id, "error": {"code": code, "message": message}})

  def send_notification(self, method, params) -> None:
    self.sent.append({"method": method, "params": params})


def _copy_hvac_project(tmp_path: Path) -> Path:
  dst = tmp_path / "hvac-pex-demo"
  shutil.copytree(
    HVAC_EXAMPLE,
    dst,
    ignore=shutil.ignore_patterns("build", ".pytest_cache", "__pycache__"),
  )
  # Rewrite relative package paths so the copied project resolves packages from repo root
  toml_path = dst / "texsys.toml"
  toml_text = toml_path.read_text(encoding="utf-8")
  toml_text = toml_text.replace("../../packages/", f"{(ROOT / 'packages').as_posix()}/")
  toml_path.write_text(toml_text, encoding="utf-8")
  lock_project(dst)
  return dst


def _write_hvac_routing(project: Path, *, chw_length_override: float | None = None, include_orphan: bool = False, include_open: bool = False, omit_cw: bool = False) -> Path:
  """Write a 3D routing JSON matching hvac-dynamic-station PIPE-CHW-01 & PIPE-CW-01."""
  # Default PIPE-CHW-01: 3 segments totaling 72.0 m (within 75m + 15% nominal budget)
  # When chw_length_override is set (e.g. 160 m), create an oversized detoured path exceeding budget
  x_far = (chw_length_override - 12.0) / 2.0 if chw_length_override else 30.0
  routes: list[dict] = [
    {
      "net_id": "CHW-SUPPLY-MAIN",
      "target": "PIPE-CHW-01",
      "discipline": "hvac",
      "prim_path": "/World/FWS/CHW_Main",
      "diameter_m": 0.065,
      "fittings_k": 1.2,
      "waypoints": [
        [0.0, 0.0, 1.0],
        [x_far, 0.0, 1.0],
        [x_far, 12.0, 1.0],
        [0.0, 12.0, 1.0],
      ],
    }
  ]
  if not omit_cw:
    if include_open:
      routes.append(
        {
          "net_id": "CW-RETURN-MAIN",
          "target": "PIPE-CW-01",
          "discipline": "hvac",
          "prim_path": "/World/FWS/CW_Main",
          "diameter_m": 0.08,
          "segments": [
            {"id": "cw-seg-1", "start": [0.0, 0.0, 2.0], "end": [20.0, 0.0, 2.0]},
            {"id": "cw-seg-2", "start": [25.0, 0.0, 2.0], "end": [45.0, 0.0, 2.0]},  # 5m gap -> open!
          ],
        }
      )
    else:
      routes.append(
        {
          "net_id": "CW-RETURN-MAIN",
          "target": "PIPE-CW-01",
          "discipline": "hvac",
          "prim_path": "/World/FWS/CW_Main",
          "diameter_m": 0.08,
          "fittings_k": 1.0,
          "waypoints": [
            [0.0, 2.0, 2.0],
            [20.0, 2.0, 2.0],
            [20.0, 12.0, 2.0],
            [2.0, 12.0, 2.0],
          ],
        }
      )
  if include_orphan:
    routes.append(
      {
        "net_id": "ORPHAN-PIPE",
        "target": "NON_EXISTENT_PIPE",
        "discipline": "hvac",
        "prim_path": "/World/FWS/Orphan",
        "waypoints": [[0.0, 0.0, 0.0], [10.0, 0.0, 0.0]],
      }
    )

  routing_path = project / "src" / "piping.routing.json"
  routing_path.write_text(
    json.dumps({"schema_version": 1, "discipline": "hvac", "fidelity": "concept", "routes": routes}, indent=2) + "\n",
    encoding="utf-8",
  )
  return routing_path


def test_pex_extract_lvs_and_budget_pass(tmp_path: Path) -> None:
  project = _copy_hvac_project(tmp_path)
  _write_hvac_routing(project)

  res = extract_pex(project)
  assert res.status == "pass"
  assert len(res.artifacts) == 1
  payload = res.payloads[0]
  assert payload["lvs"]["matched"] == ["CHW-SUPPLY-MAIN", "CW-RETURN-MAIN"]
  assert payload["lvs"]["unrouted"] == []
  assert payload["lvs"]["open"] == []
  assert payload["lvs"]["orphan"] == []

  chw = payload["nets"]["CHW-SUPPLY-MAIN"]
  # 30 + 12 + 30 = 72.0 m, 2 x 90 deg bends -> 1.8 + fittings 1.2 = 3.0
  assert chw["lumped"]["length_m"]["value"] == pytest.approx(72.0, abs=1e-4)
  assert chw["lumped"]["bend_count"]["value"] == 2.0
  assert chw["lumped"]["minor_loss_coefficient"]["value"] == pytest.approx(3.0, abs=1e-3)
  assert len(chw["segments"]) == 3
  assert all(s["prim_path"].startswith("/World/FWS/CHW_Main/") for s in chw["segments"])


def test_pex_lvs_errors_and_budget_exceeded_diagnostics(tmp_path: Path) -> None:
  project = _copy_hvac_project(tmp_path)
  _write_hvac_routing(project, chw_length_override=160.0, include_orphan=True, include_open=True)

  res = extract_pex(project)
  assert res.status == "fail"
  diags = collect_project_diagnostics(project, tiers=("tier3",))
  rule_ids = {d.rule_id for d in diags}
  assert "PEX201" in rule_ids  # budget exceeded
  assert "PEX102" in rule_ids  # open route gap
  assert "PEX103" in rule_ids  # orphan route

  budget_diag = next(d for d in diags if d.rule_id == "PEX201")
  assert budget_diag.file == "src/system.sdl.json"
  assert budget_diag.span is not None and budget_diag.span.line > 1
  assert budget_diag.anchor is not None and budget_diag.anchor.prim_path is not None
  assert len(budget_diag.related) == 1
  assert budget_diag.related[0].file == "src/piping.routing.json"


def test_pex_unrouted_lvs_warning(tmp_path: Path) -> None:
  project = _copy_hvac_project(tmp_path)
  _write_hvac_routing(project, omit_cw=True)

  res = extract_pex(project)
  assert res.status == "fail"
  diags = collect_project_diagnostics(project, tiers=("tier3",))
  assert any(d.rule_id == "PEX101" and "PIPE-CW-01" in d.message for d in diags)


def test_pex_post_layout_simulation_overlay_and_lsp(tmp_path: Path) -> None:
  project = _copy_hvac_project(tmp_path)
  # Oversized detoured route: 140m (exceeds 75m budget) -> increases hydraulic resistance & thermal delay
  _write_hvac_routing(project, chw_length_override=140.0)
  extract_pex(project)

  # 1. Pre-Layout vs Post-Layout simulation
  pre = evaluate_project(project, "assets/scenarios/load-step.json", backend="scipy", pex_mode="pre-layout")
  pre_data = json.loads(pre.report.read_text(encoding="utf-8"))
  assert "pex" not in pre_data

  post = evaluate_project(project, "assets/scenarios/load-step.json", backend="scipy", pex_mode="post-layout")
  post_data = json.loads(post.report.read_text(encoding="utf-8"))
  assert post_data["pex"]["mode"] == "post-layout"
  assert len(post_data["pex"]["back_annotations"]) > 0
  # Verify original SDL file was NOT mutated
  sdl_text = (project / "src" / "system.sdl.json").read_text(encoding="utf-8")
  sdl_json = json.loads(sdl_text)
  assert sdl_json["components"]["ChilledPipe"]["behavior"]["parameters"]["length_m"]["value"] == 75

  # 2. Verify CAE field overlay artifact and 3D USDA scene generation
  overlay_path = project / "build" / "overlay" / "latest.overlay.json"
  assert overlay_path.is_file()
  overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
  assert "temperature_c" in overlay["fields"]
  assert "budget_ratio_pct" in overlay["fields"]
  assert "/World/FWS/CHW_Main/Seg_01" in overlay["bindings"]
  assert len(overlay["timestamps_s"]) > 1

  usda_path = generate_pex_scene_usda(project)
  assert usda_path.is_file()
  usda_text = usda_path.read_text(encoding="utf-8")
  assert 'def Mesh "Seg_01"' in usda_text

  # 3. Verify LSP server: publishDiagnostics with relatedInformation + inlayHint + hover
  transport = _MemoryTransport()
  server = TexsysLanguageServer(transport, root=project, debounce_seconds=0, watch_interval_seconds=0)
  init_resp = server._handle_request("initialize", {"rootUri": path_to_uri(project)})
  assert init_resp["capabilities"]["inlayHintProvider"] is True

  sdl_uri = path_to_uri(project / "src" / "system.sdl.json")
  server.refresh_tier3()
  pub_msgs = [m for m in transport.sent if m.get("method") == "textDocument/publishDiagnostics" and m["params"]["uri"] == sdl_uri]
  assert pub_msgs
  last_diags = pub_msgs[-1]["params"]["diagnostics"]
  pex_diags = [d for d in last_diags if d.get("code") == "PEX201"]
  assert pex_diags
  assert "relatedInformation" in pex_diags[0]
  assert pex_diags[0]["relatedInformation"][0]["location"]["uri"].endswith("src/piping.routing.json")

  # Inlay hints on system.sdl.json
  hints = server._handle_request(
    "textDocument/inlayHint",
    {"textDocument": {"uri": sdl_uri}, "range": {"start": {"line": 0, "character": 0}, "end": {"line": 600, "character": 0}}},
  )
  assert len(hints) >= 1
  assert any("PEX:" in h["label"] and "140" in h["label"] for h in hints)

  # Hover on PIPE-CHW-01 or ChilledPipe shows PEX back-annotation summary
  line_idx = next(i for i, line in enumerate(sdl_text.splitlines()) if '"ChilledPipe"' in line)
  col_idx = sdl_text.splitlines()[line_idx].index("ChilledPipe") + 2
  hover = server._handle_request(
    "textDocument/hover",
    {"textDocument": {"uri": sdl_uri}, "position": {"line": line_idx, "character": col_idx}},
  )
  assert hover is not None
  assert "PEX 寄生反注" in hover["contents"]["value"]


def test_pex_electrical_and_optical_extraction(tmp_path: Path) -> None:
  proj = tmp_path / "elec-opt"
  proj.mkdir(parents=True)
  initialize_project(proj)
  sdl = {
    "schema_version": 2,
    "root": "Hall",
    "components": {
      "PowerFeeder": {
        "geometry_budget": {"voltage_drop_pct": {"max": 3.0}, "length_m": {"max": 100.0}},
        "ports": {"in": {"direction": "in", "kind": "power"}, "out": {"direction": "out", "kind": "power"}},
      },
      "FiberTrunk": {
        "geometry_budget": {"optical_loss_db": {"max": 1.0}},
        "ports": {"a": {"direction": "inout", "kind": "optical"}, "b": {"direction": "inout", "kind": "optical"}},
      },
      "Hall": {
        "instances": {
          "FEEDER-01": {"component": "PowerFeeder"},
          "FIBER-01": {"component": "FiberTrunk"},
        },
        "connections": [],
      },
    },
  }
  (proj / "src" / "system.sdl.json").write_text(json.dumps(sdl, indent=2), encoding="utf-8")
  routing = {
    "schema_version": 1,
    "routes": [
      {
        "net_id": "PWR-FEED-01",
        "target": "FEEDER-01",
        "discipline": "electrical",
        "prim_path": "/World/Power/Feeder01",
        "conductor": "copper",
        "area_mm2": 16.0,
        "current_a": 120.0,
        "voltage_v": 400.0,
        "phases": 3,
        "power_factor": 0.9,
        "waypoints": [[0, 0, 3], [60, 0, 3], [60, 60, 3]],  # 120m -> exceeds 100m & >3% drop
      },
      {
        "net_id": "OPT-TRUNK-01",
        "target": "FIBER-01",
        "discipline": "optical",
        "prim_path": "/World/Optical/Trunk01",
        "connectors": 2,
        "splices": 1,
        "waypoints": [[0, 0, 3.5], [40, 0, 3.5]],
      },
    ],
  }
  (proj / "src" / "routes.routing.json").write_text(json.dumps(routing, indent=2), encoding="utf-8")

  res = extract_pex(proj)
  assert res.status == "fail"  # FEEDER-01 exceeds length & voltage drop budget
  by_disc = {p["discipline"]: p for p in res.payloads}
  assert by_disc["electrical"]["nets"]["PWR-FEED-01"]["lumped"]["voltage_drop_pct"]["value"] > 3.0
  assert by_disc["optical"]["nets"]["OPT-TRUNK-01"]["lumped"]["optical_loss_db"]["value"] < 1.0
  assert by_disc["optical"]["status"] == "pass"


def test_pex_cli_and_studio_scene_cae_overlay(tmp_path: Path) -> None:
  project = _copy_hvac_project(tmp_path)
  _write_hvac_routing(project, chw_length_override=140.0)
  runner = CliRunner()

  # 1. CLI: texsys pex extract --scene (returns exit 1 because CHW exceeds budget)
  ext = runner.invoke(app, ["pex", "extract", "-p", str(project), "--scene", "--json"])
  assert ext.exit_code == 1
  ext_json = json.loads(ext.stdout)
  assert ext_json["status"] == "fail"
  assert ext_json["scene"] == "build/scenes/pex-routing.usda"
  assert ext_json["overlay"] == "build/overlay/latest.overlay.json"

  # 2. CLI: texsys pex eval --mode post-layout
  ev = runner.invoke(
    app,
    ["pex", "eval", "-p", str(project), "--scenario", "assets/scenarios/load-step.json", "--mode", "post-layout"],
  )
  assert ev.exit_code == 0, ev.stdout + ev.stderr

  # 3. CLI: texsys pex status --json
  st = runner.invoke(app, ["pex", "status", "-p", str(project), "--json"])
  assert st.exit_code == 0
  st_json = json.loads(st.stdout)
  assert st_json["count"] == 1

  # 4. Studio ScenePreview.read_file returns cae_overlay + diagnostics_by_prim
  build_root = project / "build"
  scene_preview = ScenePreview(project, build_root, previews=ProjectPreview(project, build_root))
  scene_data = scene_preview.read_file("build/scenes/pex-routing.usda")
  assert scene_data["status"] == "ready"
  assert "cae_overlay" in scene_data
  ov = scene_data["cae_overlay"]
  assert "temperature_c" in ov["fields"]
  assert "budget_ratio_pct" in ov["fields"]
  assert "/World/FWS/CHW_Main/Seg_01" in ov["bindings"]
  assert "/World/FWS/CHW_Main/Seg_01" in ov["diagnostics_by_prim"]
  assert any(d["rule_id"] == "PEX201" for d in ov["diagnostics_by_prim"]["/World/FWS/CHW_Main/Seg_01"])
