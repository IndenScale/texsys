"""Locate load columns and IT share rows using position, supported units and scope. No file-specific selectors."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pdf_geometry import require, dual  # noqa:E402

NUM = r"(?:0|[1-9][0-9]{0,6}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})(?:\.[0-9]{1,4})?"
METRIC = re.compile(rf"({NUM})(kw|mw)(?:\(({NUM})(?:(kw|mw))?perpod\))?")
RATIO = re.compile(r"([1-9][0-9]?|100)%(air|liquid)(?:\((?:direct-to-chip|perimeterunits|rdhxunits)\))?")
SCOPE = re.compile(r"totalblockload|block([1-9][0-9]?)\(([1-9][0-9]?)datahalls?(\+core)?\)")
HEADERS = {"(airside)": "air", "(liquiddirecttochip)": "liquid"}
OTHER = {
  "loadrequirement/chiller": "unit",
  "loadrequirement/modularcoolingplant": "modular",
  "evaporatorflowrate/chiller": "evaporator",
  "condenserflowrate/chiller": "condenser",
  "facilitylooptemperature(high)": "return",
  "facilitylooptemperature(return)": "return",
  "facilitylooptemperature(low)": "supply",
  "facilitylooptemperature(supply)": "supply",
  "facilityloopfluid": "fluid",
}
SIDES = ("air", "liquid")


@dataclass(frozen=True)
class Cell:
  text: str
  box: tuple[float, float, float, float]

  @property
  def x(self):
    return self.box[0]

  @property
  def mid(self):
    return (self.x + self.box[2]) / 2

  @property
  def y(self):
    return (self.box[1] + self.box[3]) / 2

  @property
  def size(self):
    return self.box[3] - self.box[1]

  def stamp(self):
    return {"box": [round(v, 2) for v in self.box], "text": "sha256:" + sha256(self.text.encode()).hexdigest()}


def split(rows):
  for row in rows:
    a = 0
    for b in range(1, len(row.text) + 1):
      if row.separated(b):
        yield Cell(row.text[a:b], row.bounds(a, b))
        a = b


def adjacent(label, cell):
  return cell.x > label.box[2] and abs(cell.y - label.y) <= 0.35 * label.size


def it_grid(cells):
  labels = [c for c in cells if c.text == "coolingtopology"]
  if not labels:
    return {}
  require(len(labels) == 1, "multiple_topology_scopes")
  anchor = labels[0]
  near = [
    c
    for c in cells
    if c.text in {"itload", "totalitload"}
    and abs(c.x - anchor.x) < 0.55 * anchor.size
    and 0 < anchor.y - c.y <= 16 * anchor.size
  ]
  require(len(near) == 1, "ambiguous_or_missing_it_scope")
  label = near[0]
  row = [c for c in cells if adjacent(label, c)]
  require(len(row) == 1 and METRIC.fullmatch(row[0].text), "unsupported_it_unit_or_label")
  value = row[0]
  labels_y = [c.y for c in cells if abs(c.x - anchor.x) < 0.55 * anchor.size and c != anchor]
  lower = max([anchor.y - 1.5 * anchor.size] + [(y + anchor.y) / 2 for y in labels_y if y < anchor.y])
  upper = min([anchor.y + 1.5 * anchor.size] + [(y + anchor.y) / 2 for y in labels_y if y > anchor.y])
  ratios = [c for c in cells if lower < c.y < upper and c.x > anchor.box[2]]
  require(1 <= len(ratios) <= 2, "ambiguous_or_missing_percent")
  result = {"it/label": label, "it/total": value, "share/label": anchor}
  for c in ratios:
    match = RATIO.fullmatch(c.text)
    require(match is not None and abs(c.x - value.x) < 0.6 * anchor.size, "unknown_or_displaced_share")
    name = "share/" + match[2]
    require(name not in result, "duplicate_share")
    result[name] = c
  return result


def block_grid(cells):
  heads = [c for c in cells if c.text in HEADERS]
  if not heads:
    return {}
  require(len(heads) == 2 and {c.text for c in heads} == set(HEADERS), "missing_or_multiple_columns")
  scale = max(c.size for c in heads)
  a, b = sorted(heads, key=lambda c: c.x)
  require(abs(a.y - b.y) < 0.4 * scale and b.x > a.box[2] and b.mid - a.mid >= 6 * scale, "overlapping_header")
  result = {"column/" + HEADERS[c.text]: c for c in heads}
  block_labels = [c for c in cells if SCOPE.fullmatch(c.text) and c.x < a.x and 0 < c.y - a.y <= 10 * scale]
  require(block_labels, "no_block_duty")
  origin = block_labels[0].x
  for label in cells:
    if not 0 < label.y - a.y <= 20 * scale or abs(label.x - origin) > scale:
      continue
    m = SCOPE.fullmatch(label.text)
    if m:
      key = "block_" + (m[1] or "total")
    else:
      if label.text.startswith("block") or "blockload" in label.text:
        require(False, "unsupported_block_qualification")
      if label.text not in OTHER:
        continue
      key = OTHER[label.text]
    require(key + "/label" not in result, "ambiguous_row")
    row = sorted([c for c in cells if adjacent(label, c)], key=lambda c: c.mid)
    if len(row) != 2 or any(abs(c.mid - h.mid) > 1.55 * scale for h, c in zip((a, b), row, strict=True)):
      require(not m, "missing_or_displaced_value")
      result[key + "/unresolved"] = label
      continue
    result[key + "/label"] = label
    for h, c in zip((a, b), row, strict=True):
      result[key + "/" + HEADERS[h.text]] = c
  require(all(c in result.values() for c in block_labels), "unassociated_load")
  require(not ("block_total/label" in result and len(block_labels) > 1), "ambiguous_block_scope")
  return result


def locate(rows):
  cells = tuple(split(rows))
  values = {**it_grid(cells), **block_grid(cells)}
  return values


def compare(left, right, wh):
  require(left.keys() == right.keys(), "field_set_disagreement")
  for k, p in left.items():
    q = right[k]
    require(p.text == q.text, "cell_text_disagreement")
    require(
      all(abs(a - b) <= max(3, p.size * 0.35) for a, b in zip(p.box, q.box, strict=True)), "cell_geometry_disagreement"
    )
    for v in (p, q):
      x, y, s, t = v.box
      require(0 <= x < s <= wh[0] and 0 <= y < t <= wh[1] and 4 <= v.size <= 50, "field_outside_page")
  return {k: dict(primary=p.stamp(), shadow=right[k].stamp()) for k, p in left.items()}


def extract(path):
  found = {}
  evidence = {}
  for number, wh, A, B in dual(path):
    left, right = locate(A), locate(B)
    proof = compare(left, right, wh)
    for name, c in left.items():
      require(name not in found, "multiple_grid_pages")
      found[name] = c
      evidence[name] = dict(page=number, **proof[name])
  require(found, "no_supported_scope")
  return found, evidence
