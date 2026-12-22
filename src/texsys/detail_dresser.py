"""PB-07: SSOT-Driven High-Density Procedural Detail Dresser (L1 SimReady Visual Projection).

Expands SSOT routes and equipment into 3,000+ controlled L1 visual detail instances referencing
existing repository SimReady PDK modules (``shell-mep-hanger``, ``shell-suspension-rod``,
``therm-uqd-quick-disconnect``), snapped flush to real overhead steel beams/slab with
``texsys:representation = "promo_mesh"`` and ``texsys:engineeringValid = false``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.geometry import (
  BREP_ERR_PROVENANCE_MISMATCH,
  REPRESENTATION_ENGINEERING_BREP,
  REPRESENTATION_PROMO_MESH,
  validate_engineering_provenance,
)
from texsys.pyramid_trace import SIMREADY_ASSETS, explore_pyramid_space, load_pyramid_trace
from texsys.usd_brep import encode_sdl_token


@dataclass(frozen=True)
class DressedDetailInstance:
  instance_id: str
  kind: str
  parent_identity: str
  position_xyz: tuple[float, float, float]
  size_xyz: tuple[float, float, float]
  simready_asset: str | None = None
  anchor_top_z_m: float | None = None
  anchor_structure_id: str | None = None
  representation: str = REPRESENTATION_PROMO_MESH
  engineering_valid: bool = False

  def as_dict(self) -> dict[str, Any]:
    return {
      "instance_id": self.instance_id,
      "kind": self.kind,
      "parent_identity": self.parent_identity,
      "position_xyz": [round(v, 4) for v in self.position_xyz],
      "size_xyz": [round(v, 4) for v in self.size_xyz],
      "simready_asset": self.simready_asset,
      "anchor_top_z_m": round(self.anchor_top_z_m, 4) if self.anchor_top_z_m is not None else None,
      "anchor_structure_id": self.anchor_structure_id,
      "representation": self.representation,
      "engineering_valid": self.engineering_valid,
    }


def _overhead_anchor_surface_z(x: float, y: float, route_z: float, beams: list[dict[str, Any]], slab_z: float) -> tuple[float, str]:
  best_z, best_id = slab_z, "SLAB-SOFFIT"
  for b in beams:
    soffit = float(b["top_z_m"]) - float(b["depth_m"])
    if soffit <= route_z + 0.04:
      continue
    hw = 0.5 * float(b["width_m"]) + 0.14
    if b["axis"] == "y":
      if abs(x - float(b["coord_m"])) <= hw and float(b["start_m"]) <= y <= float(b["end_m"]):
        if soffit < best_z:
          best_z, best_id = soffit, str(b["id"])
    else:
      if abs(y - float(b["coord_m"])) <= hw and float(b["start_m"]) <= x <= float(b["end_m"]):
        if soffit < best_z:
          best_z, best_id = soffit, str(b["id"])
  return best_z, best_id


def dress_pyramid_details(
  trace: dict[str, Any],
  *,
  candidate_id: str | None = None,
  hanger_spacing_m: float = 1.60,
) -> dict[str, Any]:
  cands = trace["candidates"]
  cand = (
    next((c for c in cands if c["candidate_id"] == candidate_id), cands[0])
    if candidate_id
    else next((c for c in cands if c.get("pareto_optimal")), cands[0])
  )
  structure = trace["structure"]
  beams = list(structure.get("beams") or [])
  slab_z = float(structure.get("slab_soffit_z_m", 5.40))
  equipment = [e for e in (trace.get("equipment") or []) if not e.get("exterior")]

  instances: list[DressedDetailInstance] = []
  kind_counts: dict[str, int] = {}

  def _add(inst: DressedDetailInstance) -> None:
    instances.append(inst)
    kind_counts[inst.kind] = kind_counts.get(inst.kind, 0) + 1

  for rt in cand["routes"]:
    net_id = str(rt["net_id"])
    parent_id = f"AidcHall.net.{net_id}"
    pts = [tuple(float(v) for v in p) for p in rt["waypoints"]]
    eff_w = float(rt.get("effective_width_m", 0.18))
    eff_h = float(rt.get("effective_height_m", 0.18))
    disc = str(rt.get("discipline", "tcs"))

    hanger_idx = 0
    for s_i in range(len(pts) - 1):
      a, b = pts[s_i], pts[s_i + 1]
      seg_len = math.dist(a, b)
      if seg_len < 0.05:
        continue
      is_horiz = abs(b[2] - a[2]) < 0.25 * seg_len
      if is_horiz and seg_len >= 0.4:
        n_hangers = max(1, int(math.floor(seg_len / hanger_spacing_m)))
        for k in range(1, n_hangers + 1):
          u = k / (n_hangers + 1)
          hx, hy, hz = a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])
          top_z, struct_id = _overhead_anchor_surface_z(hx, hy, hz, beams, slab_z)
          rod_bottom = hz - 0.5 * eff_h - 0.03
          rod_len = max(0.08, top_z - rod_bottom)
          hanger_idx += 1
          _add(
            DressedDetailInstance(
              instance_id=f"{net_id}:hanger:{hanger_idx:03d}", kind="mep_hanger", parent_identity=parent_id,
              position_xyz=(hx, hy, rod_bottom), size_xyz=(0.06, eff_w + 0.18, 0.045),
              simready_asset=SIMREADY_ASSETS["mep-hanger"], anchor_top_z_m=top_z, anchor_structure_id=struct_id,
            )
          )
          for side_idx, side in enumerate((-1.0, 1.0)):
            _add(
              DressedDetailInstance(
                instance_id=f"{net_id}:rod:{hanger_idx:03d}:{side_idx}", kind="suspension_rod", parent_identity=parent_id,
                position_xyz=(hx, hy + side * (0.5 * eff_w + 0.06), rod_bottom + 0.5 * rod_len),
                size_xyz=(0.016, 0.016, rod_len), simready_asset=SIMREADY_ASSETS["suspension-rod"],
                anchor_top_z_m=top_z, anchor_structure_id=struct_id,
              )
            )
          if hanger_idx % 2 == 0:
            _add(
              DressedDetailInstance(
                instance_id=f"{net_id}:brace:{hanger_idx:03d}", kind="seismic_brace", parent_identity=parent_id,
                position_xyz=(hx, hy + 0.22, rod_bottom + 0.5 * rod_len), size_xyz=(0.024, 0.024, rod_len * 1.18),
                simready_asset=SIMREADY_ASSETS["mep-hanger"], anchor_top_z_m=top_z, anchor_structure_id=struct_id,
              )
            )

      if disc in ("tcs", "fws", "drainage"):
        spool_joints = [a, b]
        if seg_len > 2.6:
          for sp in range(1, int(seg_len // 2.4) + 1):
            u = sp / (int(seg_len // 2.4) + 1)
            spool_joints.append((a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])))
        for j_i, jp in enumerate(spool_joints):
          flange_d = eff_h + 0.07
          _add(DressedDetailInstance(instance_id=f"{net_id}:flange:{s_i:02d}:{j_i:02d}", kind="flange_ring", parent_identity=parent_id, position_xyz=jp, size_xyz=(0.036, flange_d, flange_d)))
          bolt_r = 0.42 * flange_d
          for b_i in range(8):
            ang = (2.0 * math.pi * b_i) / 8.0
            _add(DressedDetailInstance(instance_id=f"{net_id}:bolt:{s_i:02d}:{j_i:02d}:{b_i}", kind="flange_bolt", parent_identity=parent_id, position_xyz=(jp[0], jp[1] + bolt_r * math.cos(ang), jp[2] + bolt_r * math.sin(ang)), size_xyz=(0.055, 0.016, 0.016)))
      elif disc == "electrical":
        for t_i in range(1, max(2, int(seg_len // 1.55)) + 1):
          u = t_i / (max(2, int(seg_len // 1.55)) + 1)
          _add(DressedDetailInstance(instance_id=f"{net_id}:tapoff:{s_i:02d}:{t_i:02d}", kind="busway_tapoff", parent_identity=parent_id, position_xyz=(a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2]) - 0.14), size_xyz=(0.34, 0.24, 0.22)))

  for eq in equipment:
    if eq["kind"] != "liquid-rack":
      continue
    parent_id = f"AidcHall.{eq['id']}"
    rx, ry = float(eq["x"]), float(eq["y"])
    for tray_i in range(20):
      tz = 0.26 + tray_i * 0.092
      for port_i, dx_p in enumerate((-0.18, 0.18)):
        _add(
          DressedDetailInstance(
            instance_id=f"{eq['id']}:uqd:{tray_i + 1:02d}:{port_i}", kind="uqd_coupler", parent_identity=parent_id,
            position_xyz=(rx + dx_p, ry + 0.65, tz), size_xyz=(0.028, 0.068, 0.028),
            simready_asset=SIMREADY_ASSETS["uqd"],
          )
        )

  rods = [i for i in instances if i.kind == "suspension_rod"]
  snapped = sum(1 for r in rods if r.anchor_top_z_m is not None and r.anchor_structure_id is not None)
  return {
    "schema_version": 1,
    "candidate_id": cand["candidate_id"],
    "representation": REPRESENTATION_PROMO_MESH,
    "engineering_valid": False,
    "instance_count": len(instances),
    "kind_counts": kind_counts,
    "rod_count": len(rods),
    "snapped_rod_count": snapped,
    "floating_rod_count": len(rods) - snapped,
    "instances": [inst.as_dict() for inst in instances],
  }


def export_dressed_usd(trace: dict[str, Any], output_usda: Path, *, candidate_id: str | None = None) -> dict[str, Any]:
  dressed = dress_pyramid_details(trace, candidate_id=candidate_id)
  out = output_usda.expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  if out.exists():
    out.unlink()

  stage = Usd.Stage.CreateNew(str(out))
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  world = UsdGeom.Xform.Define(stage, "/World")
  stage.SetDefaultPrim(world.GetPrim())

  for ppath in ("/World", "/World/PromoDetails"):
    prim = stage.DefinePrim(ppath, "Xform")
    prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(REPRESENTATION_PROMO_MESH)
    prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)

  by_kind: dict[str, list[dict[str, Any]]] = {}
  for inst in dressed["instances"]:
    by_kind.setdefault(inst["kind"], []).append(inst)

  for kind_name, bucket in sorted(by_kind.items()):
    ip = f"/World/PromoDetails/{encode_sdl_token(kind_name)}"
    pi = UsdGeom.PointInstancer.Define(stage, ip)
    proto = UsdGeom.Cube.Define(stage, f"{ip}/Proto")
    proto.CreateSizeAttr(1.0)
    pi.CreatePrototypesRel().SetTargets([Sdf.Path(f"{ip}/Proto")])
    pi.CreateProtoIndicesAttr([0] * len(bucket))
    pi.CreatePositionsAttr([Gf.Vec3f(*item["position_xyz"]) for item in bucket])
    pi.CreateScalesAttr([Gf.Vec3f(*item["size_xyz"]) for item in bucket])
    prim = pi.GetPrim()
    prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(REPRESENTATION_PROMO_MESH)
    prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
    prim.CreateAttribute("texsys:parentIdentities", Sdf.ValueTypeNames.StringArray, custom=True).Set([item["parent_identity"] for item in bucket])
    if bucket[0].get("simready_asset"):
      prim.CreateAttribute("texsys:simreadyAsset", Sdf.ValueTypeNames.String, custom=True).Set(str(bucket[0]["simready_asset"]))

  stage.Save()
  return {
    "schema_version": 1, "output_path": str(out), "candidate_id": dressed["candidate_id"],
    "representation": REPRESENTATION_PROMO_MESH, "engineering_valid": False,
    "instance_count": dressed["instance_count"], "kind_counts": dressed["kind_counts"],
    "floating_rod_count": dressed["floating_rod_count"],
  }


def verify_dressed_usd_rejected_by_l2(usda_path: Path) -> dict[str, Any]:
  stage = Usd.Stage.Open(str(usda_path.expanduser().resolve()))
  root_prim = stage.GetPrimAtPath("/World/PromoDetails")
  rep = str(root_prim.GetAttribute("texsys:representation").Get() or REPRESENTATION_PROMO_MESH)
  eng_valid = bool(root_prim.GetAttribute("texsys:engineeringValid").Get())
  res = validate_engineering_provenance(rep, operation="l2_collision_check")
  err_code = res.error_code if res is not None else (BREP_ERR_PROVENANCE_MISMATCH if not eng_valid else None)
  return {
    "rejected": err_code == BREP_ERR_PROVENANCE_MISMATCH, "error_code": err_code,
    "representation": rep, "engineering_valid": eng_valid,
    "expected_l2_representation": REPRESENTATION_ENGINEERING_BREP,
  }


def dress_project_simready(project_root: Path, output_usda: Path, *, candidate_id: str | None = None) -> dict[str, Any]:
  root = project_root.expanduser().resolve()
  traces = sorted((root / "build").glob("*.pyrtrace.json")) if (root / "build").is_dir() else []
  if traces:
    trace = load_pyramid_trace(traces[0])
  else:
    intent_files = sorted((root / "src").glob("*.intent.json")) if (root / "src").is_dir() else []
    intent = json.loads(intent_files[0].read_text(encoding="utf-8")) if intent_files else {"project_name": root.name}
    trace = explore_pyramid_space(intent)
  return export_dressed_usd(trace, output_usda, candidate_id=candidate_id)
