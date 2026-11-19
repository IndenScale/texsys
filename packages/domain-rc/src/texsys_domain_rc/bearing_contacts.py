"""Extract vertical bearing contacts from a selected orthogonal installation."""

import math

from texsys.evidence import canonical_digest, file_digest

from .netlist import _table, _text
from .usd_geometry import open_scene, world_box

CONTACT_TOLERANCE_M = 1e-6


def _covers(outer, inner):
  return all(outer[0][axis] - CONTACT_TOLERANCE_M <= inner[0][axis]
             and inner[1][axis] <= outer[1][axis] + CONTACT_TOLERANCE_M for axis in (0, 1))


def _at_level(first, second):
  return abs(first - second) <= CONTACT_TOLERANCE_M


def bearing_contacts(scene, selection):
  """Full bearing of one pad under its specified asset on a single receiving zone."""
  if type(selection.get("schema_version")) is not int or selection["schema_version"] != 1 or selection.get("kind") != "bearing-layout":
    raise ValueError("Expected a version 1 bearing-layout.")
  stage = open_scene(scene)
  root = stage.GetDefaultPrim()
  frame, digest = _text(root.GetCustomDataByKey("frame")), file_digest(scene)
  report = {"schema_version": 1, "kind": "bearing-contacts", "domain": "structural", "frame": frame,
            "scene_digest": digest, "selection_digest": canonical_digest(selection), "contacts": {}, "unresolved": []}
  if (frame, digest) != (selection.get("frame"), selection.get("scene_digest")):
    report["unresolved"].append({"reason": "layout-baseline-mismatch"})
    return report
  assets, zones, pads = (_table(selection[key]) for key in ("assets", "zones", "pads"))
  paths = [*assets.values(), *zones.values(), *(p["prim"] for p in pads.values())]
  if len(set(assets) | set(zones) | set(pads)) != len(paths) or len(set(paths)) != len(paths):
    raise ValueError("Bearing roles require distinct identifiers and scene objects.")
  boxes = {}
  for key, path in {**assets, **zones, **{k: p["prim"] for k, p in pads.items()}}.items():
    prim = stage.GetPrimAtPath(_text(path))
    if prim and prim.GetPath().HasPrefix(root.GetPath()):
      boxes[key] = world_box(prim)
    else:
      report["unresolved"].append({"object": key, "reason": "missing-selected-object"})
  for pad, row in sorted(pads.items()):
    asset = _text(row["asset"])
    if asset not in assets:
      raise ValueError(f"Unknown supported asset on pad {pad}.")
    if asset not in boxes or pad not in boxes:
      continue
    bounds, body = boxes[pad], boxes[asset]
    matches = [zone for zone in sorted(zones) if zone in boxes and _at_level(bounds[0][2], boxes[zone][1][2])
               and all(min(bounds[1][i], boxes[zone][1][i]) > max(bounds[0][i], boxes[zone][0][i])
                       for i in (0, 1))]
    if (not _at_level(body[0][2], bounds[1][2]) or not _covers(body, bounds)
        or len(matches) != 1 or not _covers(boxes[matches[0]], bounds) or zones.keys() - boxes.keys()):
      report["unresolved"].append({"pad": pad, "asset": asset, "candidate_zones": matches, "reason": "unconfirmed-bearing-contact"})
      continue
    zone, = matches
    level = boxes[zone][1][2]
    area = math.prod(bounds[1][axis] - bounds[0][axis] for axis in (0, 1))
    if not math.isfinite(area) or area <= 0:
      raise ValueError(f"Invalid bearing area on pad {pad}.")
    report["contacts"][pad] = {"asset": asset, "zone": zone, "area_m2": area,
                               "contact_xyz_m": [[*corner[:2], level] for corner in bounds]}
  return report
