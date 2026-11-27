"""Tests for 3D BVH spatial collision engine, rotated OBB SAT, cylinder pipes, SweptPolygon, and USD extraction."""

from __future__ import annotations

import math
from pathlib import Path
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.spatial_bvh import (
  BvhIndex,
  CylinderSegmentPrimitive,
  ObbPrimitive,
  SweptPolygonPrimitive,
  extract_usd_primitives,
  primitive_signed_distance,
)


def test_rotated_obb_sat_collision_and_separation():
  angle = math.radians(45.0)
  c, s = math.cos(angle), math.sin(angle)
  axes_45 = ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))

  box_a = ObbPrimitive("BOX-A", "rack", center=(0.0, 0.0, 1.0), half_extents=(1.0, 0.5, 1.0), axes_3x3=axes_45)
  # Box B placed along rotated diagonal corner -> overlaps A
  box_b = ObbPrimitive("BOX-B", "rack", center=(1.1, 1.1, 1.0), half_extents=(0.4, 0.4, 1.0))
  dist_hit, _ = primitive_signed_distance(box_a, box_b)
  assert dist_hit < 0.0

  # Move Box B further away -> separated even though AABBs might be close
  box_c = ObbPrimitive("BOX-C", "rack", center=(2.2, 2.2, 1.0), half_extents=(0.4, 0.4, 1.0))
  dist_sep, _ = primitive_signed_distance(box_a, box_c)
  assert dist_sep > 0.1


def test_cylinder_and_swept_polygon_collisions():
  pipe_1 = CylinderSegmentPrimitive("P1", "pipe", p0=(0.0, 0.0, 3.0), p1=(10.0, 0.0, 3.0), radius_m=0.15)
  # Diagonal pipe crossing P1 at z=3.1 (sum of radii = 0.25 > distance 0.10 -> 150 mm clash)
  pipe_2 = CylinderSegmentPrimitive("P2", "pipe", p0=(5.0, -2.0, 3.1), p1=(5.0, 2.0, 3.1), radius_m=0.10)
  signed, _ = primitive_signed_distance(pipe_1, pipe_2)
  assert signed < -0.14

  # SweptPolygon door swing colliding with column OBB
  swing = SweptPolygonPrimitive(
    "DOOR-SWING",
    "service-envelope",
    polygon_2d_pts=((1.0, 1.0), (2.2, 1.0), (2.2, 2.2), (1.0, 2.2)),
    z_min=0.0,
    z_max=2.2,
  )
  col = ObbPrimitive("COL-1", "column", center=(2.0, 2.0, 2.0), half_extents=(0.3, 0.3, 2.0))
  bvh = BvhIndex([swing, col])
  hits = bvh.query_collisions(min_clearance_m=0.0)
  assert len(hits) == 1
  assert hits[0]["kind"] == "CLASH"


def test_usd_cylinder_and_cube_extraction_catches_pipe_clash(tmp_path: Path):
  usd_path = tmp_path / "scene_clash.usda"
  stage = Usd.Stage.CreateNew(str(usd_path))
  world = UsdGeom.Xform.Define(stage, "/World")
  stage.SetDefaultPrim(world.GetPrim())

  # Concrete column cube at (5, 0, 2), size 0.6 x 0.6 x 4.0
  col_xf = UsdGeom.Cube.Define(stage, "/World/COL_01")
  col_xf.CreateSizeAttr(1.0)
  col_xf.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set("COL-01")
  col_xf.GetPrim().CreateAttribute("texsys:category", Sdf.ValueTypeNames.String, custom=True).Set("column")
  xf_col = UsdGeom.Xformable(col_xf.GetPrim())
  xf_col.AddTranslateOp().Set(Gf.Vec3d(5.0, 0.0, 2.0))
  xf_col.AddScaleOp().Set(Gf.Vec3d(0.6, 0.6, 4.0))

  # Horizontal cylinder pipe along X axis passing straight through COL-01 at z=3.0
  pipe_cyl = UsdGeom.Cylinder.Define(stage, "/World/PIPE_01")
  pipe_cyl.CreateAxisAttr("X")
  pipe_cyl.CreateRadiusAttr(0.12)
  pipe_cyl.CreateHeightAttr(8.0)
  pipe_cyl.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set("PIPE-01")
  pipe_cyl.GetPrim().CreateAttribute("texsys:category", Sdf.ValueTypeNames.String, custom=True).Set("pipe")
  UsdGeom.Xformable(pipe_cyl.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(5.0, 0.0, 3.0))

  stage.Save()

  prims = extract_usd_primitives(usd_path)
  assert len(prims) == 2
  assert any(isinstance(p, CylinderSegmentPrimitive) and p.prim_id == "PIPE-01" for p in prims)
  hits = BvhIndex(prims).query_collisions(min_clearance_m=0.0)
  assert len(hits) == 1
  assert hits[0]["kind"] == "CLASH"
  assert hits[0]["penetration_mm"] > 400.0


def test_bvh_2500_primitives_performance_benchmark():
  prims = []
  # 2000 racks spaced on grid + 500 overhead pipes well separated
  for i in range(2000):
    ix = i % 50
    iy = i // 50
    prims.append(
      ObbPrimitive(
        f"RK-{i:04d}",
        "rack",
        center=(ix * 1.2 + 0.5, iy * 2.5 + 0.6, 1.25),
        half_extents=(0.3, 0.6, 1.25),
      )
    )
  for j in range(500):
    prims.append(
      CylinderSegmentPrimitive(
        f"PIPE-{j:04d}",
        "pipe",
        p0=(0.0, j * 0.4, 3.5),
        p1=(60.0, j * 0.4, 3.5),
        radius_m=0.05,
      )
    )

  t0 = time.perf_counter()
  bvh = BvhIndex(prims)
  hits = bvh.query_collisions(min_clearance_m=0.02)
  elapsed = time.perf_counter() - t0

  assert hits == []
  assert elapsed < 1.0, f"BVH 2500-primitive query took {elapsed:.3f}s (> 1.0s)"
