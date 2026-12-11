"""Blender 5.1 Cycles Metal GPU studio renderer for 4 macro OpenSCAD PDK hero stills."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "showcase" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import bpy
from mathutils import Vector

from texsys_showcase.blender_scene_utils import (
  configure_cycles_metal,
  load_pdk_glb_prototype,
  make_simple_pbr_material,
  make_white_model_clay_material,
  spawn_pdk_instance,
)


def _clear_scene() -> None:
  bpy.ops.wm.read_factory_settings(use_empty=True)


def _setup_studio_world() -> None:
  world = bpy.data.worlds.new("StudioWorld")
  bpy.context.scene.world = world
  world.use_nodes = True
  nt = world.node_tree
  nt.nodes.clear()
  out = nt.nodes.new("ShaderNodeOutputWorld")
  bg = nt.nodes.new("ShaderNodeBackground")
  bg.inputs["Color"].default_value = (0.78, 0.79, 0.81, 1.0)
  bg.inputs["Strength"].default_value = 0.65
  nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def _add_area_light(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, color=(1.0, 0.98, 0.95)) -> None:
  ld = bpy.data.lights.new(name=name, type="AREA")
  ld.energy = energy
  ld.size = size
  ld.color = color
  lo = bpy.data.objects.new(name, ld)
  lo.location = Vector(loc)
  direction = Vector(target) - Vector(loc)
  lo.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
  bpy.context.scene.collection.objects.link(lo)


def _add_studio_backdrop(center: tuple[float, float, float], scale: float) -> None:
  # Architectural matte studio sweep floor in warm white clay
  bpy.ops.mesh.primitive_plane_add(size=scale * 8.0, location=(center[0], center[1], -0.002))
  floor = bpy.context.active_object
  floor.name = "StudioFloor"
  floor.data.materials.append(make_white_model_clay_material("studio_floor_clay", hex_color="#EFECE6", rough_lo=0.72, rough_hi=0.84, ao_dist=1.2))


def _add_pedestal(cx: float, cy: float, w: float, d: float, h: float) -> None:
  bpy.ops.mesh.primitive_cube_add(size=1.0, location=(cx, cy, h * 0.5))
  ped = bpy.context.active_object
  ped.scale = (w, d, h)
  bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
  # Subtle bevel for crisp studio edge catchlights
  bev = ped.modifiers.new("Bevel", "BEVEL")
  bev.width = 0.012
  bev.segments = 2
  ped.data.materials.append(make_simple_pbr_material("pedestal_slate", "#272C34", metallic=0.35, rough_lo=0.45, rough_hi=0.58))


def _aim_camera(loc: tuple[float, float, float], target: tuple[float, float, float], *, lens: float = 55.0, dof_fstop: float = 5.6) -> None:
  cam_data = bpy.data.cameras.new("HeroCam")
  cam_data.lens = lens
  cam_data.clip_start = 0.05
  cam_data.clip_end = 500.0
  cam_obj = bpy.data.objects.new("HeroCam", cam_data)
  cam_obj.location = Vector(loc)
  direction = Vector(target) - Vector(loc)
  cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
  cam_data.dof.use_dof = True
  cam_data.dof.focus_distance = direction.length
  cam_data.dof.aperture_fstop = dof_fstop
  bpy.context.scene.collection.objects.link(cam_obj)
  bpy.context.scene.camera = cam_obj


def render_still_set(glb_dir: Path, out_dir: Path, *, samples: int, width: int, height: int) -> dict[str, str]:
  outputs: dict[str, str] = {}

  # 1. Compute Stills: 3 Supermicro 4U DLCs on studio plinth + Supermicro 48U DLC-2 (front + 160° rear) + GB200 NVL72
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=0.15)
  _setup_studio_world()
  _add_studio_backdrop((2.1, 0.2, 0.0), 6.0)
  for slug, x0, y0, rz in (
    ("supermicro-48u-dlc2-rack", 0.0, 0.65, 0.0),
    ("supermicro-48u-dlc2-rack", 1.95, 2.12, 165.0),
    ("nvidia-gb200-nvl72-rack", 2.55, 0.72, 0.0),
    ("nvidia-gb300-nvl72-rack", 3.55, 0.76, 0.0),
  ):
    proto = load_pdk_glb_prototype(glb_dir / f"{slug}.glb", f"{slug}_{int(x0*10)}")
    spawn_pdk_instance(proto, f"{slug}_{int(x0*10)}", location=(x0, y0, 0.0), rot_z_deg=rz)

  ped_h = 0.48
  for idx, slug in enumerate(("supermicro-4u-hgx-h100-dlc", "supermicro-4u-hgx-h200-dlc", "supermicro-4u-hgx-b200-dlc")):
    px = 0.25 + idx * 0.92
    _add_pedestal(px + 0.225, -0.42, 0.68, 1.18, ped_h)
    proto = load_pdk_glb_prototype(glb_dir / f"{slug}.glb", slug)
    spawn_pdk_instance(proto, slug, location=(px, -0.88, ped_h), rot_z_deg=-10.0)

  _add_area_light("KeySoftbox", (6.5, -5.5, 5.8), (1.8, 0.4, 0.9), energy=1400.0, size=5.0, color=(1.0, 0.97, 0.92))
  _add_area_light("FillSoftbox", (-4.8, -3.6, 3.6), (1.8, 0.4, 0.9), energy=520.0, size=6.0, color=(0.90, 0.95, 1.0))
  _add_area_light("RimOverhead", (1.8, 4.8, 4.4), (1.8, 0.5, 1.0), energy=650.0, size=4.5, color=(0.95, 0.98, 1.0))
  _aim_camera((4.85, -5.25, 2.55), (1.85, 0.35, 1.05), lens=38.0, dof_fstop=9.0)
  out1 = out_dir / "01-hero-supermicro-4u-and-48u-dlc2.png"
  bpy.context.scene.render.filepath = str(out1)
  bpy.ops.render.render(write_still=True)
  outputs["compute"] = str(out1)

  # 2. Cooling Stills: Carrier 30XV 20-Fan Chiller + Vertiv Liebert CW 300kW CRAH + Vertiv XDU1350 CDU
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=0.10)
  _setup_studio_world()
  _add_studio_backdrop((6.6, 0.4, 0.0), 14.0)
  proto_ch = load_pdk_glb_prototype(glb_dir / "carrier-30xv-500t-air-chiller.glb", "carrier30xv")
  spawn_pdk_instance(proto_ch, "carrier30xv", location=(0.0, 1.8, 0.0))
  proto_cw = load_pdk_glb_prototype(glb_dir / "vertiv-liebert-cw-300kw-crah.glb", "vertiv_cw")
  spawn_pdk_instance(proto_cw, "vertiv_cw", location=(2.2, -2.0, 0.0))
  proto_xdu = load_pdk_glb_prototype(glb_dir / "vertiv-liebert-xdu1350-cdu.glb", "vertiv_xdu")
  spawn_pdk_instance(proto_xdu, "vertiv_xdu", location=(6.6, -2.1, 0.0))

  _add_area_light("KeySoftbox", (16.0, -14.0, 14.0), (5.5, 0.2, 1.2), energy=12000.0, size=14.0, color=(1.0, 0.97, 0.92))
  _add_area_light("FillSoftbox", (-8.0, -10.0, 9.0), (5.5, 0.2, 1.2), energy=4200.0, size=12.0, color=(0.88, 0.94, 1.0))
  _add_area_light("RimLight", (6.0, 12.0, 10.0), (5.5, 0.5, 1.2), energy=5500.0, size=10.0, color=(0.95, 0.98, 1.0))
  _aim_camera((16.0, -14.8, 7.6), (5.8, 0.4, 1.2), lens=44.0, dof_fstop=11.0)
  out2 = out_dir / "02-hero-carrier-30xv-and-vertiv-cooling.png"
  bpy.context.scene.render.filepath = str(out2)
  bpy.ops.render.render(write_still=True)
  outputs["cooling"] = str(out2)

  # 3. Power Stills: Solar SMT-130 Mobile Turbine + CAT 3516E Corrugated Genset + Tesla Megapack 2 XL
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=0.05)
  _setup_studio_world()
  _add_studio_backdrop((13.0, 0.5, 0.0), 22.0)
  proto_st = load_pdk_glb_prototype(glb_dir / "solar-smt130-mobile-turbine.glb", "solar_smt130")
  spawn_pdk_instance(proto_st, "solar_smt130", location=(0.0, 2.2, 0.0))
  proto_cat = load_pdk_glb_prototype(glb_dir / "cat-3516e-3000kw-genset.glb", "cat3516e")
  spawn_pdk_instance(proto_cat, "cat3516e", location=(1.2, -3.8, 0.0))
  proto_mp = load_pdk_glb_prototype(glb_dir / "tesla-megapack-2xl-bess.glb", "megapack")
  spawn_pdk_instance(proto_mp, "megapack", location=(15.5, -3.4, 0.0))

  _add_area_light("KeySoftbox", (30.0, -24.0, 22.0), (13.0, 0.0, 2.2), energy=34000.0, size=22.0, color=(1.0, 0.96, 0.90))
  _add_area_light("FillSoftbox", (-14.0, -18.0, 14.0), (13.0, 0.0, 2.2), energy=12000.0, size=20.0, color=(0.88, 0.94, 1.0))
  _add_area_light("RimLight", (13.0, 22.0, 16.0), (13.0, 0.5, 2.2), energy=14000.0, size=18.0, color=(0.95, 0.98, 1.0))
  _aim_camera((32.5, -26.5, 12.8), (12.8, -0.2, 2.2), lens=42.0, dof_fstop=11.0)
  out3 = out_dir / "03-hero-power-solar-cat-megapack.png"
  bpy.context.scene.render.filepath = str(out3)
  bpy.ops.render.render(write_still=True)
  outputs["power"] = str(out3)

  # 4. Macro Switch Still: NVIDIA Spectrum-4 SN5600 64-Port 800G OSFP Switch closeup
  _clear_scene()
  configure_cycles_metal(samples=samples, width=width, height=height, exposure=0.20)
  _setup_studio_world()
  _add_studio_backdrop((0.22, 0.35, 0.0), 2.5)
  _add_pedestal(0.22, 0.36, 0.52, 0.80, 0.06)
  proto_sw = load_pdk_glb_prototype(glb_dir / "nvidia-sn5600-switch.glb", "sn5600")
  spawn_pdk_instance(proto_sw, "sn5600", location=(0.0, 0.0, 0.06))

  _add_area_light("KeySoftbox", (1.2, -1.3, 1.1), (0.22, 0.25, 0.10), energy=140.0, size=1.4, color=(1.0, 0.98, 0.95))
  _add_area_light("FillSoftbox", (-1.1, -0.9, 0.8), (0.22, 0.25, 0.10), energy=55.0, size=1.4, color=(0.88, 0.94, 1.0))
  _add_area_light("RimLight", (0.22, 1.4, 0.85), (0.22, 0.30, 0.10), energy=70.0, size=1.2)
  _aim_camera((0.72, -0.72, 0.34), (0.21, 0.16, 0.095), lens=62.0, dof_fstop=9.0)
  out4 = out_dir / "04-hero-sn5600-switch-macro.png"
  bpy.context.scene.render.filepath = str(out4)
  bpy.ops.render.render(write_still=True)
  outputs["switch"] = str(out4)

  _ = math.pi
  return outputs


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser()
  parser.add_argument("--glb-dir", required=True)
  parser.add_argument("--out-dir", required=True)
  parser.add_argument("--samples", type=int, default=64)
  parser.add_argument("--width", type=int, default=1920)
  parser.add_argument("--height", type=int, default=1080)
  parser.add_argument("--report", required=True)
  args = parser.parse_args(argv)
  res = render_still_set(
    Path(args.glb_dir),
    Path(args.out_dir),
    samples=args.samples,
    width=args.width,
    height=args.height,
  )
  Path(args.report).write_text(json.dumps(res, indent=2), encoding="utf-8")
  return 0


if __name__ == "__main__":
  raw_args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
  sys.exit(main(raw_args))
