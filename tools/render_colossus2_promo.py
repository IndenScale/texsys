"""Blender 5.1 Cycles Metal GPU Colossus 2 promotional film & master-still renderer.

Style contract: Hero OpenSCAD CAD assemblies + flanged-elbow overhead MEP in full
physically based shading (PBR), set inside an architectural alabaster white-model
context (maquette parcel, perimeter tilt-up walls, H-beam steelwork, raised floor
tile grid, and background compute bays in matte clay white-model).
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "showcase" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import bmesh
import bpy
from mathutils import Matrix, Vector

from texsys_showcase.blender_scene_utils import (
  build_flanged_elbow_pipe,
  configure_cycles_metal,
  hex_to_rgba,
  load_pdk_glb_prototype,
  make_glass_material,
  make_simple_pbr_material,
  make_white_model_clay_material,
  spawn_pdk_instance,
)


def _clear_scene() -> None:
  bpy.ops.wm.read_factory_settings(use_empty=True)


def _ensure_collection(name: str) -> bpy.types.Collection:
  if name in bpy.data.collections:
    return bpy.data.collections[name]
  col = bpy.data.collections.new(name)
  bpy.context.scene.collection.children.link(col)
  return col


def _setup_physical_daylight(sun_elev_deg: float = 23.0, sun_rot_deg: float = 128.0) -> None:
  world = bpy.data.worlds.new("MemphisDaylight")
  bpy.context.scene.world = world
  world.use_nodes = True
  nt = world.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputWorld")
  bg = nt.nodes.new("ShaderNodeBackground")
  sky = nt.nodes.new("ShaderNodeTexSky")
  sky.sky_type = "MULTIPLE_SCATTERING"
  sky.sun_disc = True
  sky.sun_elevation = math.radians(sun_elev_deg)
  sky.sun_rotation = math.radians(sun_rot_deg)
  sky.sun_intensity = 0.85
  sky.air_density = 1.25
  sky.ozone_density = 1.4
  bg.inputs["Strength"].default_value = 0.28
  nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
  nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

  # Dedicated crisp directional sun key for reliable shadow softness control
  sun_data = bpy.data.lights.new("MemphisSun", type="SUN")
  sun_data.energy = 3.8
  sun_data.angle = math.radians(1.6)
  sun_data.color = (1.0, 0.94, 0.86)
  sun_obj = bpy.data.objects.new("MemphisSun", sun_data)
  sun_obj.rotation_euler = (math.radians(90.0 - sun_elev_deg), 0.0, math.radians(sun_rot_deg))
  bpy.context.scene.collection.objects.link(sun_obj)


def _setup_compositor_subtle_glow() -> None:
  scene = bpy.context.scene
  try:
    scene.use_nodes = True
    nt = scene.node_tree
    if nt is None:
      return
    rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None)
    comp = next((n for n in nt.nodes if n.type == "COMPOSITE"), None)
    if rl and comp:
      glare = nt.nodes.new("CompositorNodeGlare")
      glare.glare_type = "FOG_GLOW"
      glare.quality = "MEDIUM"
      glare.mix = -0.82
      glare.threshold = 1.8
      glare.size = 7
      nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
      nt.links.new(glare.outputs["Image"], comp.inputs["Image"])
  except Exception:
    pass


def _add_box_bmesh(
  bm: Any,
  center: tuple[float, float, float],
  size: tuple[float, float, float],
  rot_z_rad: float = 0.0,
) -> None:
  rot = Matrix.Rotation(rot_z_rad, 4, "Z")
  mat = Matrix.Translation(Vector(center)) @ rot @ Matrix.Diagonal((size[0], size[1], size[2], 1.0))
  bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def _create_mesh_obj(name: str, bm: Any, mat: Any, collection: Any) -> bpy.types.Object:
  mesh = bpy.data.meshes.new(name)
  bm.to_mesh(mesh)
  bm.free()
  obj = bpy.data.objects.new(name, mesh)
  obj.data.materials.append(mat)
  collection.objects.link(obj)
  return obj


def _build_site_maquette(spec: dict, mats: dict, col: bpy.types.Collection) -> None:
  """Build architectural white-model Memphis parcel baseplate + infinite horizon clay table."""
  span = 1001.87
  # Infinite horizon studio maquette table below parcel so sky/ground transition seamlessly without navy void
  bpy.ops.mesh.primitive_plane_add(size=12000.0, location=(span * 0.5, span * 0.5, -0.08))
  horizon = bpy.context.active_object
  horizon.name = "InfiniteClayHorizon"
  horizon.data.materials.append(mats["clay_base"])

  bpy.ops.mesh.primitive_plane_add(size=span, location=(span * 0.5, span * 0.5, -0.02))
  base = bpy.context.active_object
  base.name = "SiteMaquetteGround"
  # Architectural warm maquette ground combining muted 25% satellite footprint & warm limestone clay
  ortho = spec.get("ortho_path", "")
  if ortho and Path(ortho).is_file():
    mat = bpy.data.materials.new("site_maquette_ortho_clay")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.88
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(ortho, check_existing=True)
    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 0.22
    hsv.inputs["Value"].default_value = 1.12
    nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs[0].default_value = 0.62  # 62% warm architectural clay, 38% subtle muted satellite ground map
    mix.inputs[7].default_value = hex_to_rgba("#E8E5DE")
    nt.links.new(hsv.outputs["Color"], mix.inputs[6])
    nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    base.data.materials.append(mat)
  else:
    base.data.materials.append(mats["clay_base"])

  # Neighboring South warehouse, aux halls & inverter houses in crisp architectural white clay
  bm_ctx = bmesh.new()
  # South Tulane logistics neighbor warehouse (visible below Tulane Rd)
  _add_box_bmesh(bm_ctx, (640.0, 210.0, 6.5), (410.0, 175.0, 13.0))
  for idx_w, yw in enumerate((454.0, 484.0, 514.0)):
    _add_box_bmesh(bm_ctx, (364.0, yw, 5.2), (64.0, 18.0, 10.4))
  for bpos, bsz in (
    ((251.0, 727.0, 4.6), (56.0, 42.0, 9.2)),
    ((268.0, 932.0, 4.6), (52.0, 34.0, 9.2)),
    ((276.0, 519.0, 4.4), (46.0, 34.0, 8.8)),
    # West 4F Power Annex in architectural satin white-grey massing with subtle blue parapet roof
    ((450.3, 884.7, 9.2), (41.6, 60.2, 18.4)),
    ((450.3, 825.3, 7.6), (41.6, 58.6, 15.2)),
  ):
    _add_box_bmesh(bm_ctx, bpos, bsz)
  ctx_obj = _create_mesh_obj("WhiteModelContextBuildings", bm_ctx, mats["clay_wall"], col)
  _ = ctx_obj


def _build_main_hall_architecture(spec: dict, mats: dict, col: bpy.types.Collection) -> bpy.types.Object:
  """Build segmented precast walls, cutaway roof w/ MACROHARD emblem, H-beams, trusses & 600mm floor grid."""
  h = spec["hall"]
  x0, x1, y0, y1 = h["x0"], h["x1"], h["y0"], h["y1"]
  cx, cy, W, L, H = h["cx"], h["cy"], h["w"], h["l"], h["h"]

  # Precast wall panels segmented with 24m pilaster ribs + top parapet coping + interior concrete floor
  bm_walls = bmesh.new()
  wt = 1.4
  _add_box_bmesh(bm_walls, (cx, y0 + wt * 0.5, H * 0.5), (W, wt, H))
  _add_box_bmesh(bm_walls, (cx, y1 - wt * 0.5, H * 0.5), (W, wt, H))
  # Extended interior opening (Y=654..736) exposes front edge of white-model Sector C racks next to PBR Sector B
  for ys, ye in ((y0, 654.0), (736.0, y1)):
    seg_l = ye - ys
    seg_cy = 0.5 * (ys + ye)
    _add_box_bmesh(bm_walls, (x0 + wt * 0.5, seg_cy, H * 0.5), (wt, seg_l, H))
    _add_box_bmesh(bm_walls, (x1 - wt * 0.5, seg_cy, H * 0.5), (wt, seg_l, H))
  # Clerestory perimeter beam over Sector B cutaway bay (Z=12.2..H)
  _add_box_bmesh(bm_walls, (x0 + wt * 0.5, 695.0, 13.4), (wt, 82.0, 2.4))
  _add_box_bmesh(bm_walls, (x1 - wt * 0.5, 695.0, 13.4), (wt, 82.0, 2.4))
  # Exterior vertical pilasters + roof parapet coping
  for iy in range(21):
    py = y0 + 18.0 + iy * 24.0
    _add_box_bmesh(bm_walls, (x0 - 0.35, py, H * 0.52), (0.9, 1.4, H * 1.04))
    _add_box_bmesh(bm_walls, (x1 + 0.35, py, H * 0.52), (0.9, 1.4, H * 1.04))
  _add_box_bmesh(bm_walls, (cx, cy, 0.08), (W - 1.0, L - 1.0, 0.16))
  _create_mesh_obj("MainHallWhiteModelShell", bm_walls, mats["clay_wall"], col)

  # Separate cutaway roof plane over Sectors A & C + removable bridge over Sector B (leave Y=736..776 exposed!)
  bm_roof = bmesh.new()
  _add_box_bmesh(bm_roof, (cx, 0.5 * (y0 + 654.0), H + 0.35), (W + 0.8, 654.0 - y0, 0.7))
  _add_box_bmesh(bm_roof, (cx, 0.5 * (776.0 + y1), H + 0.35), (W + 0.8, y1 - 776.0, 0.7))
  _create_mesh_obj("MainHallRoofCutaway", bm_roof, mats["clay_wall"], col)

  # Sector B Roof Bridge (separately toggleable for Shot 1 aerial vs Shot 2/3 cutaway!)
  bm_sec_roof = bmesh.new()
  _add_box_bmesh(bm_sec_roof, (cx, 715.0, H + 0.35), (W + 0.8, 122.0, 0.7))
  sec_roof = _create_mesh_obj("SectorBRoofCap", bm_sec_roof, mats["clay_wall"], col)

  # True H-Beam Structural Steel Columns + Baseplates + Open-Web Roof Trusses in Sector B
  bm_steel = bmesh.new()
  bx0, by0 = 526.0, 676.0
  for cx_rel, cy_rel in ((9.8, 11.3), (20.2, 11.3), (9.8, 23.8), (20.2, 23.8)):
    gx, gy = bx0 + cx_rel, by0 + cy_rel
    # Bolted steel baseplate
    _add_box_bmesh(bm_steel, (gx, gy, 0.24), (1.35, 1.35, 0.14))
    # True H-section flanges & web
    _add_box_bmesh(bm_steel, (gx, gy - 0.34, 7.1), (0.82, 0.12, 13.8))
    _add_box_bmesh(bm_steel, (gx, gy + 0.34, 7.1), (0.82, 0.12, 13.8))
    _add_box_bmesh(bm_steel, (gx, gy, 7.1), (0.14, 0.62, 13.8))
  # Overhead open-web steel trusses spanning Sector B ceiling at Z=9.2..10.6m
  for ty in (by0 + 2.0, by0 + 11.3, by0 + 23.8, by0 + 34.0):
    _add_box_bmesh(bm_steel, (bx0 + 14.0, ty, 10.6), (62.0, 0.24, 0.22))
    _add_box_bmesh(bm_steel, (bx0 + 14.0, ty, 9.3), (62.0, 0.24, 0.22))
    for kx in range(-14, 46, 3):
      _add_box_bmesh(bm_steel, (bx0 + kx, ty, 9.95), (0.12, 0.18, 1.3))
  _create_mesh_obj("SectorBWhiteModelSteelwork", bm_steel, mats["clay_steel"], col)

  # Micro-beveled 600mm x 600mm Architectural Raised Floor Tile Grid in Sector B
  bm_floor = bmesh.new()
  tile_pitch = 1.2  # 2x600mm architectural module grid (dense, razor-sharp tile joints)
  nx_t, ny_t = 34, 34
  for ix in range(nx_t):
    for iy in range(ny_t):
      tx = bx0 - 4.0 + ix * tile_pitch
      ty = by0 - 2.0 + iy * tile_pitch
      _add_box_bmesh(bm_floor, (tx, ty, 0.18), (tile_pitch - 0.035, tile_pitch - 0.035, 0.08))
  _create_mesh_obj("SectorBRaisedFloorTiles", bm_floor, mats["clay_floor"], col)

  return sec_roof


def _build_trestle_and_exterior_pbr(spec: dict, protos: dict, mats: dict, col: bpy.types.Collection) -> None:
  """Build Open-Web Steel 212m Trestle Bridge + piped chilled water + PBR outdoor yards."""
  arr = spec["exterior_arrays"]
  h = spec["hall"]
  ty = h["trestle_y"]

  # 1. Open-Web Warren Steel Pipe Bridge (X=274..486.7, Y=738.9, Z=8.2..10.4m) + Portal Bents
  bm_truss = bmesh.new()
  x_s, x_e = 274.0, h["x0"]
  span_l = x_e - x_s
  cx_t = 0.5 * (x_s + x_e)
  for y_off in (-2.4, 2.4):
    _add_box_bmesh(bm_truss, (cx_t, ty + y_off, 10.6), (span_l, 0.28, 0.28))
    _add_box_bmesh(bm_truss, (cx_t, ty + y_off, 8.2), (span_l, 0.28, 0.28))
  # Vertical truss posts & cross-ties every 8m + 6 ground portal bents
  bx = x_s + 2.0
  while bx <= x_e - 2.0:
    _add_box_bmesh(bm_truss, (bx, ty - 2.4, 9.4), (0.20, 0.22, 2.4))
    _add_box_bmesh(bm_truss, (bx, ty + 2.4, 9.4), (0.20, 0.22, 2.4))
    _add_box_bmesh(bm_truss, (bx, ty, 8.15), (0.22, 4.9, 0.22))
    bx += 8.0
  for px in (284.0, 324.0, 364.0, 404.0, 444.0, 476.0):
    _add_box_bmesh(bm_truss, (px, ty - 2.4, 4.1), (0.52, 0.52, 8.2))
    _add_box_bmesh(bm_truss, (px, ty + 2.4, 4.1), (0.52, 0.52, 8.2))
    _add_box_bmesh(bm_truss, (px, ty, 8.0), (0.55, 5.4, 0.55))
  _create_mesh_obj("TrestleOpenWebSteelTruss", bm_truss, mats["clay_steel"], col)

  # Actual multi-pipe stainless FWS mains + orange/copper busways carried on the open-web truss!
  build_flanged_elbow_pipe("TrestleFwsSupplyA", [(274.0, ty - 1.3, 9.0), (h["x0"] + 6.0, ty - 1.3, 9.0)], radius=0.38, pipe_mat=mats["stainless"], flange_mat=mats["dark_steel"], band_mat=mats["blue_band"], collection=col)
  build_flanged_elbow_pipe("TrestleFwsReturnA", [(274.0, ty - 0.3, 9.0), (h["x0"] + 6.0, ty - 0.3, 9.0)], radius=0.38, pipe_mat=mats["stainless"], flange_mat=mats["dark_steel"], band_mat=mats["red_band"], collection=col)
  build_flanged_elbow_pipe("TrestleHvBusway1", [(274.0, ty + 0.9, 9.6), (h["x0"] + 6.0, ty + 0.9, 9.6)], radius=0.28, pipe_mat=mats["copper"], flange_mat=mats["dark_steel"], band_mat=mats["orange_hv"], collection=col)
  build_flanged_elbow_pipe("TrestleHvBusway2", [(274.0, ty + 1.7, 9.6), (h["x0"] + 6.0, ty + 1.7, 9.6)], radius=0.28, pipe_mat=mats["copper"], flange_mat=mats["dark_steel"], band_mat=mats["orange_hv"], collection=col)

  # 2. Hero PBR OpenSCAD Exterior Plant Instances (112 Chillers, 68 Megapacks, 6 Solar Turbines, 8 CAT Gensets)
  for idx, it in enumerate(arr["chillers"]):
    rz = math.degrees(float(it.get("rot_z", 0.0)))
    # Offset center coordinates carefully so min-corner GLB sits centered around it["pos"]
    px, py, pz = it["pos"]
    dx, dy = it["size"][0] * 0.5, it["size"][1] * 0.5
    rad = math.radians(rz)
    ox = px - (dx * math.cos(rad) - dy * math.sin(rad))
    oy = py - (dx * math.sin(rad) + dy * math.cos(rad))
    spawn_pdk_instance(protos["chiller"], f"Chiller_{idx}", location=(ox, oy, pz), rot_z_deg=rz, collection=col)

  for idx, it in enumerate(arr["megapacks"]):
    px, py, pz = it["pos"]
    spawn_pdk_instance(protos["megapack"], f"Megapack_{idx}", location=(px - 4.4, py - 0.82, pz), collection=col)

  for idx, it in enumerate(arr["solar_turbines"]):
    px, py, pz = it["pos"]
    spawn_pdk_instance(protos["solar"], f"SolarSMT130_{idx}", location=(px + 1.52, py - 13.87, pz), rot_z_deg=90.0, collection=col)

  for idx, it in enumerate(arr["cat_gensets"]):
    px, py, pz = it["pos"]
    spawn_pdk_instance(protos["cat"], f"Cat3516E_{idx}", location=(px + 1.22, py - 6.10, pz), rot_z_deg=90.0, collection=col)

  # Cooling Tower Bank (72 cells with architectural clay structure + dark fan stacks)
  bm_ct = bmesh.new()
  bm_ct_stacks = bmesh.new()
  for it in arr["cooling_cells"]:
    px, py, pz = it["pos"]
    sx, sy, sz = it["size"]
    _add_box_bmesh(bm_ct, (px, py, sz * 0.38), (sx, sy, sz * 0.76))
    bmesh.ops.create_cone(
      bm_ct_stacks,
      cap_ends=True,
      cap_tris=False,
      segments=18,
      radius1=min(sx, sy) * 0.42,
      radius2=min(sx, sy) * 0.38,
      depth=sz * 0.24,
      matrix=Matrix.Translation(Vector((px, py, sz * 0.88))),
    )
  _create_mesh_obj("CoolingTowersWhiteClay", bm_ct, mats["clay_steel"], col)
  _create_mesh_obj("CoolingTowersStacksPBR", bm_ct_stacks, mats["dark_steel"], col)

  # 48 Concrete Equipment Plinths in white architectural concrete
  bm_pl = bmesh.new()
  for it in arr["plinths"]:
    px, py, pz = it["pos"]
    sx, sy, sz = it["size"]
    _add_box_bmesh(bm_pl, (px, py, sz * 0.5), (sx, sy, sz))
  _create_mesh_obj("WestConcretePlinths", bm_pl, mats["clay_wall"], col)


def _build_interior_white_and_hero_pbr(spec: dict, protos: dict, mats: dict, col: bpy.types.Collection) -> None:
  """Populate Sectors A & C in white-model clay racks, and Hero Sector B in full OpenSCAD PBR + flanged MEP."""
  cl = spec["interior_clusters"]

  # Background Sectors A & C: crisp OpenSCAD geometry with white architectural clay override ("其余部分用白模")
  for idx, r in enumerate(cl["h100_rows"] + cl["b200_rows"]):
    px, py, pz = r["pos"]
    spawn_pdk_instance(protos["sm48u"], f"BgSM_{idx}", location=(px - 0.4, py - 0.74, pz), collection=col, override_material=mats["clay_white_equip"])
  for idx, r in enumerate(cl["nvl72_rows"]):
    px, py, pz = r["pos"]
    spawn_pdk_instance(protos["gb200"], f"BgNVL_{idx}", location=(px - 0.3, py - 0.60, pz), collection=col, override_material=mats["clay_white_equip"])

  # Hero Sector B Racks, CDUs & Switches in full multi-material OpenSCAD PBR!
  proto_map = {
    "supermicro_h100_rack": ("sm48u", (0.40, 0.735)),
    "supermicro_h200_rack": ("sm48u", (0.40, 0.735)),
    "supermicro_b200_rack": ("sm48u", (0.40, 0.735)),
    "nvl72_rack": ("gb200", (0.30, 0.60)),
    "switch_rack": ("sn5600", (0.22, 0.36)),
    "cdu": ("xdu1350", (0.45, 0.62)),
  }
  bx0, by0 = 526.0, 676.0
  bm_sw_frames = bmesh.new()
  for idx, ent in enumerate(spec["sector_b_units"]):
    pk = ent.get("pdk_kind", "supermicro_h100_rack")
    final_kf = ent["keyframes"][-1]
    px, py, _ = final_kf["pos"]
    pkey, (dx, dy) = proto_map.get(pk, ("sm48u", (0.40, 0.735)))
    if pkey == "sn5600":
      # Grounded 42U Dark Anodized EoR Switch Cabinet enclosing 4x SN5600 switches (zero floating!)
      _add_box_bmesh(bm_sw_frames, (px, py, 0.06), (0.64, 0.96, 0.12))
      _add_box_bmesh(bm_sw_frames, (px, py, 2.20), (0.64, 0.96, 0.10))
      _add_box_bmesh(bm_sw_frames, (px - 0.28, py, 1.13), (0.08, 0.92, 2.10))
      _add_box_bmesh(bm_sw_frames, (px + 0.28, py, 1.13), (0.08, 0.92, 2.10))
      _add_box_bmesh(bm_sw_frames, (px, py + 0.42, 1.13), (0.58, 0.08, 2.10))
      for sk in range(4):
        spawn_pdk_instance(protos["sn5600"], f"HeroSW_{idx}_{sk}", location=(px - dx * 1.1, py - dy * 0.9, 0.45 + sk * 0.40), scale=1.12, collection=col)
    else:
      spawn_pdk_instance(protos[pkey], f"HeroRack_{idx}", location=(px - dx, py - dy, 0.0), collection=col)
  _create_mesh_obj("SectorBSwitchCabinetFrames", bm_sw_frames, mats["dark_steel"], col)

  # 12 Vertiv Liebert CW 300kW CRAHs flanking Bay B West & East galleries (full OpenSCAD PBR!)
  for ci in range(6):
    cy = by0 + 4.0 + ci * 5.2
    spawn_pdk_instance(protos["crah"], f"HeroCRAH_W_{ci}", location=(bx0 - 5.4, cy - 1.48, 0.0), rot_z_deg=90.0, collection=col)
    spawn_pdk_instance(protos["crah"], f"HeroCRAH_E_{ci}", location=(bx0 + 35.4, cy + 1.48, 0.0), rot_z_deg=-90.0, collection=col)

  # Frosted architectural glass hot-aisle containment end-doors along Bay B aisles
  bm_glass = bmesh.new()
  for aisle_y in (by0 + 10.3, by0 + 19.0, by0 + 27.7):
    _add_box_bmesh(bm_glass, (bx0 + 6.2, aisle_y, 1.15), (0.04, 2.4, 2.25))
    _add_box_bmesh(bm_glass, (bx0 + 25.0, aisle_y, 1.15), (0.04, 2.4, 2.25))
  _create_mesh_obj("SectorBContainmentGlass", bm_glass, mats["glass"], col)

  # Production-grade Flanged Smooth-Elbow Overhead Pipes & Unistrut Trapeze Hangers!
  bm_hangers = bmesh.new()
  for p in spec["sector_b_pipes"]:
    pid = p["id"]
    pts = [tuple(pt) for pt in p["waypoints_keyframes"][-1]["pts"]]
    if len(pts) < 2:
      continue
    is_bus = "BUSWAY" in pid
    is_trunk = "TRUNK" in pid
    r = 0.22 if is_trunk else (0.18 if is_bus else 0.12)
    pmat = mats["copper"] if is_bus else mats["stainless"]
    bmat = mats["orange_hv"] if is_bus else (mats["blue_band"] if ("SUP" in pid or is_trunk) else mats["red_band"])
    build_flanged_elbow_pipe(
      f"Promo_{pid}",
      pts,
      radius=r,
      pipe_mat=pmat,
      flange_mat=mats["dark_steel"],
      band_mat=bmat,
      bend_radius=0.45 if is_trunk else 0.30,
      collection=col,
    )
    # Add Unistrut drop rod hangers every ~6m along straight horizontal runs up to trusses Z=9.3m
    for a, b in zip(pts, pts[1:]):
      seg_len = math.dist(a, b)
      if abs(a[2] - b[2]) < 0.05 and 3.5 < a[2] < 6.5 and seg_len > 4.0:
        mid = ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, a[2])
        _add_box_bmesh(bm_hangers, (mid[0], mid[1], (9.3 + mid[2]) * 0.5), (0.05, 0.05, 9.3 - mid[2]))
        _add_box_bmesh(bm_hangers, (mid[0], mid[1], mid[2] - r - 0.06), (0.55, 0.14, 0.08))
  _create_mesh_obj("SectorBTrapezeHangers", bm_hangers, mats["clay_steel"], col)

  # Soft Architectural Interior Linear LED Strip Fixtures at Z=7.6m illuminating Sector B rack aisles
  for iy, ly in enumerate((by0 + 8.0, by0 + 18.0, by0 + 28.0)):
    ld = bpy.data.lights.new(f"HallLinearLED_{iy}", type="AREA")
    ld.shape = "RECTANGLE"
    ld.size = 24.0
    ld.size_y = 0.45
    ld.energy = 2800.0
    ld.color = (0.96, 0.98, 1.0)
    lo = bpy.data.objects.new(f"HallLinearLED_{iy}", ld)
    lo.location = Vector((bx0 + 14.5, ly, 7.6))
    col.objects.link(lo)


def _create_camera() -> tuple[bpy.types.Object, bpy.types.Object]:
  target = bpy.data.objects.new("CamTarget", None)
  target.location = Vector((540.0, 694.0, 4.0))
  bpy.context.scene.collection.objects.link(target)

  cam_data = bpy.data.cameras.new("PromoCam")
  cam_data.lens = 42.0
  cam_data.clip_start = 0.25
  cam_data.clip_end = 4000.0
  cam_obj = bpy.data.objects.new("PromoCam", cam_data)
  bpy.context.scene.collection.objects.link(cam_obj)
  c = cam_obj.constraints.new("TRACK_TO")
  c.target = target
  c.track_axis = "TRACK_NEGATIVE_Z"
  c.up_axis = "UP_Y"
  bpy.context.scene.camera = cam_obj
  return cam_obj, target


_SHOT_SPECS = [
  {
    "id": "shot1_campus_aerial",
    "roof_visible": True,
    "lens": 42.0,
    "dof": 11.0,
    "frames": 72,
    "p0": (940.0, 175.0, 395.0),
    "p1": (855.0, 245.0, 285.0),
    "t0": (475.0, 680.0, 8.0),
    "t1": (485.0, 685.0, 8.0),
  },
  {
    "id": "shot2_cutaway_retrofit",
    "roof_visible": False,
    "lens": 40.0,
    "dof": 8.0,
    "frames": 72,
    "p0": (668.0, 560.0, 92.0),
    "p1": (592.0, 636.0, 34.0),
    "t0": (542.0, 702.0, 6.0),
    "t1": (542.0, 705.0, 3.0),
  },
  {
    "id": "shot3_hall_aisle_macro",
    "roof_visible": False,
    "lens": 34.0,
    "dof": 7.1,
    "frames": 72,
    "p0": (521.5, 676.0, 2.80),
    "p1": (526.2, 678.8, 3.35),
    "t0": (540.5, 693.0, 2.75),
    "t1": (541.5, 694.5, 3.15),
  },
  {
    "id": "shot4_power_yard_glide",
    "roof_visible": True,
    "lens": 36.0,
    "dof": 9.0,
    "frames": 72,
    "p0": (106.0, 558.0, 15.0),
    "p1": (132.0, 608.0, 11.5),
    "t0": (176.0, 682.0, 3.4),
    "t1": (214.0, 722.0, 4.4),
  },
]


def _set_shot_pose(cam: bpy.types.Object, tgt: bpy.types.Object, sec_roof: bpy.types.Object, shot: dict, u: float) -> None:
  # Smooth ease-in-out cubic interpolation along shot trajectory
  eu = u * u * (3.0 - 2.0 * u)
  p = Vector(shot["p0"]).lerp(Vector(shot["p1"]), eu)
  t = Vector(shot["t0"]).lerp(Vector(shot["t1"]), eu)
  cam.location = p
  tgt.location = t
  cam.data.lens = float(shot["lens"])
  vis = bool(shot["roof_visible"])
  sec_roof.hide_render = not vis
  sec_roof.hide_viewport = not vis
  bpy.context.view_layer.update()
  cam.data.dof.use_dof = True
  cam.data.dof.focus_distance = (t - p).length
  cam.data.dof.aperture_fstop = float(shot["dof"])


def run(spec_path: Path, glb_dir: Path, out_dir: Path, *, mode: str, shot_filter: str | None, samples: int, width: int, height: int) -> dict:
  spec = json.loads(spec_path.read_text(encoding="utf-8"))
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=-0.35, max_bounces=6)
  _setup_physical_daylight(sun_elev_deg=23.0, sun_rot_deg=128.0)
  _setup_compositor_subtle_glow()

  mats = {
    "clay_base": make_white_model_clay_material("clay_base", hex_color="#EAE7E0", rough_lo=0.84, rough_hi=0.92, ao_dist=2.2),
    "clay_wall": make_white_model_clay_material("clay_wall", hex_color="#ECEAE4", rough_lo=0.78, rough_hi=0.88, ao_dist=1.8),
    "clay_floor": make_white_model_clay_material("clay_floor", hex_color="#E7E5DF", rough_lo=0.58, rough_hi=0.70, ao_dist=0.55),
    "clay_steel": make_white_model_clay_material("clay_steel", hex_color="#DCDAD4", rough_lo=0.45, rough_hi=0.60, ao_dist=0.85, metallic=0.18),
    "clay_white_equip": make_white_model_clay_material("clay_white_equip", hex_color="#EAE8E2", rough_lo=0.66, rough_hi=0.78, ao_dist=0.65),
    "stainless": make_simple_pbr_material("mep_stainless", "#C5CDD5", metallic=0.92, rough_lo=0.18, rough_hi=0.28),
    "dark_steel": make_simple_pbr_material("mep_dark_steel", "#1E242D", metallic=0.78, rough_lo=0.34, rough_hi=0.46),
    "copper": make_simple_pbr_material("mep_copper_bus", "#BA6F3C", metallic=0.95, rough_lo=0.18, rough_hi=0.26),
    "orange_hv": make_simple_pbr_material("mep_orange_hv", "#C65014", metallic=0.28, rough_lo=0.28, rough_hi=0.38, coat_weight=0.25),
    "blue_band": make_simple_pbr_material("mep_blue_band", "#1E66A8", metallic=0.45, rough_lo=0.24, rough_hi=0.34, coat_weight=0.25),
    "red_band": make_simple_pbr_material("mep_red_band", "#A42525", metallic=0.45, rough_lo=0.24, rough_hi=0.34, coat_weight=0.25),
    "glass": make_glass_material("arch_containment_glass"),
  }

  col_site = _ensure_collection("01_SiteMaquette")
  col_hall = _ensure_collection("02_MainHallWhiteModel")
  col_ext = _ensure_collection("03_ExteriorPlantPBR")
  col_int = _ensure_collection("04_InteriorHeroPBR")

  protos = {
    "chiller": load_pdk_glb_prototype(glb_dir / "carrier-30xv-500t-air-chiller.glb", "chiller"),
    "megapack": load_pdk_glb_prototype(glb_dir / "tesla-megapack-2xl-bess.glb", "megapack"),
    "solar": load_pdk_glb_prototype(glb_dir / "solar-smt130-mobile-turbine.glb", "solar"),
    "cat": load_pdk_glb_prototype(glb_dir / "cat-3516e-3000kw-genset.glb", "cat"),
    "sm48u": load_pdk_glb_prototype(glb_dir / "supermicro-48u-dlc2-rack.glb", "sm48u"),
    "gb200": load_pdk_glb_prototype(glb_dir / "nvidia-gb200-nvl72-rack.glb", "gb200"),
    "sn5600": load_pdk_glb_prototype(glb_dir / "nvidia-sn5600-switch.glb", "sn5600"),
    "xdu1350": load_pdk_glb_prototype(glb_dir / "vertiv-liebert-xdu1350-cdu.glb", "xdu1350"),
    "crah": load_pdk_glb_prototype(glb_dir / "vertiv-liebert-cw-300kw-crah.glb", "crah"),
  }

  _build_site_maquette(spec, mats, col_site)
  sec_roof = _build_main_hall_architecture(spec, mats, col_hall)
  _build_trestle_and_exterior_pbr(spec, protos, mats, col_ext)
  _build_interior_white_and_hero_pbr(spec, protos, mats, col_int)
  cam, tgt = _create_camera()

  rendered: dict[str, object] = {}
  shots = [s for s in _SHOT_SPECS if not shot_filter or s["id"] == shot_filter]
  if mode == "stills":
    for s in shots:
      _set_shot_pose(cam, tgt, sec_roof, s, 0.72)
      out_png = out_dir / f"{s['id']}.png"
      out_png.parent.mkdir(parents=True, exist_ok=True)
      bpy.context.scene.render.filepath = str(out_png)
      bpy.ops.render.render(write_still=True)
      rendered[s["id"]] = str(out_png)
  else:
    for s in shots:
      frames_dir = out_dir / "frames" / s["id"]
      frames_dir.mkdir(parents=True, exist_ok=True)
      n_frames = int(s["frames"])
      for fi in range(n_frames):
        frame_file = frames_dir / f"frame_{fi:04d}.png"
        if frame_file.is_file() and frame_file.stat().st_size > 100_000:
          continue
        u = fi / max(1, n_frames - 1)
        _set_shot_pose(cam, tgt, sec_roof, s, u)
        bpy.context.scene.render.filepath = str(frame_file)
        bpy.ops.render.render(write_still=True)
      rendered[s["id"]] = {"frames_dir": str(frames_dir), "frames": n_frames}
  return rendered


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser()
  p.add_argument("--spec", required=True)
  p.add_argument("--glb-dir", required=True)
  p.add_argument("--out-dir", required=True)
  p.add_argument("--mode", choices=["stills", "anim"], default="stills")
  p.add_argument("--shot", default="")
  p.add_argument("--samples", type=int, default=48)
  p.add_argument("--width", type=int, default=1920)
  p.add_argument("--height", type=int, default=1080)
  p.add_argument("--report", required=True)
  args = p.parse_args(argv)
  res = run(
    Path(args.spec),
    Path(args.glb_dir),
    Path(args.out_dir),
    mode=args.mode,
    shot_filter=args.shot or None,
    samples=args.samples,
    width=args.width,
    height=args.height,
  )
  Path(args.report).write_text(json.dumps(res, indent=2), encoding="utf-8")
  return 0


if __name__ == "__main__":
  raw_args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
  sys.exit(main(raw_args))
