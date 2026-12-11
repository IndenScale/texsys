"""Offline-safe tests for satellite-grounded xAI Colossus 2 OSINT 3-act digital twin."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from texsys_showcase.satellite_twin import (
  COLOSSUS2_BRAND_TAG,
  build_colossus2_act1_search_trace,
  build_colossus2_act2_cutaway_trace,
  build_colossus2_act3_construction_trace,
  fetch_colossus2_orthophoto,
)
from texsys_showcase.trace_animation import render_trace_video

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_fetch_colossus2_orthophoto_offline_returns_none(tmp_path: Path) -> None:
  missing = tmp_path / "missing_ortho.png"
  assert fetch_colossus2_orthophoto(missing, offline=True) is None


def test_colossus2_act1_offline_trace_and_slow_loop_contrast(tmp_path: Path) -> None:
  trace = build_colossus2_act1_search_trace(REPO_ROOT, ortho_path=tmp_path / "none.png", offline=True)
  assert trace["mode"] == "colossus2-act1"
  assert trace["hud_mode"] == "pareto"
  assert trace["brand_tag"] == COLOSSUS2_BRAND_TAG
  assert trace["ground_texture"] is None
  meta = trace["meta"]
  assert meta["evaluated_candidates"] == 24
  assert meta["slow_loop_small_buffer_status"] == "fail"
  assert meta["slow_loop_small_peak_c"] > 45.0
  assert meta["slow_loop_winner_status"] == "pass"
  assert meta["slow_loop_winner_peak_c"] <= 45.0
  assert meta["solar_turbines_count"] == 6
  assert meta["cat_gensets_count"] == 8
  arr_ids = {a["id"]: len(a["instances"]) for a in trace["instanced_arrays"]}
  assert arr_ids["C2-CHILLERS-FINAL"] == 112
  assert arr_ids["C2-MEGAPACKS-FINAL"] == 68
  assert arr_ids["C2-TURBINES-FINAL"] == 6
  assert arr_ids["C2-GENSETS-FINAL"] == 8


def test_colossus2_act2_cutaway_and_ubend_detour(tmp_path: Path) -> None:
  trace = build_colossus2_act2_cutaway_trace(REPO_ROOT, ortho_path=tmp_path / "none.png", offline=True)
  assert trace["mode"] == "colossus2-act2"
  assert trace["hud_mode"] == "optimizer"
  assert len(trace["roof_cutaways"]) == 1
  meta = trace["meta"]
  assert meta["racks_placed"] == 64
  assert meta["cdus_placed"] == 6
  assert meta["initial_column_clashes"] > 0
  assert meta["initial_mep_clashes"] == 2
  assert meta["final_clashes"] == 0
  assert meta["crah_count"] >= 12
  expected_pdk = {
    "supermicro_h100_rack",
    "supermicro_h200_rack",
    "supermicro_b200_rack",
    "nvl72_rack",
    "switch_rack",
    "cdu",
  }
  assert expected_pdk.issubset(set(meta["pdk_modules_used"]))
  seen_morph_pdk = {m.get("pdk_kind") for m in trace["morph_entities"]}
  assert expected_pdk.issubset(seen_morph_pdk)

  # Enforce strict 90-degree orthogonality across every pipe/busway segment (no diagonal spiderwebs)
  for pipe in trace["pipe_entities"]:
    for kf in pipe["waypoints_keyframes"]:
      pts = kf["pts"]
      for a, b in zip(pts, pts[1:]):
        axes_changed = sum(1 for k in range(3) if abs(a[k] - b[k]) > 1e-4)
        assert axes_changed <= 1, f"Diagonal segment in {pipe['id']}: {a} -> {b}"

  trunk = next(p for p in trace["pipe_entities"] if p["id"] == "C2-TCS-TRUNK-MAIN")
  z_lo = max(pt[2] for pt in trunk["waypoints_keyframes"][0]["pts"])
  z_hi = max(pt[2] for pt in trunk["waypoints_keyframes"][-1]["pts"])
  assert z_hi > z_lo + 1.0


@pytest.mark.visual
def test_colossus2_act3_construction_and_smoke_render(tmp_path: Path) -> None:
  trace = build_colossus2_act3_construction_trace(REPO_ROOT, ortho_path=tmp_path / "none.png", offline=True)
  assert trace["mode"] == "colossus2-act3"
  assert trace["hud_mode"] == "gantt4d"
  assert len(trace["gantt_phases"]) == 6
  meta = trace["meta"]
  assert meta["chillers_count"] == 112
  assert meta["megapacks_count"] == 68
  assert meta["cooling_cells_count"] == 72
  assert meta["plinths_count"] == 48
  assert meta["solar_turbines_count"] == 6
  assert meta["cat_gensets_count"] == 8
  assert meta["crah_count"] >= 12
  assert meta["demolition_batches_count"] >= 4
  assert meta["cosim_status"] == "pass"
  assert meta["cosim_peak_tcs_c"] <= 45.0

  static_ids = {b["id"] for b in trace["static_boxes"]}
  assert {"HALL-WALL-W", "HALL-WALL-E", "HALL-WALL-S", "HALL-WALL-N"}.issubset(static_ids)
  demo_batches = [b for b in trace["construction_batches"] if b.get("action") == "demolish"]
  demo_inst = [a for a in trace["instanced_arrays"] if a.get("action") == "demolish"]
  assert len(demo_batches) >= 3
  assert len(demo_inst) >= 2

  if not shutil.which("node") or not shutil.which("ffmpeg"):
    pytest.skip("node or ffmpeg executable not available for WebGL smoke render")
  trace["duration_sec"] = 0.5
  out_mp4 = tmp_path / "colossus2-smoke.mp4"
  res = render_trace_video(trace, out_mp4, width=640, height=360, fps=4)
  assert out_mp4.is_file()
  assert res["bytes"] > 1000
