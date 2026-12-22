"""Read registered switch sites, establish rigid alignments and compare unlabeled row and column partitions."""

from __future__ import annotations
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from itertools import combinations
from math import isfinite
from pathlib import Path
import re
import sys

import numpy as np
from scipy.spatial.distance import cdist
from scipy.optimize import linear_sum_assignment

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped"), str(HERE.parent / "native"), str(HERE.parent / "crossviews")]
from traced import fingerprint, check  # noqa:E402
from texsys.environments.contracts import Outside  # noqa:E402
import circuits  # noqa:E402
import correspondence as qmk  # noqa:E402
from correspondence import require, Missing  # noqa:E402

SITES = re.compile(r"^(?:K|KEY|KS|S|SW|MX)[0-9]")
COLUMNS = ["Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side"]
PITCH = 19050
LIMIT = 500
DEN = 2 * qmk.UNIT


def table(data):
  try:
    rows = csv.reader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    require(next(rows, None) == COLUMNS, "unknown_pos_header")
    index = defaultdict(list)
    for i, row in enumerate(rows):
      require(i < 5000 and len(row) == 7 and row[0] and row[-1] in {"top", "bottom"}, "invalid_pos_row")
      index[row[0]].append(row)
    return dict(index)
  except (csv.Error, UnicodeError) as exc:
    raise Missing("invalid_pos_table") from exc


def site(part, index):
  ref = part["ref"]
  require(len(index.get(ref, [])) == 1, "missing_or_repeated_position")
  _, value, package, x, y, angle, side = index[ref][0]
  require(
    package == part["part"] and value == part["value"] and part["side"] == {"top": "F.Cu", "bottom": "B.Cu"}[side],
    "position_identity_disagreement",
  )
  require(all(re.fullmatch(r"-?[0-9]{1,5}(?:\.[0-9]{1,9})?", n) for n in [x, y, angle]), "invalid_position")
  pos = (part["x_um"], part["y_um"])
  require(all(type(v) is int and abs(v) <= 2200000 for v in pos), "unsupported_position")
  raw = (Decimal(x) * 1000, -Decimal(y) * 1000)
  require(all(abs(t - v) <= Decimal("0.501") for t, v in zip(raw, pos, strict=True)), "pos_coordinate_disagreement")
  require(
    type(part["angle"]) in (int, float)
    and isfinite(part["angle"])
    and abs((float(angle) - part["angle"] + 180) % 360 - 180) < 1e-5,
    "pos_angle_disagreement",
  )
  return list(pos)


def footprint(data, blob):
  require(data.get("status") == "pass", "unavailable_view")
  require(data.get("matrix") is not None, "no_key_classifier")
  claimed = data["matrix"]["switches"]
  parts = data["placement"]
  expected = Counter(p["ref"] for p in parts if SITES.match(p["ref"]))
  require(3 <= len(claimed) <= 256, "unsupported_switch_count")
  require(Counter(claimed) == expected and len(expected) == len(claimed), "partial_key_index")
  indexed = table(blob)
  candidates = {p["ref"]: p for p in parts if p["ref"] in expected}
  pos = {ref: site(candidates[ref], indexed) for ref in sorted(claimed)}
  require(len(set(map(tuple, pos.values()))) == len(pos), "coincident_alternatives")
  try:
    _, signals = circuits.observable(data)
    ends = {e["switch"]: e["ends"] for e in signals["contacts"]}
    check(ends.keys() == pos.keys(), "Electrical and physical switch identity drift")
    reason = None
  except Outside as exc:
    ends = None
    reason = str(exc)
  return dict(sites=pos, ends=ends, unresolved=reason)


def layouts(data):
  require(not data.get("parse_errors") and not data.get("parse_warnings"), "firmware_warnings")
  matrix = data.get("matrix_size")
  require(
    type(matrix) is dict and all(type(matrix.get(k)) is int and 1 <= matrix[k] <= 128 for k in ("rows", "cols")),
    "unknown_matrix_size",
  )
  dims = [matrix["rows"], matrix["cols"]]
  layouts = data.get("layouts")
  require(type(layouts) is dict and 0 < len(layouts) <= 128, "unknown_layouts")
  result = defaultdict(list)
  issues = {}
  for name, body in sorted(layouts.items()):
    try:
      require(
        type(body) is dict
        and type(body.get("layout")) is list
        and all(type(v) is dict and "x" in v and "y" in v for v in body["layout"]),
        "malformed_layout",
      )
      keys = qmk.macro_data(body, dims)
      require(len(keys) >= 3, "insufficient_positions")
      result[keys].append(name)
    except Missing as err:
      issues[name] = str(err)
  return dims, dict(result), issues


def coordinates(keys, pitch):
  return [((2 * x + w) * pitch, (2 * y + h) * pitch) for _, _, x, y, w, h in keys]


def exact(fixed, targets, limit=LIMIT):
  n = len(fixed)
  check(n == len(targets) and n > 0, "Different populations")
  # Subtract centroids in integer arithmetic. Translation is free, pitch, orientation and all assignments are fixed.
  shift = [sum(t[a] * DEN - f[a] for f, t in zip(fixed, targets, strict=True)) for a in range(2)]

  def distance(f, t):
    return sum(((t[a] * DEN - f[a]) * n - shift[a]) ** 2 for a in range(2))

  mapping = []
  squared = []
  threshold = (limit * DEN * n) ** 2
  for f in fixed:
    choices = [(i, d) for i, target in enumerate(targets) if (d := distance(f, target)) <= threshold]
    if len(choices) != 1:
      return None
    i, d = choices[0]
    mapping.append(i)
    squared.append(d)
  if len(set(mapping)) != n:
    return None
  squared_um = Fraction(max(squared), (DEN * n) ** 2)
  return dict(order=mapping, offset=shift, scale=DEN * n, max_squared_um=[squared_um.numerator, squared_um.denominator])


def independent(nominal, actual, limit=LIMIT):
  a = np.asarray(nominal, dtype=np.float64) / DEN
  b = np.asarray(actual, dtype=np.float64)
  distances = cdist(a - a.mean(axis=0), b - b.mean(axis=0))
  within = distances <= limit + 1e-7
  rows, perm = linear_sum_assignment(~within)
  if not (np.all(within[rows, perm]) and np.all(within.sum(axis=1) == 1)):
    return None
  return perm.tolist()


def partitions(items):
  result = []
  for axis in (0, 1):
    groups = defaultdict(list)
    for j, p in enumerate(items):
      groups[p[axis]].append(j)
    result.append(sorted(groups.values()))
  return result


def same(addresses, ends):
  a, b = partitions(addresses), partitions(ends)
  valid = []
  for flip in (0, 1):
    equality = all(a[i] == b[i ^ flip] for i in range(2))
    pairs = all(
      (addresses[j][i] == addresses[k][i]) == (ends[j][i ^ flip] == ends[k][i ^ flip])
      for i in range(2)
      for j, k in combinations(range(len(ends)), 2)
    )
    check(pairs == equality, "Disagreement on connectivity classes")
    if equality:
      valid.append(flip)
  return valid


def align(keys, footprints, pitch=PITCH):
  sites = footprints["sites"]
  require(len(keys) == len(sites), "population_mismatch")
  points = coordinates(keys, pitch)
  ids = sorted(sites)
  targets = [sites[k] for k in ids]
  matches = []
  for q in range(4):
    hit = exact(points, targets)
    other = independent(points, targets)
    check((hit["order"] if hit else None) == other, "Assignment solvers disagree")
    if hit:
      refs = [ids[i] for i in hit.pop("order")]
      topology = None
      if footprints["ends"] is not None:
        topology = same([v[:2] for v in keys], [footprints["ends"][k] for k in refs])
      matches.append(dict(turn_clockwise=q, pitch_um=pitch, refs=refs, topology=topology, **hit))
    points = [(-y, x) for x, y in points]
  return matches


def pair(keys, board):
  if len(keys) != len(board["sites"]):
    return dict(stage="count", reason="population_mismatch")
  candidates = align(keys, board)
  if not candidates:
    return dict(stage="location", reason="no_rigid_congruence")
  valid = [c for c in candidates if c["topology"]]
  reason = None if valid else board.get("unresolved") or "different_partition"
  return dict(
    stage="coupled" if valid else "geometry",
    reason=reason,
    transforms=candidates,
    ambiguity=len(valid),
    identity=fingerprint(keys),
  )
