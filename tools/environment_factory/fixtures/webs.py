"""Intersect the evidence for a contact in a web between two apertures. No drawing-name exceptions."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import floor, ceil, sqrt
from itertools import combinations
import re
import numpy as np
import pyclipper as pc
from scipy.spatial import cKDTree
from shapely import STRtree
from shapely.geometry import Point, LineString

from fixture_paths import Outside, require, fingerprint
from register_sheet import fit, MATRICES

MIN_CAD_UM = 800
RASTER_FLOOR_UM = 700
TRUNCATE = 24
RESERVE_UM = 10


def label(stem):
  # Acquisition metadata associates corresponding plans. It cannot nominate a usable pad.
  return re.sub(r"[^a-z0-9]", "", re.sub(r"(?i)(?:\.dwg|[-_ ]model)[. ]*$", "", stem.strip(". ")).lower())


def match(primary, stems, records, only=False):
  names = [k for k, v in stems.items() if label(v) == label(primary)]
  if not names and len(stems) == 1 and only:
    names = list(stems)
  require(len(names) == 1, "no_unambiguous_companion")
  require(names[0] in records, "unavailable_companion")
  return names[0]


def same_site(view, panel):
  if view is panel:
    return [(np.eye(2, dtype=int), {i: i for i in range(len(view.centers))})]
  tree = cKDTree(view.centers - view.origin)
  out = []
  for matrix in MATRICES:
    search = (panel.centers - panel.origin) @ matrix
    dist, index = tree.query(search)
    keep = dist < 0.11
    if int(keep.sum()) < max(9, len(panel.centers) * 0.84):
      continue
    pairs = dict(zip(np.flatnonzero(keep).tolist(), index[keep].tolist(), strict=True))
    if len(set(pairs.values())) == len(pairs):
      out.append((matrix, pairs))
  require(out, "inconsistent_cad_views")
  return [r for r in out if len(r[1]) >= max(len(t[1]) for t in out) - 1]


def choose_fit(view, sheets, selected):
  result = fit(view, sheets[selected])
  require(result and len(result[0].members) >= 0.84 * len(view.centers), "insufficient_pdf_matches")
  for key, sheet in sheets.items():
    if key == selected or sheet.seal == sheets[selected].seal:
      continue
    alternative = fit(view, sheet)
    if alternative:
      require(len(alternative[0].members) <= len(result[0].members) + 1, "different_sheet_stronger_match")
  return result


def int_path(ring, positive):
  points = [(round(x * 1e5), round(y * 1e5)) for x, y in ring.coords[:-1]]
  require(len(set(points)) >= 3, "integer_ring_degenerate")
  if pc.Orientation(points) != positive:
    points.reverse()
  return points


def paths(face):
  a = int_path(face.exterior, True)
  holes = [int_path(j, False) for j in face.interiors]
  return [a, *holes]


def envelope(outline, distance):
  step = pc.PyclipperOffset(2.0, 20)
  step.AddPaths(outline, pc.JT_ROUND, pc.ET_CLOSEDPOLYGON)
  return step.Execute(-ceil(distance * 1e5))


def internal(seq, pt):
  point = tuple(round(float(t) * 1e5) for t in pt)
  winding = 0
  for r in seq:
    n = pc.PointInPolygon(point, r)
    if n < 0:
      return False
    winding += n
  return winding % 2 == 1


@dataclass
class Check:
  view: object
  maps: list
  correspondence: list
  rings: list
  reduced: list


def at_pixels(f, xy, frame):
  pixel = f.pixels(xy)
  px, py = map(round, pixel)
  h, w = f.sheet.distance.shape
  if not (0 <= px < w and 0 <= py < h):
    return 0
  # Distance to a black pixel centre, less rounding, pixel extent, and observed registration residual.
  residual = np.linalg.norm(pixel - [px, py]) + sqrt(0.5)
  free = (float(f.sheet.distance[py, px]) - residual) / f.scale - f.error
  return max(0, floor(free * 1000 * frame.scale))


def bracket(f, v, i, j):
  if i not in f.members or j not in f.members:
    return False
  # There must be printed edges facing the bridge from BOTH square openings.
  start, end = v.centers[[i, j]] - v.origin
  steps = np.linspace(0.306, 0.437, 24)[:, None]
  for a, b in [(start, end), (end, start)]:
    xy = np.rint(f.pixels(a + (b - a) * steps)).astype(int)
    height, width = f.sheet.distance.shape
    if not np.all((xy[:, 0] >= 0) & (xy[:, 0] < width) & (xy[:, 1] >= 0) & (xy[:, 1] < height)):
      return False
    if np.min(f.sheet.distance[xy[:, 1], xy[:, 0]]) > 0:
      return False
  return True


def center(checks, i, j, point, tree, edges):
  worst = 10**9
  scan = 10**9
  for check in checks:
    v = check.view
    for matrix, correspondence in check.maps:
      require(i in correspondence and j in correspondence, "missing_matching_window")
      a, b = correspondence[i], correspondence[j]
      p = point @ matrix
      xy = p + v.origin
      x = Point(xy)
      require(v.face.contains(x) and internal(check.rings, xy), "outside_solid")
      # The segment between the two window centres may cross only one strip of material.
      cut = v.face.intersection(LineString(v.centers[[a, b]]))
      require(
        isinstance(cut, LineString)
        and not cut.is_empty
        and cut.distance(x) < 0.12
        and 2.2 <= cut.length * v.scale <= 6.5,
        "discontinuous_web",
      )
      k = int(tree.nearest(x))
      clearance = min(float(x.distance(v.face.boundary)), float(x.distance(edges[k])))
      mm = floor(round(clearance * v.scale * 1000, 6)) - RESERVE_UM
      require(mm >= MIN_CAD_UM, "drawing_clearance")
      require(internal(check.reduced, xy), "integer_clip_veto")
      worst = min(mm, worst)
      for view in check.correspondence:
        require(bracket(view, v, a, b), "no_paired_edges")
        scan = min(at_pixels(view, p, v), scan)
        require(scan >= RASTER_FLOOR_UM, "raster_clearance")
  return worst, scan


def diverse(records, capacity):
  if len(records) <= capacity:
    return sorted(records)
  points = sorted(records)
  cloud = np.asarray([t[:2] for t in points], dtype=np.int64)
  delta = np.maximum(1, np.ptp(cloud, axis=0))
  # Distance on independent axes avoids systematically dropping the short side of a long workpiece.
  scaled = cloud * 10**6 // delta
  metric = (scaled**2).sum(axis=1)
  indices = []
  for _ in range(capacity):
    j = int(np.argmax(metric))
    indices.append(j)
    loss = ((scaled - scaled[j]) ** 2).sum(axis=1)
    metric = loss if len(indices) == 1 else np.minimum(metric, loss)
  return sorted(points[i] for i in indices)


def landmarks(doc, sheets, selected):
  edges = [*doc.lines, *doc.forbidden]
  tree = STRtree(edges)
  primary = doc.panels[0]
  checks = []
  summary = []
  require(selected in sheets, "missing_plan_projection")
  for view in doc.panels:
    matched = choose_fit(view, sheets, selected)
    maps = same_site(view, primary)
    outline = paths(view.face)
    reduced = envelope(outline, (MIN_CAD_UM + 5) / 1000 / view.scale)
    checks.append(Check(view, maps, matched, outline, reduced))
    summary.append(
      dict(cad=[dict(transform=m.tolist(), matches=len(q)) for m, q in maps], paper=[s.report() for s in matched])
    )
  counts = Counter()
  trace = {}
  for i, j in combinations(range(len(primary.centers)), 2):
    a, b = primary.centers[[i, j]]
    distance = np.linalg.norm(a - b)
    if not 18.8 <= distance <= 19.25:
      continue
    target = np.rint(np.round(primary.local((a + b) * 0.5) * 100, 7)).astype(int) * 10
    point = target / (1000 * primary.scale)
    try:
      c, s = center(checks, i, j, point, tree, edges)
    except Outside as exc:
      counts[str(exc)] += 1
      continue
    k = (int(target[0]), int(target[1]))
    require(k not in trace, "duplicate_physical_web")
    trace[k] = (c, s, i, j)
    counts["reconciled"] += 1
  basis = sorted([x, y, *r] for (x, y), r in trace.items())
  selected_points = diverse(basis, TRUNCATE)
  return dict(
    projections=summary,
    checks=dict(counts),
    receipt=fingerprint(basis),
    matches=selected_points,
    omitted=len(basis) - len(selected_points),
  )
