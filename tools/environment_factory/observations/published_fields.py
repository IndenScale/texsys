"""Interpretable measurement claims tied to one printed scope. Document identity never affects parsing."""

from __future__ import annotations
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path
from math import ceil
import sys
import re
import tomllib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "plant")]
from cells import Cell, NUM  # noqa:E402
from quantities import displayed, rational  # noqa:E402
from pdf_geometry import Incomplete, require  # noqa:E402
import ruled_tables as grid  # noqa:E402

RULES = tomllib.loads((HERE / "vocabulary.toml").read_text())
SITE = RULES["facility"]
BOX = RULES["device"]


def terms(options):
  return "(?:" + "|".join(map(re.escape, sorted(options, key=len, reverse=True))) + ")"


HEAD = terms(SITE["topics"]) + r"{0,3}" + terms(SITE["headings"])
ANCHOR = re.compile(rf"({HEAD}):?(?:\((kw|mw)\))?(:?)(.*)")
READING = re.compile(
  rf"({terms(SITE['limits'])})?({NUM})(kw|mw)?"
  rf"(?:(?:[-–—]|to)({NUM})(kw|mw))?"
  rf"(\(?{terms(SITE['qualifiers'])}\)?|\({NUM}(?:mw|kw)perpod\))?"
)
PARTS = re.compile(rf"({NUM})(kw|mw)perpod")
POWER = re.compile(rf"({NUM})w(?:/({NUM})w)?")
WEIGHT = re.compile(rf"({NUM})(kg|kgs|lb|lbs)(?:\(|/|,)({NUM})(kg|kgs|lb|lbs)\)?")
MODEL = re.compile(r"(?=.{3,48}$)(?=.*\d)(?=.*[a-z])[0-9a-z][-0-9a-z._+]*[a-z0-9+]")
WATTROW = re.compile(rf"({terms(BOX['peak'] + BOX['typical_peak'])})(\d{{0,2}})")
AFTER = re.compile(
  rf"(?:to|[-–—−±><+()/%]|{NUM}(?:kw|mw)|(?:per|each|of|including|excluding|rated|nominal|approx|max|maximum|kw|mw))"
)


@dataclass(frozen=True)
class Candidate:
  kind: str
  scope: str
  key: Cell
  reading: Cell
  value: dict
  witnesses: tuple[Cell, ...] = ()

  def anchors(self):
    return tuple(dict.fromkeys((self.key, self.reading, *self.witnesses)))


def power(text, units=None):
  result = READING.fullmatch(text)
  require(result, "unsupported_qualifier")
  bound, x, u, y, v, suffix = result.groups()
  require((u or v or units) and (not units or all(j in (None, units) for j in (u, v))), "missing_or_mixed_power_units")
  scale = SITE["units"][u or v or units]
  a, da = displayed(x)
  a *= scale
  da *= scale
  b, db = a, da
  kind = "shown"
  if y:
    require(not bound, "double_limit")
    b, db = displayed(y)
    b *= SITE["units"][v]
    db *= SITE["units"][v]
    require(a < b, "reversed_interval")
    kind = "range_upper"
  if bound:
    kind = "explicit_limit"
  require(a > da and b + db <= 500_000_000, "facility_out_of_range")
  scope = "printed"
  if suffix:
    require(suffix.startswith("(") == suffix.endswith(")"), "partial_scope")
    scope = suffix.strip("()")
    if special := PARTS.fullmatch(scope):
      part = displayed(special[1])[0] * SITE["units"][special[2]]
      require(part > 0 and a == b and (b / part).denominator == 1 and 1 <= b / part <= 1000, "pod_scope_conflict")
      scope = "including_pods"
  return dict(
    role=kind,
    scope=scope,
    printed_w=[rational(a), rational(b)],
    half_step_w=[rational(da), rational(db)],
    upper_w=rational(b + db),
    study_kw=ceil((b + db) / 1000),
  )


def close(p, q):
  return abs(p.y - q.y) <= max(1.5, min(p.size, q.size) * 0.43)


def right(key, cells):
  return sorted((c for c in cells if close(c, key) and c.x >= key.box[2] - 0.2), key=lambda c: c.x)


def aligned(key, cells):
  return sorted(
    (
      c
      for c in cells
      if 0.5 * key.size < c.y - key.y <= 3.5 * key.size
      and (abs(c.x - key.x) <= 0.8 * key.size or abs(c.mid - key.mid) < 0.55 * key.size)
    ),
    key=lambda c: c.y,
  )


def under(key, cells):
  group = aligned(key, cells)
  require(group and group[0].y - key.y <= 2.35 * max(key.size, group[0].size), "missing_scoped_reading")
  first = group[0]
  require(not (len(group) > 1 and close(first, group[1])), "competing_values")
  return [
    first,
    *[c for c in group[1:] if c.y - first.y <= 1.85 * max(first.size, c.size) and READING.fullmatch(c.text)],
  ]


def facility(key, match, cells):
  name, unit, _, rest = match.groups()
  extra = right(key, cells)
  if rest:
    require(not re.match(r"[+−–—-]", rest), "signed_or_ambiguous_power")
    require(rest[0].isdigit() or re.match(terms(SITE["limits"]), rest), "unsupported_context")
    values = [key]
    place = "inline"
  elif extra and (extra[0].x - key.box[2] < 14 * key.size or READING.fullmatch(extra[0].text)):
    require(
      not any(READING.fullmatch(c.text) for c in aligned(key, cells) if c.y - key.y <= 1.6 * key.size), "competing_axes"
    )
    values = [extra[0]]
    require(extra[0].x - key.box[2] <= 19 * key.size, "unbounded_gap")
    place = "row"
  else:
    values = under(key, cells)
    for v in values:
      require(
        not any(
          c != key
          and v.y + 0.45 * c.size >= c.y >= key.y - 0.2
          and c.box[2] <= v.x
          and v.x - c.box[2] < 5 * c.size
          and c.y >= v.y - 0.45 * c.size
          for c in cells
        ),
        "competing_row",
      )
    place = "below"
  fields = []
  for cell in values:
    data = power(rest if cell == key else cell.text, unit)
    # Never silently take a prefix of a multi-cell numeric range or attach an adjacent value in prose.
    require(
      not any(AFTER.match(c.text) and c.x - cell.box[2] < max(8 * cell.size, 50) for c in right(cell, cells)),
      "trailing_quantity",
    )
    require(
      not any(
        c.text in {"+", "-", "–", "to", "perrack", "/rack", "/kw", "per", "/", "±", "−", "—", "max", "<", ">"}
        and c.y > cell.y
        and c.y - cell.y < cell.size * 1.6
        and abs(c.x - cell.x) < cell.size * 2
        for c in cells
      ),
      "split_qualifier",
    )
    fields.append(Candidate("facility", name, key, cell, dict(data, layout=place)))
  require(
    len(fields) == 1
    or (
      "printed" not in {r.value["scope"] for r in fields} and len(set(r.value["scope"] for r in fields)) == len(fields)
    ),
    "unlabelled_alternatives",
  )
  return fields


def mass(text):
  m = WEIGHT.fullmatch(text)
  require(m and ("(" in text) == text.endswith(")"), "unknown_mass_unit")
  require(m[2].startswith("k") != m[4].startswith("k"), "same_mass_unit")

  def grams(a, u):
    k = F(1000) if u.startswith("k") else F("453.59237")
    n, d = displayed(a)
    require(n > d, "invalid_weight")
    return (n - d) * k, (n + d) * k

  a, b = grams(m[1], m[2])
  c, d = grams(m[3], m[4])
  require(max(a, c) <= min(b, d), "weight_conflict")
  return dict(low_g=rational(max(a, c)), upper_g=rational(min(b, d)))


def table_row(key, cells, lines):
  boundary = grid.extent(key, lines)
  limit = 0.72 if boundary or any(grid.partitions(key, lines)) else 0.43
  return sorted(
    (
      c
      for c in cells
      if c.x > key.box[2]
      and (boundary is None or c.box[2] < boundary + 0.5)
      and abs(c.y - key.y) <= min(key.size, c.size) * limit
    ),
    key=lambda c: c.x,
  )


def columns(row, header):
  require(1 <= len(header) == len(row) <= 20, "merged_or_missing_column")
  for pos, (h, item) in enumerate(zip(header, row, strict=True)):
    require(MODEL.fullmatch(h.text), "ambiguous_model_heading")
    space = min((abs(other.mid - h.mid) for other in header if other != h), default=70.0)
    require(
      space >= 2.8 * h.size and abs(h.mid - item.mid) <= min(0.15 * space, 1.25 * h.size), "column_center_disagreement"
    )
    require(all(abs(item.mid - c.mid) > abs(item.mid - h.mid) for c in header if c is not h), "ambiguous_column")
    if pos > 0:
      require(header[pos - 1].box[2] < h.x and row[pos - 1].box[2] < item.x, "overlapping_columns")
  require(len({x.text for x in header}) == len(header), "duplicate_model")


def equipment(key, match, cells, lines):
  candidates = [
    c for c in cells if c.text.rstrip(":") in BOX["models"] and c.y < key.y and abs(c.x - key.x) < key.size * 1.8
  ]
  require(len(candidates) == 1, "no_unique_model_row")
  label = candidates[0]
  names = table_row(label, cells, lines)
  readings = table_row(key, cells, lines)
  # Equal column counts need a full one-to-one match. Fewer values need a printed merged-cell span.
  columns(names, names)
  association = grid.expanded(key, names, readings, lines)
  if len(names) == len(readings):
    columns(readings, names)
  mass_heads = [
    c for c in cells if c.text.rstrip(":") in BOX["mass"] and c.y > label.y and abs(c.x - key.x) < key.size * 1.8
  ]
  weights = []
  status = "missing"
  if len(mass_heads) == 1:
    try:
      cols = table_row(mass_heads[0], cells, lines)
      columns(cols, names)
      weights = cols
      status = "read"
    except Incomplete as exc:
      status = str(exc)
  elif mass_heads:
    status = "multiple_mass_headers"
  out = []
  for i, (head, (value, span, bounds)) in enumerate(zip(names, association, strict=True)):
    m = POWER.fullmatch(value.text)
    require(m and bool(m[2]) == (match[1] in BOX["typical_peak"]), "different_power_shape")
    low = displayed(m[1])[0]
    peak, step = displayed(m[2] or m[1])
    require(0 < low <= peak and 1 < peak <= 50000, "invalid_rating")
    noun = match[1]
    data = dict(
      max_w=rational(peak),
      upper_w=rational(peak + step),
      nominal_w=rational(low) if m[2] else None,
      note=match[2],
      column=i + 1,
      count=len(names),
      model=head.text,
      span=span,
      rules=bounds,
      weight_status=status,
    )
    witnesses = [label, head]
    if weights:
      try:
        data["weight"] = mass(weights[i].text)
        witnesses.extend((mass_heads[0], weights[i]))
      except Incomplete as exc:
        data["weight_status"] = str(exc)
    out.append(Candidate("equipment", noun, key, value, data, tuple(witnesses)))
  return out


def extract(cells, lines=()):
  failures = []
  out = []
  for key in cells:
    if key.text in ("itload", "totalitload", "itpower", "itcapacity") or (
      "it" in key.text and re.match(HEAD, key.text)
    ):
      match = ANCHOR.fullmatch(key.text)
      if not match:
        continue
      kind, op = "facility", facility
    elif match := WATTROW.fullmatch(key.text):
      kind, op = "equipment", equipment
    else:
      continue
    try:
      out.extend(op(key, match, cells, lines) if kind == "equipment" else op(key, match, cells))
    except Incomplete as exc:
      failures.append(dict(kind=kind, key=key.stamp(), reason=str(exc)))
  return out, failures
