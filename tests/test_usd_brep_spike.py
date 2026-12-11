"""Tests for GAP-01 / GAP-02 / OQ-5: USD BRep Spike, 4-state guards, and SDL<->USD identity."""

import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.geometry import (
  BREP_ERR_BACKEND_UNAVAILABLE,
  BREP_ERR_IDENTITY_DRIFT,
  BREP_ERR_INPUT_INVALID,
  BREP_ERR_PROVENANCE_MISMATCH,
  BREP_ERR_TOPOLOGY_INVALID,
  REPRESENTATION_ENGINEERING_BREP,
  REPRESENTATION_PROMO_MESH,
  BrepSolid,
)
from texsys.usd_brep import (
  NativeUsdBrepBackend,
  ReferenceBrepBackend,
  SdlUsdIdentityMap,
  author_override_sublayer,
  decode_sdl_token,
  encode_sdl_token,
  probe_brep_runtime,
  select_brep_backend,
)


def test_probe_brep_runtime_reports_pxr_and_missing_usd_brep() -> None:
  status = probe_brep_runtime()
  assert status.pxr_available is True
  assert status.pxr_version is not None
  assert status.usd_brep_available is False
  assert status.brep_schema_registered is False
  assert "usd_brep" in status.detail


def test_select_brep_backend_never_silently_falls_back(tmp_path: Path) -> None:
  backend = select_brep_backend()
  assert isinstance(backend, NativeUsdBrepBackend)

  created = backend.create_box("Rack.01", (0.0, 0.0, 0.0), (1.0, 1.0, 2.0))
  assert created.status == "indeterminate"
  assert created.api_ok is False
  assert created.topology_valid is False
  assert created.error_code == BREP_ERR_BACKEND_UNAVAILABLE
  assert "unit_brep_cube.usda" in " ".join(created.diagnostics)

  ref = ReferenceBrepBackend()
  box = ref.create_box("Rack.01", (0.0, 0.0, 0.0), (1.0, 1.0, 2.0)).value
  target = tmp_path / "native_should_not_write.usda"
  exported = backend.export_usda((box,), target)
  assert exported.status == "indeterminate"
  assert exported.error_code == BREP_ERR_BACKEND_UNAVAILABLE
  assert not target.exists()


def test_promo_mesh_rejected_across_engineering_paths(tmp_path: Path) -> None:
  ref = ReferenceBrepBackend()
  native = NativeUsdBrepBackend()

  for backend in (ref, native):
    res = backend.create_box("Hero.Rack", (0.0, 0.0, 0.0), (1.0, 1.0, 2.0), representation=REPRESENTATION_PROMO_MESH)
    assert res.status == "error"
    assert res.api_ok is False
    assert res.error_code == BREP_ERR_PROVENANCE_MISMATCH

  promo_solid = BrepSolid(
    identity="Promo.Only",
    vertices=((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    faces=((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)),
    representation=REPRESENTATION_PROMO_MESH,
    provenance="openscad-cycles-promo",
  )
  assert ref.measure_volume(promo_solid).error_code == BREP_ERR_PROVENANCE_MISMATCH
  assert ref.measure_volume(promo_solid).status == "error"
  assert ref.triangulate(promo_solid).error_code == BREP_ERR_PROVENANCE_MISMATCH
  assert ref.export_usda((promo_solid,), tmp_path / "promo.usda").error_code == BREP_ERR_PROVENANCE_MISMATCH

  # Author a promo_mesh USD scene and verify engineering import rejects it
  promo_usda = tmp_path / "openscad_promo.usda"
  stage = Usd.Stage.CreateNew(str(promo_usda))
  world = UsdGeom.Xform.Define(stage, "/World")
  stage.SetDefaultPrim(world.GetPrim())
  mesh = UsdGeom.Mesh.Define(stage, "/World/PromoRack")
  mesh.GetPointsAttr().Set([Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 0, 0), Gf.Vec3f(0, 1, 0), Gf.Vec3f(0, 0, 1)])
  mesh.GetFaceVertexCountsAttr().Set([3, 3, 3, 3])
  mesh.GetFaceVertexIndicesAttr().Set([0, 2, 1, 0, 1, 3, 1, 2, 3, 2, 0, 3])
  mesh.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set("Promo.Rack")
  mesh.GetPrim().CreateAttribute("texsys:representation", Sdf.ValueTypeNames.String, custom=True).Set(
    REPRESENTATION_PROMO_MESH
  )
  stage.Save()

  imported = ref.import_usda(promo_usda)
  assert imported.status == "error"
  assert imported.error_code == BREP_ERR_PROVENANCE_MISMATCH

  # Missing texsys:representation must return indeterminate, never pass
  unmarked_usda = tmp_path / "unmarked.usda"
  stage2 = Usd.Stage.CreateNew(str(unmarked_usda))
  UsdGeom.Xform.Define(stage2, "/World")
  m2 = UsdGeom.Mesh.Define(stage2, "/World/UnknownMesh")
  m2.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set("Unknown.Mesh")
  stage2.Save()
  imported_unmarked = ref.import_usda(unmarked_usda)
  assert imported_unmarked.status == "indeterminate"
  assert imported_unmarked.error_code == BREP_ERR_PROVENANCE_MISMATCH


def test_create_primitives_box_cylinder_and_holed_box() -> None:
  ref = ReferenceBrepBackend()

  box_res = ref.create_box("Chiller.Frame", (1.0, 2.0, 0.0), (4.0, 3.0, 2.0))
  assert box_res.status == "pass" and box_res.api_ok and box_res.topology_valid
  vol_box = ref.measure_volume(box_res.value)
  assert vol_box.status == "pass" and math.isclose(vol_box.value, 24.0, rel_tol=1e-9)
  topo_box = ref.validate_topology(box_res.value).value
  assert topo_box.euler_characteristic == 2
  assert topo_box.watertight and topo_box.manifold

  cyl_res = ref.create_cylinder("Pipe.Riser", (0.0, 0.0, 0.0), radius=1.0, height=2.0, segments=48)
  assert cyl_res.status == "pass" and cyl_res.api_ok and cyl_res.topology_valid
  expected_cyl_vol = 48 * 0.5 * math.sin(2.0 * math.pi / 48) * 2.0
  vol_cyl = ref.measure_volume(cyl_res.value)
  assert vol_cyl.status == "pass"
  assert math.isclose(vol_cyl.value, expected_cyl_vol, rel_tol=1e-9)
  assert math.isclose(vol_cyl.value, 2.0 * math.pi, rel_tol=5e-3)

  holed_res = ref.create_box_with_hole(
    "Slab.Opening",
    (0.0, 0.0, 0.0),
    (4.0, 4.0, 1.0),
    hole_center_xy=(2.0, 2.0),
    hole_radius=1.0,
    segments=32,
  )
  assert holed_res.status == "pass" and holed_res.api_ok and holed_res.topology_valid
  topo_holed = ref.validate_topology(holed_res.value).value
  assert topo_holed.watertight and topo_holed.manifold and topo_holed.boundary_edges == 0
  assert topo_holed.euler_characteristic == 0  # Genus-1 pierced plate
  bore_vol = 32 * 0.5 * math.sin(2.0 * math.pi / 32) * 1.0
  assert math.isclose(ref.measure_volume(holed_res.value).value, 16.0 - bore_vol, rel_tol=1e-6)


def test_boolean_union_difference_intersection_watertight() -> None:
  ref = ReferenceBrepBackend()
  a = ref.create_box("A", (0.0, 0.0, 0.0), (2.0, 2.0, 2.0)).value
  b = ref.create_box("B", (1.0, 0.0, 0.0), (2.0, 2.0, 2.0)).value

  union_res = ref.boolean_op("union", a, b, identity="A_union_B")
  assert union_res.status == "pass" and union_res.topology_valid
  assert math.isclose(ref.measure_volume(union_res.value).value, 12.0, rel_tol=1e-7)

  diff_res = ref.boolean_op("difference", a, b, identity="A_minus_B")
  assert diff_res.status == "pass" and diff_res.topology_valid
  assert math.isclose(ref.measure_volume(diff_res.value).value, 4.0, rel_tol=1e-7)

  inter_res = ref.boolean_op("intersection", a, b, identity="A_inter_B")
  assert inter_res.status == "pass" and inter_res.topology_valid
  assert math.isclose(ref.measure_volume(inter_res.value).value, 4.0, rel_tol=1e-7)

  # Box-cylinder boolean difference & union
  cyl = ref.create_cylinder("Cyl", (1.0, 1.0, -0.5), radius=0.4, height=3.0, segments=24).value
  box_minus_cyl = ref.boolean_op("difference", a, cyl, identity="A_minus_Cyl")
  assert box_minus_cyl.status == "pass" and box_minus_cyl.topology_valid
  cyl_slice_vol = 24 * 0.5 * (0.4**2) * math.sin(2.0 * math.pi / 24) * 2.0
  assert math.isclose(ref.measure_volume(box_minus_cyl.value).value, 8.0 - cyl_slice_vol, rel_tol=1e-5)

  box_union_cyl = ref.boolean_op("union", a, cyl, identity="A_union_Cyl")
  assert box_union_cyl.status == "pass" and box_union_cyl.topology_valid
  cyl_total_vol = 24 * 0.5 * (0.4**2) * math.sin(2.0 * math.pi / 24) * 3.0
  assert math.isclose(
    ref.measure_volume(box_union_cyl.value).value,
    8.0 + cyl_total_vol - cyl_slice_vol,
    rel_tol=1e-5,
  )


def test_exact_min_distance_and_watertight_triangulation() -> None:
  ref = ReferenceBrepBackend()
  box_a = ref.create_box("Rack.A", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)).value
  box_b = ref.create_box("Rack.B", (4.0, 5.0, 0.0), (1.0, 1.0, 1.0)).value
  # Closest corners: (1, 1, z) and (4, 5, z) -> distance = sqrt(3^2 + 4^2) = 5.0
  dist_res = ref.measure_min_distance(box_a, box_b)
  assert dist_res.status == "pass" and dist_res.topology_valid
  assert dist_res.value["intersects"] is False
  assert math.isclose(dist_res.value["distance"], 5.0, rel_tol=1e-9)

  # Touching/overlapping solids
  box_overlap = ref.create_box("Rack.Overlap", (0.5, 0.5, 0.5), (1.0, 1.0, 1.0)).value
  overlap_res = ref.measure_min_distance(box_a, box_overlap)
  assert overlap_res.status == "pass"
  assert overlap_res.value["intersects"] is True
  assert overlap_res.value["distance"] == 0.0

  tri_res = ref.triangulate(box_a)
  assert tri_res.status == "pass" and tri_res.topology_valid
  assert len(tri_res.value["faces"]) == 12
  assert math.isclose(tri_res.value["topology"].signed_volume, 1.0, rel_tol=1e-9)


def test_usda_roundtrip_preserves_brep_geometry_and_topology(tmp_path: Path) -> None:
  ref = ReferenceBrepBackend()
  box = ref.create_box("CDU.01", (0.0, 0.0, 0.0), (2.0, 1.5, 2.5)).value
  cyl = ref.create_cylinder("Pipe.01", (5.0, 1.0, 0.0), radius=0.4, height=3.0, segments=32).value
  holed = ref.create_box_with_hole("Wall.01", (8.0, 0.0, 0.0), (3.0, 3.0, 0.5), (9.5, 1.5), 0.6, segments=24).value

  usda_path = tmp_path / "engineering_scene.usda"
  exp = ref.export_usda((box, cyl, holed), usda_path)
  assert exp.status == "pass" and exp.topology_valid
  assert usda_path.exists()

  # Verify real OpenUSD stage structure (Xform owner + BrepArray child)
  stage = Usd.Stage.Open(str(usda_path))
  for ident in ("CDU.01", "Pipe.01", "Wall.01"):
    prim_path = exp.value["identity_map"].prim_path_for(ident)
    prim = stage.GetPrimAtPath(prim_path)
    assert prim.IsValid()
    assert prim.GetTypeName() == "Xform"
    brep_child = prim.GetChild("brep")
    assert brep_child.IsValid()
    assert brep_child.GetTypeName() == "BrepArray"
    assert brep_child.GetAttribute("texsys:representation").Get() == REPRESENTATION_ENGINEERING_BREP

  imp = ref.import_usda(usda_path)
  assert imp.status == "pass" and imp.api_ok and imp.topology_valid
  imported_by_id = {s.identity: s for s in imp.value["solids"]}
  assert set(imported_by_id) == {"CDU.01", "Pipe.01", "Wall.01"}
  for original in (box, cyl, holed):
    roundtripped = imported_by_id[original.identity]
    assert math.isclose(
      ref.measure_volume(roundtripped).value,
      ref.measure_volume(original).value,
      rel_tol=1e-9,
    )


def test_api_ok_true_topology_valid_false_counterexamples(tmp_path: Path) -> None:
  ref = ReferenceBrepBackend()
  valid_box = ref.create_box("Box.Ok", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)).value

  # 1. Open shell (missing bottom faces -> not watertight)
  open_shell = BrepSolid(
    identity="Broken.OpenShell",
    vertices=valid_box.vertices,
    faces=valid_box.faces[2:],
    representation=REPRESENTATION_ENGINEERING_BREP,
  )
  val_open = ref.validate_topology(open_shell)
  assert val_open.api_ok is True
  assert val_open.topology_valid is False
  assert val_open.status == "fail"
  assert val_open.error_code == BREP_ERR_TOPOLOGY_INVALID
  assert val_open.value.boundary_edges > 0

  # 2. Inverted winding (negative signed volume)
  inverted = BrepSolid(
    identity="Broken.Inverted",
    vertices=valid_box.vertices,
    faces=tuple((a, c, b) for a, b, c in valid_box.faces),
    representation=REPRESENTATION_ENGINEERING_BREP,
  )
  vol_inv = ref.measure_volume(inverted)
  assert vol_inv.api_ok is True
  assert vol_inv.topology_valid is False
  assert vol_inv.status == "fail"
  assert vol_inv.error_code == BREP_ERR_TOPOLOGY_INVALID

  # 3. Non-manifold fin triangle attached to an edge
  non_manifold = BrepSolid(
    identity="Broken.NonManifold",
    vertices=valid_box.vertices,
    faces=valid_box.faces + ((0, 1, 6),),
    representation=REPRESENTATION_ENGINEERING_BREP,
  )
  tri_nm = ref.triangulate(non_manifold)
  assert tri_nm.api_ok is True
  assert tri_nm.topology_valid is False
  assert tri_nm.status == "fail"
  assert tri_nm.error_code == BREP_ERR_TOPOLOGY_INVALID

  # 4. Empty boolean intersection of disjoint boxes -> api_ok=True, topology_valid=False
  far_box = ref.create_box("Box.Far", (10.0, 0.0, 0.0), (1.0, 1.0, 1.0)).value
  empty_inter = ref.boolean_op("intersection", valid_box, far_box, identity="Empty")
  assert empty_inter.api_ok is True
  assert empty_inter.topology_valid is False
  assert empty_inter.status == "fail"
  assert empty_inter.error_code == BREP_ERR_TOPOLOGY_INVALID

  # 5. Corrupted .usda on disk (face indices truncated -> non-watertight on import)
  usda_path = tmp_path / "corrupt.usda"
  assert ref.export_usda((valid_box,), usda_path).status == "pass"
  stage = Usd.Stage.Open(str(usda_path))
  prim = next(p for p in stage.Traverse() if p.GetTypeName() == "BrepArray")
  prim.GetAttribute("texsys:brep:faceVertexIndices").Set(list(prim.GetAttribute("texsys:brep:faceVertexIndices").Get())[:-6])
  prim.GetAttribute("texsys:brep:faceVertexCounts").Set([3] * 10)
  stage.Save()
  imp_corrupt = ref.import_usda(usda_path)
  assert imp_corrupt.api_ok is True
  assert imp_corrupt.topology_valid is False
  assert imp_corrupt.status == "fail"
  assert imp_corrupt.error_code == BREP_ERR_TOPOLOGY_INVALID


def test_out_of_bounds_and_missing_inputs_return_indeterminate(tmp_path: Path) -> None:
  ref = ReferenceBrepBackend()

  assert ref.create_box("Zero", (0.0, 0.0, 0.0), (1.0, 0.0, 1.0)).status == "indeterminate"
  assert ref.create_box("NaN", (math.nan, 0.0, 0.0), (1.0, 1.0, 1.0)).status == "indeterminate"
  assert ref.create_box("", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)).status == "indeterminate"
  assert ref.create_cylinder("NegR", (0.0, 0.0, 0.0), -0.5, 1.0).status == "indeterminate"
  assert ref.create_box_with_hole("OutHole", (0.0, 0.0, 0.0), (2.0, 2.0, 1.0), (1.0, 1.0), 1.5).status == "indeterminate"

  missing = ref.import_usda(tmp_path / "does_not_exist.usda")
  assert missing.status == "indeterminate"
  assert missing.error_code == BREP_ERR_INPUT_INVALID


def test_oq5_sdl_token_roundtrip_and_variant_sublayer_non_drift(tmp_path: Path) -> None:
  # Bijective lossless encoding/decoding for arbitrary SDL identities
  samples = [
    "Rack.A.01",
    "CDU-Primary/Pump_1",
    "01_leading_digit",
    "sdl_nested_prefix",
    "暖通.冷机#1/水泵_A",
  ]
  for ident in samples:
    token = encode_sdl_token(ident)
    assert token.isidentifier()
    assert decode_sdl_token(token) == ident

  ref = ReferenceBrepBackend()
  rack_base = ref.create_box("Rack.01", (0.0, 0.0, 0.0), (1.0, 1.0, 2.0)).value
  cdu_base = ref.create_box("CDU.Primary", (2.0, 0.0, 0.0), (1.5, 1.0, 2.0)).value
  rack_compact = ref.create_box("Rack.01", (0.0, 0.0, 0.0), (1.0, 1.0, 2.0)).value
  cdu_compact = ref.create_box("CDU.Primary", (1.2, 0.0, 0.0), (1.5, 1.0, 2.0)).value

  base_usda = tmp_path / "layout_variants.usda"
  exp = ref.export_usda(
    (),
    base_usda,
    candidate_variants={
      "baseline": (rack_base, cdu_base),
      "compact": (rack_compact, cdu_compact),
    },
    active_candidate="baseline",
  )
  assert exp.status == "pass" and exp.topology_valid
  base_bytes = base_usda.read_bytes()

  # Switch variant on import
  imp_compact = ref.import_usda(base_usda, variant_selection="compact")
  assert imp_compact.status == "pass"
  assert imp_compact.value["active_variant"] == "compact"
  compact_cdu = next(s for s in imp_compact.value["solids"] if s.identity == "CDU.Primary")
  assert math.isclose(compact_cdu.extent[0][0], 1.2, rel_tol=1e-9)

  # Unknown variant -> indeterminate
  bad_var = ref.import_usda(base_usda, variant_selection="nonexistent")
  assert bad_var.status == "indeterminate"
  assert bad_var.error_code == BREP_ERR_INPUT_INVALID

  # Non-destructive SubLayer overlay (human placement tweak + physics attribute)
  override_usda = tmp_path / "overrides.usda"
  composed_usda = tmp_path / "composed.usda"
  ov = author_override_sublayer(
    base_usda,
    override_usda,
    composed_usda,
    translations={"CDU.Primary": (3.0, 0.5, 0.0)},
    custom_attributes={"CDU.Primary": {"physics:mass_kg": 650.0}},
  )
  assert ov.status == "pass"
  assert base_usda.read_bytes() == base_bytes  # Base layer untouched!

  imp_comp = ref.import_usda(composed_usda)
  assert imp_comp.status == "pass" and imp_comp.topology_valid
  shifted_cdu = next(s for s in imp_comp.value["solids"] if s.identity == "CDU.Primary")
  # Baseline CDU origin x=2.0 + translation 3.0 = 5.0
  assert math.isclose(shifted_cdu.extent[0][0], 5.0, rel_tol=1e-9)
  assert math.isclose(shifted_cdu.extent[0][1], 0.5, rel_tol=1e-9)
  assert dict(shifted_cdu.metadata)["physics:mass_kg"] == "650.0"

  # Rename + hierarchy move in USD stage preserves texsys:identity without drift
  renamed_usda = tmp_path / "renamed_hierarchy.usda"
  stage = Usd.Stage.CreateNew(str(renamed_usda))
  UsdGeom.Xform.Define(stage, "/World")
  UsdGeom.Xform.Define(stage, "/World/BayB/SubZone")
  ref._author_solid_prim(
    stage,
    "/World/BayB/SubZone/CustomManualName",
    cdu_base,
    ref.validate_topology(cdu_base).value,
  )
  stage.Save()

  imp_renamed = ref.import_usda(renamed_usda)
  assert imp_renamed.status == "pass"
  id_map: SdlUsdIdentityMap = imp_renamed.value["identity_map"]
  assert id_map.prim_path_for("CDU.Primary") == "/World/BayB/SubZone/CustomManualName"
  assert id_map.identity_for("/World/BayB/SubZone/CustomManualName") == "CDU.Primary"

  # Duplicate texsys:identity across two prims -> BREP-IDENTITY-DRIFT
  dup_usda = tmp_path / "dup_id.usda"
  stage_dup = Usd.Stage.CreateNew(str(dup_usda))
  UsdGeom.Xform.Define(stage_dup, "/World")
  report_cdu = ref.validate_topology(cdu_base).value
  ref._author_solid_prim(stage_dup, "/World/First", cdu_base, report_cdu)
  ref._author_solid_prim(stage_dup, "/World/Second", cdu_base, report_cdu)
  stage_dup.Save()
  imp_dup = ref.import_usda(dup_usda)
  assert imp_dup.status == "error"
  assert imp_dup.error_code == BREP_ERR_IDENTITY_DRIFT
