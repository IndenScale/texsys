"""PB-03: OpenUSD Multi-Candidate VariantSet & Multi-Scenario SubLayer Composer.

References real repository SimReady OpenUSD assets (``aidc-steel-hall-36x24x9.usda`` and
PDK ``visual.usda`` modules) once under ``/World``, switching candidates via
``VariantSet("designCandidate")`` and authoring non-destructive ``scenarios/<id>.usda``
SubLayers with ``TimeSamples`` and ``visualPurpose = "callout"``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.geometry import (
  BREP_ERR_PROVENANCE_MISMATCH,
  REPRESENTATION_ENGINEERING_BREP,
  REPRESENTATION_PROMO_MESH,
)
from texsys.pyramid_trace import validate_pyramid_trace
from texsys.usd_brep import encode_sdl_token

DESIGN_CANDIDATE_VARIANT_SET = "designCandidate"
REPO_ROOT = Path(__file__).resolve().parents[2]


class PyramidUsdExportError(ValueError):
  def __init__(self, message: str, *, code: str = BREP_ERR_PROVENANCE_MISMATCH) -> None:
    super().__init__(message)
    self.code = code


def export_pyramid_space_usd(
  trace: dict[str, Any],
  output_usda: Path,
  *,
  include_scenario_sublayers: bool = True,
  default_scenario: str | None = None,
) -> dict[str, Any]:
  validate_pyramid_trace(trace)

  for cand in trace["candidates"]:
    for rt in cand.get("routes") or []:
      if rt.get("representation") == REPRESENTATION_PROMO_MESH:
        raise PyramidUsdExportError(
          f"Blocked promo_mesh leakage on engineering route {rt.get('net_id')!r} in {cand['candidate_id']!r}.",
          code=BREP_ERR_PROVENANCE_MISMATCH,
        )

  out = output_usda.expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  scenarios_dir = out.parent / "scenarios"
  if include_scenario_sublayers:
    scenarios_dir.mkdir(parents=True, exist_ok=True)
  if out.exists():
    out.unlink()

  base_layer_path = out.with_name(f"{out.stem}_base.usda")
  if base_layer_path.exists():
    base_layer_path.unlink()

  base_stage = Usd.Stage.CreateNew(str(base_layer_path))
  UsdGeom.SetStageUpAxis(base_stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(base_stage, 1.0)
  world = UsdGeom.Xform.Define(base_stage, "/World")
  base_stage.SetDefaultPrim(world.GetPrim())
  world_prim = world.GetPrim()
  world_prim.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(str(trace.get("source_digest") or ""))
  world_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(REPRESENTATION_ENGINEERING_BREP)
  world_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)

  # Mount existing SimReady Steel Hall reference on /World/Shell
  shell_rel = (trace.get("structure") or {}).get("shell_usd")
  if shell_rel:
    shell_abs = (REPO_ROOT / shell_rel).resolve()
    shell_prim = base_stage.DefinePrim("/World/Shell", "Xform")
    if shell_abs.is_file():
      shell_prim.GetReferences().AddReference(str(shell_abs))
    shell_prim.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set("AidcHall.Shell")

  UsdGeom.Xform.Define(base_stage, "/World/Equipment")
  UsdGeom.Xform.Define(base_stage, "/World/Routes")

  # Shared Equipment referencing real PDK visual.usda assets (zero duplication across candidates!)
  for eq in trace.get("equipment") or []:
    ident = f"AidcHall.{eq['id']}"
    ppath = f"/World/Equipment/{encode_sdl_token(ident)}"
    xf = UsdGeom.Xform.Define(base_stage, ppath)
    xf.AddTranslateOp().Set(Gf.Vec3d(float(eq["x"]) - 0.5 * float(eq["w"]), float(eq["y"]) - 0.5 * float(eq["d"]), float(eq["z"])))
    if float(eq.get("rot_z_deg", 0.0)) != 0.0:
      xf.AddRotateZOp().Set(float(eq["rot_z_deg"]))
    prim = xf.GetPrim()
    prim.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(ident)
    prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(REPRESENTATION_ENGINEERING_BREP)
    prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
    if eq.get("visual_usd"):
      v_abs = (REPO_ROOT / str(eq["visual_usd"])).resolve()
      if v_abs.is_file():
        prim.GetReferences().AddReference(str(v_abs))
    vp = prim.GetVariantSets().AddVariantSet("visualPurpose")
    for p in ("context", "callout", "walkthrough", "hero_render"):
      vp.AddVariant(p)
    vp.SetVariantSelection("hero_render")

  vset = world_prim.GetVariantSets().AddVariantSet(DESIGN_CANDIDATE_VARIANT_SET)
  disc_colors = {"tcs": (0.04, 0.55, 0.85), "fws": (0.06, 0.58, 0.52), "electrical": (0.88, 0.54, 0.08), "hvac": (0.16, 0.66, 0.34), "drainage": (0.48, 0.25, 0.85)}

  candidate_ids: list[str] = []
  for cand in trace["candidates"]:
    cid = str(cand["candidate_id"])
    candidate_ids.append(cid)
    vset.AddVariant(cid)
    vset.SetVariantSelection(cid)
    with vset.GetVariantEditContext():
      world_prim.CreateAttribute("texsys:candidateDigest", Sdf.ValueTypeNames.String, custom=True).Set(str(cand["input_digest"]))
      for rt in cand["routes"]:
        ident = f"AidcHall.net.{rt['net_id']}"
        rt_root = f"/World/Routes/{encode_sdl_token(ident)}"
        rt_prim = UsdGeom.Xform.Define(base_stage, rt_root).GetPrim()
        rt_prim.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(ident)
        rt_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(REPRESENTATION_ENGINEERING_BREP)
        rt_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
        rt_prim.CreateAttribute("texsys:ubendCount", Sdf.ValueTypeNames.Int, custom=True).Set(int(rt.get("ubend_count", 0)))
        vp = rt_prim.GetVariantSets().AddVariantSet("visualPurpose")
        for p in ("context", "callout", "walkthrough", "hero_render"):
          vp.AddVariant(p)
        vp.SetVariantSelection("context")

        pts = [tuple(float(v) for v in p) for p in rt["waypoints"]]
        ew, eh = float(rt.get("effective_width_m", 0.16)), float(rt.get("effective_height_m", 0.16))
        col = disc_colors.get(rt["discipline"], (0.04, 0.55, 0.85))
        for s_i in range(len(pts) - 1):
          a, b = pts[s_i], pts[s_i + 1]
          if math.dist(a, b) < 1e-4:
            continue
          seg = UsdGeom.Cube.Define(base_stage, f"{rt_root}/Seg_{s_i:02d}")
          seg.CreateSizeAttr(1.0)
          sxf = UsdGeom.Xformable(seg)
          sxf.AddTranslateOp().Set(Gf.Vec3d(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])))
          sxf.AddScaleOp().Set(Gf.Vec3f(max(ew, abs(b[0] - a[0])), max(ew, abs(b[1] - a[1])), max(eh, abs(b[2] - a[2]))))
          seg.CreateDisplayColorAttr([Gf.Vec3f(*col)])

  default_cid = next((c["candidate_id"] for c in trace["candidates"] if c.get("pareto_optimal")), candidate_ids[0])
  vset.SetVariantSelection(default_cid)
  base_stage.Save()

  sublayer_paths: dict[str, str] = {}
  if include_scenario_sublayers:
    for sc in trace["scenarios"]:
      sid = str(sc["scenario_id"])
      sc_path = scenarios_dir / f"{sid}.usda"
      if sc_path.exists():
        sc_path.unlink()
      sc_stage = Usd.Stage.CreateNew(str(sc_path))
      sc_stage.SetStartTimeCode(0.0)
      sc_stage.SetEndTimeCode(14.0)
      sc_stage.OverridePrim("/World").CreateAttribute("texsys:scenarioId", Sdf.ValueTypeNames.String, custom=True).Set(sid)

      failing_targets: set[str] = set()
      moc_samples: list[tuple[float, float]] = []
      chf_samples: list[tuple[float, float, float]] = []
      for cand in trace["candidates"]:
        ev = trace["evaluations"][cand["candidate_id"]].get(sid) or {}
        if ev.get("status") != "pass":
          for d in ev.get("diagnostics") or []:
            if d.get("target"):
              failing_targets.add(str(d["target"]))
          if sid == "S3_moc_water_hammer" and not moc_samples:
            moc_samples = [(float(f["t_s"]), float(f["peak_pressure_kpa_g"])) for f in ev.get("frames") or []]
          elif sid == "S2_grid_outage_10s" and not chf_samples:
            chf_samples = [(float(f["t_s"]), float(f["coldplate_tj_c"]), float(f["chf_margin"])) for f in ev.get("frames") or []]

      for tgt in sorted(failing_targets):
        if tgt.startswith(("TCS-", "FWS-", "BUS-", "DUCT-", "DRAIN-")):
          ppath = f"/World/Routes/{encode_sdl_token(f'AidcHall.net.{tgt}')}"
        else:
          ppath = f"/World/Equipment/{encode_sdl_token(f'AidcHall.{tgt}')}"
        ov = sc_stage.OverridePrim(ppath)
        ov.GetVariantSets().GetVariantSet("visualPurpose").SetVariantSelection("callout")
        ov.CreateAttribute("texsys:faultActive", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
        if moc_samples and tgt == "TCS-SUPPLY-A":
          p_attr = ov.CreateAttribute("texsys:pressureKpa", Sdf.ValueTypeNames.Double, custom=True)
          for ts, val in moc_samples:
            p_attr.Set(val, Usd.TimeCode(ts))
        if chf_samples and tgt == "RACK-A12":
          t_attr = ov.CreateAttribute("texsys:tempC", Sdf.ValueTypeNames.Double, custom=True)
          for ts, tj, _ in chf_samples:
            t_attr.Set(tj, Usd.TimeCode(ts))
      sc_stage.Save()
      sublayer_paths[sid] = str(sc_path)

  root_stage = Usd.Stage.CreateNew(str(out))
  UsdGeom.SetStageUpAxis(root_stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(root_stage, 1.0)
  active_sc = default_scenario or ("S2_grid_outage_10s" if "S2_grid_outage_10s" in sublayer_paths else None)
  sublayers = ([f"./scenarios/{active_sc}.usda"] if active_sc else []) + [f"./{base_layer_path.name}"]
  root_stage.GetRootLayer().subLayerPaths = sublayers
  root_stage.SetDefaultPrim(root_stage.GetPrimAtPath("/World"))
  root_stage.Save()

  return {
    "schema_version": 1, "output_path": str(out), "base_layer_path": str(base_layer_path),
    "variant_set": DESIGN_CANDIDATE_VARIANT_SET, "candidates": candidate_ids,
    "default_candidate": default_cid, "scenario_sublayers": sublayer_paths,
  }
