"""Tests for headless 3D diagnostic rendering, SVG/PNG/MP4 output, CLI, and MCP vision channel."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.mcp_server import TexsysMcpServer
from texsys.project import initialize_project
from texsys.visual_diagnostics import (
  build_diagnostic_scene,
  classify_usd_prim,
  render_cinematic_video,
  render_diagnostic_svg,
  render_diagnostic_view,
  render_replay_video,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _stage_t01(tmp_path: Path) -> Path:
  from benchmarks.harbor.validate_tasks import stage_local_workspace

  return stage_local_workspace(
    REPO_ROOT / "benchmarks" / "harbor" / "tasks" / "t01-s1-brownfield-bvh-clearance",
    tmp_path,
  )


def test_visual_diagnostics_derived_design_svg_and_delta(tmp_path: Path) -> None:
  ws = _stage_t01(tmp_path / "base")
  base_scene = build_diagnostic_scene(ws, fresh=True)
  assert base_scene["verdict"] == "FAIL"
  assert base_scene["kpis"]["hard_clashes"] >= 1
  assert any(m["kind"] == "clash_pair" for m in base_scene["markers"])

  svg_text = render_diagnostic_svg(base_scene, view="composite", theme="light")
  assert "<svg" in svg_text
  assert "GRC-BVH-3D-CLASH" in svg_text

  # Apply oracle fix and verify delta HUD + PASS state
  solve_sh = REPO_ROOT / "benchmarks" / "harbor" / "tasks" / "t01-s1-brownfield-bvh-clearance" / "solution" / "solve.sh"
  subprocess.run(
    ["bash", str(solve_sh)],
    cwd=ws,
    env={"HARBOR_WORKSPACE_DIR": str(ws), "HARBOR_PYTHON_BIN": sys.executable, "PATH": "/usr/bin:/bin"},
    check=True,
  )
  after_res = render_diagnostic_view(
    ws,
    output_path=tmp_path / "after.svg",
    view="composite",
    theme="dark",
    fmt="svg",
    compare_before=base_scene,
    fresh=True,
    step_label="Step 1/1: Fixed",
  )
  assert after_res["verdict"] == "PASS"
  assert after_res["kpis"]["violations"] == 0
  after_svg = (tmp_path / "after.svg").read_text(encoding="utf-8")
  assert "FAIL -&gt; PASS" in after_svg or "FAIL -> PASS" in after_svg


def test_visual_diagnostics_usd_scene_with_cae_diagnostics(tmp_path: Path) -> None:
  proj = tmp_path / "usd-proj"
  initialize_project(proj)
  usd_path = proj / "build" / "hall.usda"
  usd_path.parent.mkdir(parents=True, exist_ok=True)
  stage = Usd.Stage.CreateNew(str(usd_path))
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  wall = UsdGeom.Cube.Define(stage, "/Hall/Wall")
  wall.GetPrim().CreateAttribute("texsys:discipline", Sdf.ValueTypeNames.String).Set("architecture")
  rack = UsdGeom.Cube.Define(stage, "/Hall/Rack01")
  rack.AddTranslateOp().Set(Gf.Vec3d(5.0, 0.0, 0.0))
  rack.GetPrim().CreateAttribute("texsys:discipline", Sdf.ValueTypeNames.String).Set("equipment")
  stage.Save()

  scene = build_diagnostic_scene(proj, scene_file="build/hall.usda")
  assert scene["source_kind"] == "usd-scene"
  assert scene["kpis"]["objects"] == 2
  assert any(o["ghost"] is True for o in scene["objects"])
  svg = render_diagnostic_svg(scene, view="iso", theme="light")
  assert "<svg" in svg


@pytest.mark.visual
def test_visual_diagnostics_png_and_replay_and_mcp(tmp_path: Path) -> None:
  if not shutil.which("node"):
    pytest.skip("Node.js unavailable")
  ws = _stage_t01(tmp_path / "ws_parent")
  png_out = tmp_path / "out.png"
  res = render_diagnostic_view(ws, output_path=png_out, view="composite", theme="light", fmt="png", fresh=True)
  assert png_out.is_file() and png_out.stat().st_size > 10_000
  assert res["verdict"] == "FAIL"

  # Compile MP4 replay if ffmpeg exists
  if shutil.which("ffmpeg"):
    frames = tmp_path / "frames"
    frames.mkdir()
    shutil.copy2(png_out, frames / "step_00.png")
    shutil.copy2(png_out, frames / "step_01.png")
    mp4_res = render_replay_video(frames, tmp_path / "replay.mp4", fps=2.0)
    assert Path(mp4_res["output_path"]).stat().st_size > 1000

  # Verify MCP multimodal tool returns text + image blocks
  server = TexsysMcpServer(ws.parent)
  resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 9,
    "method": "tools/call",
    "params": {
      "name": "texsys_render_diagnostic_view",
      "arguments": {"path": ws.name, "view": "iso", "format": "png", "include_image": True},
    },
  })
  assert resp is not None
  content = resp["result"]["content"]
  assert resp["result"]["isError"] is False
  assert content[0]["type"] == "text"
  assert content[1]["type"] == "image"
  assert content[1]["mimeType"] == "image/png"
  raw = base64.b64decode(content[1]["data"])
  assert raw[:8] == b"\x89PNG\r\n\x1a\n"
  summary = json.loads(content[0]["text"])
  assert summary["verdict"] == "FAIL"


def test_cli_scene_render_svg(tmp_path: Path) -> None:
  ws = _stage_t01(tmp_path / "cli_ws")
  svg_out = tmp_path / "cli.svg"
  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "scene", "render", str(ws), "--format", "svg", "--output", str(svg_out), "--json"],
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0, proc.stderr
  payload = json.loads(proc.stdout)
  assert payload["format"] == "svg"
  assert svg_out.is_file()


def test_classify_usd_prim_seven_layers() -> None:
  cases = [
    ("/AIDC/Architecture/Wall", 0, "site_arch", True),
    ("/AIDC/EquipmentFoundations/FD1", 1, "structure", True),
    ("/AIDC/ITPods/Pod01/Rack01", 2, "equipment", False),
    ("/AIDC/TCS/IT01/SupplyManifold", 3, "cooling_liquid", False),
    ("/AIDC/AirDistribution/CRAC01", 4, "hvac_air", False),
    ("/AIDC/PowerRoutes/A/Busway01", 5, "power_electrical", False),
    ("/AIDC/FireSystems/Pods/Sprinkler01", 6, "fire_telecom_fuel", False),
    ("/AIDC/Telecom/Tray01", 6, "fire_telecom_fuel", False),
  ]
  for prim_path, expected_order, expected_id, expected_ghost in cases:
    classified = classify_usd_prim(prim_path)
    assert classified["layer_order"] == expected_order, prim_path
    assert classified["layer_id"] == expected_id, prim_path
    assert classified["ghost"] is expected_ghost, prim_path


@pytest.mark.visual
def test_render_showcase_views_and_cinematic_video(tmp_path: Path) -> None:
  if not shutil.which("node"):
    pytest.skip("node executable not available for headless WebGL render test")

  ws = tmp_path / "aidc_showcase_ws"
  initialize_project(ws)
  scenes_dir = ws / "build" / "scenes"
  scenes_dir.mkdir(parents=True, exist_ok=True)
  usda = scenes_dir / "test-aidc.usda"

  stage = Usd.Stage.CreateNew(str(usda))
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  for prim_path, center, size in (
    ("/AIDC/Architecture/Wall", (0.0, -3.0, 1.5), 2.0),
    ("/AIDC/TCS/Pipe01", (1.5, 1.0, 1.0), 0.6),
    ("/AIDC/PowerRoutes/A/Bus01", (-1.5, 1.0, 2.0), 0.6),
  ):
    cube = UsdGeom.Cube.Define(stage, Sdf.Path(prim_path))
    cube.CreateSizeAttr(size)
    xform = UsdGeom.Xformable(cube.GetPrim())
    xform.AddTranslateOp().Set(Gf.Vec3d(*center))
  stage.GetRootLayer().Save()

  out_hero = tmp_path / "showcase-hero.png"
  res_hero = render_diagnostic_view(
    ws,
    output_path=out_hero,
    fmt="png",
    style="showcase",
    view="hero",
    scene_file="build/scenes/test-aidc.usda",
    judge_mode="none",
    width=640,
    height=360,
  )
  assert out_hero.is_file() and out_hero.stat().st_size > 1000
  assert res_hero["style"] == "showcase"
  assert res_hero["view"] == "hero"

  out_corridor = tmp_path / "showcase-corridor.png"
  res_corridor = render_diagnostic_view(
    ws,
    output_path=out_corridor,
    fmt="png",
    style="showcase",
    view="corridor",
    scene_file="build/scenes/test-aidc.usda",
    judge_mode="none",
    width=640,
    height=360,
  )
  assert out_corridor.is_file() and out_corridor.stat().st_size > 1000
  assert res_corridor["view"] == "corridor"

  if shutil.which("ffmpeg"):
    out_mp4 = tmp_path / "showcase.mp4"
    vid = render_cinematic_video(
      ws,
      out_mp4,
      scene_file="build/scenes/test-aidc.usda",
      style="showcase",
      view="hero",
      duration_sec=0.5,
      fps=4,
      width=640,
      height=360,
      judge_mode="none",
    )
    assert out_mp4.is_file()
    assert vid["bytes"] > 1000
    assert vid["frames"] >= 2
