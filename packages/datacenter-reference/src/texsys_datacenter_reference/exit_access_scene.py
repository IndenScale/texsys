"""Publish the ramp hardware and site egress surfaces in OpenUSD."""

from pxr import Gf, Sdf, Usd, UsdGeom
from math import hypot

from texsys.targets import TargetResult

from .architecture import ARCH_SCENE
from .cw_network import _pipe_prim
from .equipment_foundation_coordination import SCENE as FEDERATED
from .exit_access import MODEL
from .exit_access_checks import _flat
from .spatial_design import MODELS, artifact, source_path, staged_json

SCENE = "scenes/aidc-exit-access-coordinated.usda"
SPECIALTY = "scenes/aidc-exit-access.usda"


def _mesh(stage, path, key, top, depth, color):
  mesh = UsdGeom.Mesh.Define(stage,path)
  points = [*top,*[(x,y,z-depth) for x,y,z in top]]
  indices = [0,1,2,3, 7,6,5,4, 0,4,5,1, 1,5,6,2, 2,6,7,3, 3,7,4,0]
  mesh.CreatePointsAttr([Gf.Vec3f(*point) for point in points])
  mesh.CreateFaceVertexCountsAttr([4]*6)
  mesh.CreateFaceVertexIndicesAttr(indices)
  mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
  mesh.CreateDoubleSidedAttr(True)
  mesh.CreateDisplayColorAttr([Gf.Vec3f(*color)])
  mesh.GetPrim().CreateAttribute("texsys:identity",Sdf.ValueTypeNames.String).Set(key)


def _subtract_2d(rect, cutouts, eps=1e-4):
  pieces = [rect]
  for cx0, cy0, cx1, cy1 in cutouts:
    nxt = []
    for x0, y0, x1, y1 in pieces:
      if cx1 <= x0 + eps or cx0 >= x1 - eps or cy1 <= y0 + eps or cy0 >= y1 - eps:
        nxt.append((x0, y0, x1, y1))
        continue
      ix0, ix1 = max(x0, cx0), min(x1, cx1)
      iy0, iy1 = max(y0, cy0), min(y1, cy1)
      if ix0 > x0 + eps:
        nxt.append((x0, y0, ix0, y1))
      if x1 > ix1 + eps:
        nxt.append((ix1, y0, x1, y1))
      if iy0 > y0 + eps:
        nxt.append((ix0, y0, ix1, iy0))
      if y1 > iy1 + eps:
        nxt.append((ix0, iy1, ix1, y1))
    pieces = nxt
  return [p for p in pieces if (p[2] - p[0]) >= 6e-3 and (p[3] - p[1]) >= 6e-3]


def _ramps(stage, model, source, preview):
  obsolete = {identity for key in model["ramps"] for identity in (f"RAMP-{key}",key,f"{key}-1",f"{key}-2")}
  for prim in stage.GetPrimAtPath("/AIDC/Architecture").GetChildren():
    if prim.GetAttribute("texsys:identity").Get() in obsolete:
      UsdGeom.Imageable(prim).MakeInvisible()
  ramp_footprints = []
  for name,row in model["ramps"].items():
    path = "/AIDC/ExitAccess/Ramps/"+name.replace("-","_")
    for tag,leaf in row["leaves"].items():
      a = leaf["hinge_xy_m"]
      b = leaf["arc_xy_m"][-1 if row["available"] else 0]
      dx,dy = (v-u for u,v in zip(a,b,strict=True))
      span = hypot(dx,dy)
      offset = row["leaf_thickness_m"]/2
      z = row["inside_m"][2]+row["leaf_height_m"]
      ex,ey = -offset*dy/span,offset*dx/span
      plane = [(a[0]-ex,a[1]-ey,z),(b[0]-ex,b[1]-ey,z),(b[0]+ex,b[1]+ey,z),(a[0]+ex,a[1]+ey,z)]
      key = f"EA-{name}-{tag}"
      _mesh(stage,path+f"/Leaf_{tag}",key,plane,row["leaf_height_m"],(.35,.51,.43) if row["available"] else (.71,.29,.21))
      preview[key] = {"file":source,"path":"door"}
    slab_specs = []
    for i,slab in enumerate(row["slab"],1):
      a,b,c,d = slab["xy_m"]
      west,east = slab["west_z_m"],slab["east_z_m"]
      slab_specs.append((a, b, c, d, west, east))
      ramp_footprints.append((min(a, c), min(b, d), max(a, c), max(b, d)))
      points = [(a,b,west),(c,b,east),(c,d,east),(a,d,west)]
      key = f"EA-{name}-SLAB-{i}"
      _mesh(stage,path+f"/Slab_{i}",key,points,slab["depth_m"],(.64,.67,.67))
      preview[key] = {"file":source,"path":"ramp"}
    for side,curbs in row["curbs"].items():
      for i,curb in enumerate(curbs,1):
        a,b,c,d = curb["xy_m"]
        left,right = curb["west_z_m"],curb["east_z_m"]
        slab_specs.append((a, b, c, d, left, right))
        ramp_footprints.append((min(a, c), min(b, d), max(a, c), max(b, d)))
        top = [(a,b,left),(c,b,right),(c,d,right),(a,d,left)]
        _mesh(stage,path+f"/Curb_{side}_{i}",f"EA-{name}-CURB-{side}-{i}",top,curb["depth_m"],(.74,.73,.68))
    def _surface_z(px, py, pad=0.05):
      best = None
      for sa, sb, sc, sd, wz, ez in slab_specs:
        x0, x1 = min(sa, sc), max(sa, sc)
        y0, y1 = min(sb, sd), max(sb, sd)
        if x0 - pad <= px <= x1 + pad and y0 - pad <= py <= y1 + pad:
          for qx in (px - pad, px, px + pad):
            t = 0.0 if abs(sc - sa) < 1e-9 else max(0.0, min(1.0, (qx - sa) / (sc - sa)))
            z_at = wz + t * (ez - wz)
            best = z_at if best is None else max(best, z_at)
      return best
    from texsys_spatial import Space
    from ._scene_trim import trim_polyline_corners
    post_boxes: list[Space] = []
    for key,rail in row["posts"].items():
      identifier = f"EA-{name}-{key}"
      pts = [tuple(p) for p in rail["points_m"]]
      if len(pts) == 2:
        lo_idx = 0 if pts[0][2] <= pts[1][2] else 1
        hi_idx = 1 - lo_idx
        p_lo, p_hi = pts[lo_idx], pts[hi_idx]
        sz = _surface_z(p_lo[0], p_lo[1])
        z_floor = max(p_lo[2], (sz + 1e-3) if sz is not None else p_lo[2])
        if p_hi[2] - z_floor > 6e-3:
          pts[lo_idx] = (p_lo[0], p_lo[1], z_floor)
      r = rail["diameter_m"] / 2.0
      xs, ys, zs = [p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts]
      post_boxes.append(Space((min(xs) - r, min(ys) - r, min(zs)), (max(xs) + r, max(ys) + r, max(zs))))
      _pipe_prim(stage,path+"/"+key.replace("-","_"),identifier,pts,rail["diameter_m"],(.27,.37,.42),sides=10)
      preview[identifier] = {"file":source,"path":"ramp"}
    for key,rail in row["rails"].items():
      identifier = f"EA-{name}-{key}"
      pts = [tuple(p) for p in rail["points_m"]]
      segs = trim_polyline_corners(pts, rail["diameter_m"] / 2.0, extra_blockers=post_boxes)
      for idx, (pa, pb) in enumerate(segs):
        suffix = "" if idx == 0 else f"_{idx + 1}"
        _pipe_prim(stage,path+"/"+key.replace("-","_")+suffix,identifier,[pa, pb],rail["diameter_m"],(.69,.47,.23),sides=10)
      preview[identifier] = {"file":source,"path":"ramp"}
  return ramp_footprints


def _pavements(stage,model,source,preview,cutouts=()):
  base = "/AIDC/ExitAccess/Site"
  color = (.50,.68,.56)
  placed = list(cutouts)
  def _emit_flat_or_sloped(path, key, corners, thickness, col):
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pieces = _subtract_2d((x0, y0, x1, y1), placed)
    zs = [p[2] for p in corners]
    z_const = abs(max(zs) - min(zs)) < 1e-5
    for idx, (px0, py0, px1, py1) in enumerate(pieces):
      placed.append((px0, py0, px1, py1))
      if z_const:
        top = _flat((px0, py0, px1, py1), zs[0])
      else:
        # bilinear interpolate Z from original quad corners
        def _z(x, y):
          tx = 0.0 if abs(x1 - x0) < 1e-9 else (x - x0) / (x1 - x0)
          ty = 0.0 if abs(y1 - y0) < 1e-9 else (y - y0) / (y1 - y0)
          c_by_xy = {(round(p[0], 5), round(p[1], 5)): p[2] for p in corners}
          z00 = c_by_xy.get((round(x0, 5), round(y0, 5)), zs[0])
          z10 = c_by_xy.get((round(x1, 5), round(y0, 5)), zs[0])
          z11 = c_by_xy.get((round(x1, 5), round(y1, 5)), zs[0])
          z01 = c_by_xy.get((round(x0, 5), round(y1, 5)), zs[0])
          return (1 - tx) * (1 - ty) * z00 + tx * (1 - ty) * z10 + tx * ty * z11 + (1 - tx) * ty * z01
        top = [(px0, py0, _z(px0, py0)), (px1, py0, _z(px1, py0)), (px1, py1, _z(px1, py1)), (px0, py1, _z(px0, py1))]
      suffix = "" if idx == 0 else f"_{idx + 1}"
      _mesh(stage, f"{path}{suffix}", key, top, thickness, col)
  for name,row in model["junctions"].items():
    x,y,z = row["center_m"]
    half = row["width_m"]/2
    top = _flat((x-half,y-half,x+half,y+half),z)
    _emit_flat_or_sloped(base+f"/Junction_{name}", f"{name}-turn", top, row["thickness_m"], color)
  for key,row in model["walkways"].items():
    _emit_flat_or_sloped(base+"/"+key.replace("-","_"), key, row["corners_m"], row["thickness_m"], color)
    side = key.split("-")[0].lower()
    preview[key] = {"file":source,"path":f"sides.{side}"}
  for key,row in model["meeting_areas"].items():
    top = _flat(row["extent_m"],row["elevation_m"])
    _emit_flat_or_sloped(base+"/"+key.replace("-","_"), key, top, model["assumptions"]["paving"]["thickness_m"], (.62,.75,.65))
    preview[key] = {"file":source,"path":f"meeting_areas.{key}"}


def build_exit_access_scene(context):
  model = staged_json(context,MODEL)
  layout = staged_json(context,f"{MODELS}/layout.json")
  source = source_path(context,"exit-access.json").relative_to(context.root).as_posix()
  outputs = []
  for original,target,identity,prior in ((ARCH_SCENE,SPECIALTY,"exit-access-scene",{}),
                                         (FEDERATED,SCENE,"exit-access-coordinated-scene",layout["source_map"])):
    stage = Usd.Stage.Open(str(context.build_path/original))
    if stage is None:
      raise ValueError(f"Could not open {original}.")
    preview = dict(prior)
    ramp_footprints = _ramps(stage,model,source,preview)
    chamber_cutouts = []
    chambers_root = stage.GetPrimAtPath("/AIDC/Storm/Chambers")
    if chambers_root and chambers_root.IsValid():
      from .earthing_delivery import _stage_boxes
      for sp in _stage_boxes(stage, "/AIDC/Storm/Chambers"):
        chamber_cutouts.append((sp.minimum_m[0], sp.minimum_m[1], sp.maximum_m[0], sp.maximum_m[1]))
    _pavements(stage,model,source,preview,cutouts=ramp_footprints + chamber_cutouts)
    file = context.build_path/target
    if not stage.Flatten(False).Export(str(file)):
      raise OSError(f"Could not export {target}.")
    outputs.append(artifact(context,identity,file,preview={"kind":"scene","source_map":preview}))
  return TargetResult("pass",tuple(outputs))
