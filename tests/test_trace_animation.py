"""Tests for unified EngineeringTrace 3-act solver animations and MP4 output."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.project import initialize_project
from texsys_showcase.trace_animation import (
  build_architecture_search_trace,
  build_construction_4d_trace,
  build_detailed_design_trace,
  render_trace_video,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_architecture_search_trace_has_pareto_and_slow_loop_reversal() -> None:
  trace = build_architecture_search_trace(REPO_ROOT)
  assert trace["mode"] == "arch-search"
  assert trace["hud_mode"] == "pareto"
  meta = trace["meta"]
  assert meta["evaluated_candidates"] >= 36
  assert meta["feasible_candidates"] >= 8
  # Real fast-loop vs slow-loop reversal verified against cosim.py ODE solver
  assert meta["slow_loop_small_buffer_status"] == "fail"
  assert meta["slow_loop_small_peak_c"] > 45.0
  assert meta["slow_loop_winner_status"] == "pass"
  assert meta["slow_loop_winner_peak_c"] <= 45.0
  assert len(trace["morph_entities"]) == 5
  assert len(trace["pareto_dataset"]["points"]) == meta["evaluated_candidates"]


def test_detailed_design_trace_resolves_column_and_mep_clashes() -> None:
  trace = build_detailed_design_trace(REPO_ROOT)
  assert trace["mode"] == "detailed-design"
  assert trace["hud_mode"] == "optimizer"
  meta = trace["meta"]
  assert meta["racks_placed"] == 48
  assert meta["cdus_placed"] == 4
  assert meta["initial_column_clashes"] > 0
  assert meta["initial_mep_clashes"] == 2
  assert meta["final_clashes"] == 0
  assert meta["copper_reach_final_pct"] >= meta["copper_reach_initial_pct"]
  assert len(trace["link_entities"]) >= 10
  # Verify U-bend detour pipe raises Z coordinate over time
  cross_pipe = next(p for p in trace["pipe_entities"] if p["id"] == "TCS-CROSS-TIE")
  z_before = max(pt[2] for pt in cross_pipe["waypoints_keyframes"][0]["pts"])
  z_after = max(pt[2] for pt in cross_pipe["waypoints_keyframes"][-1]["pts"])
  assert z_after > z_before + 0.4


def test_construction_4d_trace_covers_wbs_and_cosim(tmp_path: Path) -> None:
  # Exercise synthetic USD campus fixture when running isolated
  ws = tmp_path / "usd_4d_ws"
  initialize_project(ws)
  scenes_dir = ws / "build" / "scenes"
  scenes_dir.mkdir(parents=True, exist_ok=True)
  usda = scenes_dir / "mini-campus.usda"
  stage = Usd.Stage.CreateNew(str(usda))
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  for pp, center, sz in (
    ("/AIDC/EquipmentFoundations/FD1", (10.0, 10.0, -0.2), 2.0),
    ("/AIDC/Structure/Col1", (15.0, 12.0, 2.5), 1.5),
    ("/AIDC/Architecture/Wall1", (20.0, 14.0, 2.0), 3.0),
    ("/AIDC/ITPods/Pod1/Rack1", (25.0, 16.0, 1.2), 1.0),
    ("/AIDC/TCS/Loop1", (30.0, 18.0, 2.8), 0.5),
  ):
    cube = UsdGeom.Cube.Define(stage, Sdf.Path(pp))
    cube.CreateSizeAttr(sz)
    UsdGeom.Xformable(cube.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(*center))
  stage.GetRootLayer().Save()

  trace = build_construction_4d_trace(ws, scene_file="build/scenes/mini-campus.usda")
  assert trace["mode"] == "construction-4d"
  assert trace["hud_mode"] == "gantt4d"
  assert len(trace["gantt_phases"]) == 6
  assert len(trace["construction_batches"]) >= 5
  assert trace["meta"]["cosim_status"] == "pass"
  assert trace["meta"]["cosim_peak_tcs_c"] <= 45.0
  assert len(trace["cosim_dataset"]["times_s"]) >= 10


@pytest.mark.visual
def test_render_trace_video_and_cli_smoke(tmp_path: Path) -> None:
  if not shutil.which("node") or not shutil.which("ffmpeg"):
    pytest.skip("node or ffmpeg executable not available for WebGL trace video smoke test")

  trace = build_architecture_search_trace(REPO_ROOT)
  trace["duration_sec"] = 0.5
  out_mp4 = tmp_path / "act1-smoke.mp4"
  snap_dir = tmp_path / "snaps"
  res = render_trace_video(
    trace,
    out_mp4,
    width=640,
    height=360,
    fps=4,
    snapshot_times=[0.25],
    snapshot_dir=snap_dir,
  )
  assert out_mp4.is_file()
  assert res["bytes"] > 1000
  assert (snap_dir / "snap_1_0.2s.png").is_file() or any(snap_dir.glob("*.png"))

  # Verify CLI --help exposes --mode
  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "scene", "animate", "--help"],
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0
  assert "--mode" in proc.stdout
  assert json.loads(json.dumps(res))["mode"] == "arch-search"
