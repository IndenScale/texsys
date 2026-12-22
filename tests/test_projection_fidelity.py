"""Independent topology, volume, input identity and serialized projection controls."""

from dataclasses import replace
from pathlib import Path

import pytest

from texsys_structure import occt_brep_library as geometry
from texsys_structure.projection_checks import merge_projection
from texsys_structure.container_shell_simready import review_container_ifc
from texsys_structure.steel_hall_simready import review_hall_stage


def test_oriented_mesh_integral_is_translation_invariant_and_open_faces_block_delivery():
  mesh = geometry.TessellatedMesh(
    points=((0., 0., 0.), (1., 0., 0.), (0., 1., 0.), (0., 0., 1.)),
    face_vertex_counts=(3,) * 4,
    face_vertex_indices=(0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3),
    normals=(),
  )
  for source in (mesh, mesh.translated(1e3, -1e3, 10.)):
    result = geometry.mesh_fidelity(source, 1/6)
    assert result["status"] == "pass" and result["signed_mesh_m3"] == pytest.approx(1/6)
    assert geometry.mesh_fidelity(source, 0.16)["status"] == "fail"
  for indices in (mesh.face_vertex_indices[:-3], (2, 0, 1, *mesh.face_vertex_indices[3:])):
    broken = replace(mesh, face_vertex_counts=(3,) * (len(indices) // 3), face_vertex_indices=indices)
    report = geometry.mesh_fidelity(broken, 1/6)
    assert report["status"] == "fail" and report["unpaired_edges"] == 3
  with pytest.raises(ValueError, match="volume"):
    geometry.mesh_fidelity(mesh, 0)
  with pytest.raises(ValueError, match="coordinates"):
    geometry.mesh_fidelity(replace(mesh, points=((float("nan"), 0., 0.), *mesh.points[1:])), 1/6)


def test_filter_tessellation_and_dimension_cache_preserve_small_changes():
  part = {"id": "FILTER", "role": "micron-filter", "size_m": [0.28, 0.28, 0.72], "origin_m": [3., 4., 5.]}
  shapes = [geometry.build_part_brep(dict(part, size_m=[0.28, 0.28, length])) for length in (0.72, 0.72004, 0.72)]
  assert shapes[0].shape.mass != shapes[1].shape.mass
  assert shapes[0].shape.mass == shapes[2].shape.mass
  for p in shapes:
    assert geometry.mesh_fidelity(p.mesh, p.shape.mass)["status"] == "pass"


def test_missing_and_error_projection_keep_distinct_gate_results(tmp_path: Path):
  path = tmp_path / "container.ifc"
  member = [{"id": "test", "sku": "part", "ifc_class": "IfcColumn", "size_m": [1, 1, 1], "origin_m": [0, 0, 0]}]
  missing = review_container_ifc(path, "source", member)
  assert missing["status"] == "indeterminate"
  path.write_text("not a serialized STEP document")
  broken = review_container_ifc(path, "source", member)
  assert broken["status"] == "error" and broken["unresolved"][0]["reason"] == "ifc-validation-error"
  report = {"status": "fail"}
  merge_projection(report, "absent", missing)
  assert report["status"] == "fail"
  merge_projection(report, "broken", broken)
  assert report["status"] == "error"
  assert review_hall_stage(tmp_path / "hall.usda", "source", {})["status"] == "indeterminate"
