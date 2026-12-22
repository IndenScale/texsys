"""Compose closed power expressions across a bullet, a continuation line or a named specification column."""

from __future__ import annotations
from dataclasses import replace
from pathlib import Path
import re
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dual_evidence as audit  # noqa:E402
from published_fields import Candidate, Cell, terms, NUM, power, POWER, displayed, rational  # noqa:E402
from pdf_geometry import Incomplete, require, rows, p_marks, f_marks  # noqa:E402
from cells import split  # noqa:E402

WORDS = tomllib.loads((HERE / "clauses.toml").read_text())
N = WORDS["noun"]
E = WORDS["power_pairs"]
TOPIC = terms(N["qualify"]) + r"{0,3}" + terms(N["load"])
DIRECT = rf"(?P<amount>(?:upto|maximum)?{NUM}(?:kw|mw)?(?:[-–—]|to){NUM}(?:kw|mw)|(?:upto|maximum)?{NUM}(?:kw|mw))"
TAG = rf"(?:\(?(?P<suffix>{terms(N['scope'])})\)?)?"
LEADING = re.compile(rf"(?P<topic>{TOPIC})(?P<join>:|{terms(N['join'])})?{DIRECT}{TAG}\.?")
TRAILING = re.compile(rf"{DIRECT}(?P<join>of)?(?P<topic>{TOPIC}){TAG}\.?")
LOCATION = re.compile(rf"{terms(N['location'])}#?(?:[a-z]?[0-9]{{1,3}}(?:[.-][a-z0-9]{{1,3}})?[a-z]?|[a-z])")
PREFIX = re.compile(
  rf"(?:{NUM}(?:kw|mw)(?:of)?(?:{terms(N['qualify'])}){{0,2}}|{TOPIC}(?::|of|ofupto)?|(?:{terms(N['qualify'])}){{1,3}}it)"
)
WATTS = re.compile(
  rf"(?P<name>{terms(E['topic'])})\((?P<low>{terms(E['low'])}){terms(E['order'])}(?P<high>{terms(E['high'])})\)"
)
HEAD = re.compile(
  r"(?=.{4,50}$)(?=.*\d)(?:[a-z]{2,12}-[a-z0-9]+|[a-z]{3,18}[0-9]{1,5}[a-z]{1,3})(?:[+._/-][+._/a-z0-9-]+)*"
)
SCREEN = re.compile(
  r"(?:critical|capacity|\d(?:kw|mw)|itload|itpower|powerconsumption|powerdraw|powerusage|inputpower|systempower|average/|typical/|maximum\))"
)
BULLETS = "•●▪◦‣"


def blocks(lines):
  out = []
  for row in lines:
    start = 0
    mark = None
    for end in range(1, len(row.text) + 1):
      if row.separated(end):
        i = start
        if row.text[i] in BULLETS:
          i += 1
        if end > i:
          block = Cell(row.text[i:end], row.bounds(i, end))
          joined = mark is not None and 0 <= block.x - mark <= 2.0 * block.size
          out.append((block, i != start or joined))
          mark = None
        elif i != start:
          mark = row.bounds(start, end)[2]
        start = end
  return out


def sentence(s):
  match = LEADING.fullmatch(s) or TRAILING.fullmatch(s)
  require(match is not None, "not_complete_power_clause")
  require(s.count("(") == s.count(")"), "partial_qualifier")
  text = match["amount"]
  if match["join"] in ("upto", "ofupto"):
    text = "upto" + text
  data = power(text)
  if match["suffix"]:
    data["scope"] = match["suffix"]
  return match["topic"], data


def adjacent(cell, lines, sign):
  found = [
    (c, b)
    for c, b in lines
    if 0.53 * cell.size < sign * (c.y - cell.y) < 1.94 * cell.size
    and abs(c.x - cell.x) <= 1.25 * cell.size
    and 0.74 < c.size / cell.size < 1.34
  ]
  return sorted(found, key=lambda z: abs(z[0].y - cell.y))


def clauses(items):
  # Only complete expressions are accepted. Inline prose, densities and relative changes are left unresolved.
  output = []
  dropped = []
  for cell, bullet in items:
    if not SCREEN.search(cell.text) and not PREFIX.fullmatch(cell.text):
      continue
    first = cell
    last = cell
    s = cell.text
    try:
      if not (LEADING.fullmatch(s) or TRAILING.fullmatch(s)):
        if not PREFIX.fullmatch(s):
          continue
        tail = adjacent(first, items, 1)
        require(tail and not tail[0][1], "missing_continuation")
        last = tail[0][0]
        require(
          abs(last.x - first.x) < 0.9 * first.size
          and not (len(tail) > 1 and abs(tail[1][0].y - last.y) < 0.45 * last.size),
          "multiple_continuations",
        )
        s += last.text
      topic, data = sentence(s)
      # A preceding clause or attached footnote can negate, bound or otherwise qualify the number.
      for c, _ in items:
        if c == first or c == last:
          continue
        for unit in dict.fromkeys((first, last)):
          if abs(unit.y - c.y) < 0.6 * unit.size:
            require(
              not (0 <= unit.x - c.box[2] < 3 * unit.size) and not (0 <= c.x - unit.box[2] < 3 * unit.size),
              "neighboring_context",
            )
          if last.y - 0.4 * last.size <= c.y <= last.y + 1.52 * last.size and abs(c.x - last.x) < 2 * last.size:
            require(
              not re.match(
                r"(?:/|per|each|±|\+|[-—–]|atfull|cluding|excluding|except|tobe|within|maximum|average|approx|nominal|\()",
                c.text,
              ),
              "scope_continuation",
            )
      heading = [
        a
        for a, _ in items
        if 0.5 * first.size < first.y - a.y <= 2.7 * first.size
        and abs(a.x - first.x) < 1.9 * first.size
        and LOCATION.fullmatch(a.text)
      ]
      require(len(heading) <= 1, "ambiguous_heading")
      # Plain standalone expressions must have a boundary. Reject mid-paragraph fragments.
      top = adjacent(first, items, -1)
      require(
        bullet
        or heading
        or not top
        or top[0][0].text.rstrip(":") in ("power", "electricity", "capacity", "infrastructure"),
        "unbounded_start",
      )
      after = adjacent(last, items, 1)
      if after and not after[0][1] and after[0][0].y - last.y < 1.5 * last.size:
        require(after[0][0].text in BULLETS or LOCATION.fullmatch(after[0][0].text), "unbounded_end")
      if heading:
        data["scope"] += "/" + heading[0].text
      data["layout"] = "wrapped" if last != first else "clause"
      data["order"] = "amount_first" if s[0].isdigit() else "label_first"
      output.append(Candidate("facility", topic, first, last, data, tuple(heading)))
    except Incomplete as exc:
      dropped.append(dict(kind="facility", reason=str(exc), key=cell.stamp()))
  return output, dropped


def strip(cell, lines):
  # Two independently present horizontal edges around the quantity row define a physical column span.
  probes = []
  for sign in (-1, 1):
    matches = [
      (abs(h - cell.y), h, x, u)
      for h, x, u in lines
      if x <= cell.x and cell.box[2] <= u and 0.36 * cell.size < sign * (h - cell.y) < 3.0 * cell.size
    ]
    require(matches, "missing_horizontal_rules")
    probes.append(min(matches))
  _, top, lo, hi = probes[0]
  _, bottom, x, y = probes[1]
  require(abs(x - lo) <= 0.9 and abs(y - hi) <= 0.9 and hi - lo > 6 * cell.size, "unstable_column")
  return lo, hi, top, bottom


def power_cells(cells, lines):
  results = []
  blocked = []
  for key in cells:
    if not WATTS.fullmatch(key.text) and key.text not in E["topic"]:
      continue
    try:
      x, u, top, end = strip(key, lines)
      tag = key
      if not WATTS.fullmatch(key.text):
        more = [
          c for c in cells if c.x >= x and c.box[2] < u and key.y < c.y < end and WATTS.fullmatch(key.text + c.text)
        ]
        require(len(more) == 1, "missing_average_maximum_pair")
        tag = more[0]
      m = WATTS.fullmatch(key.text + (tag.text if tag != key else ""))
      group = [c for c in cells if c.x > u - 0.2 and top < c.y < end]
      values = sorted((c for c in group if POWER.fullmatch(c.text)), key=lambda a: a.x)
      require(len(values) > 0, "no_readable_power_columns")
      sub = []
      until = u
      for cell in values:
        lo, hi, upper, lower = strip(cell, lines)
        if lo - until > 2.0:
          break
        require(abs(upper - top) <= 0.9 and abs(lower - end) <= 0.9 and abs(until - lo) <= 0.9, "different_grids")
        require([c for c in group if lo < c.mid < hi] == [cell], "competing_rating")
        upper_cells = [
          c for c in cells if c.y < top and c.x >= lo - 0.3 and c.box[2] < hi + 0.3 and HEAD.fullmatch(c.text)
        ]
        # Model row has a blank cell at the location of the labels and a following specifications section.
        heads = []
        for c in upper_cells:
          if any(x < b.mid < u and abs(b.y - c.y) < 0.5 * c.size for b in cells):
            continue
          if not any(x <= b.x < u and b.text in E["section"] and c.y < b.y < key.y for b in cells):
            continue
          if (abs(c.x - cell.x) < 0.9 * cell.size and abs(c.x - lo) < 1.3 * cell.size) or (
            abs(c.mid - cell.mid) < 0.9 * cell.size and abs(c.mid - (lo + hi) / 2) < 1.35 * cell.size
          ):
            heads.append(c)
        require(len(heads) == 1, "no_unique_column_title")
        h = heads[0]
        require(
          not any(h.y < c.y < top and lo < c.mid < hi and HEAD.fullmatch(c.text) for c in cells), "another_model_below"
        )
        low, peak = POWER.fullmatch(cell.text).groups()
        require(peak, "power_pair_required")
        nominal = displayed(low)[0]
        high, step = displayed(peak)
        require(0 < nominal <= high <= 50000, "out_of_bounds_power")
        data = dict(
          model=h.text,
          span=1,
          rules=[[lo, hi, top, end]],
          weight_status="missing",
          column=len(sub) + 1,
          max_w=rational(high),
          upper_w=rational(high + step),
          nominal_w=rational(nominal),
          nominal_role=m["low"],
          peak_role=m["high"],
          note="",
          layout="ruled",
          grouped="/" in h.text,
        )
        section = min(
          (c for c in cells if x <= c.x < u and c.text in E["section"] and h.y < c.y < key.y), key=lambda c: key.y - c.y
        )
        witnesses = [section, h] if tag == key else [section, h, tag]
        sub.append(Candidate("series", m["name"], key, cell, data, tuple(witnesses)))
        until = hi
      require(sub and len(sub) <= 20 and len({x.value["model"] for x in sub}) == len(sub), "overlapping_model_titles")
      require(
        max(q.witnesses[0].y for q in sub) - min(q.witnesses[0].y for q in sub) < 0.5 * key.size, "misaligned_title"
      )
      # No blank numerical assignments at the end of the same ruled row.
      require(
        not any(abs(start - until) < 0.9 and abs(t - top) < 0.9 and d > start + 8 for t, start, d in lines),
        "missing_last_column",
      )
      results.extend(replace(q, value=dict(q.value, count=len(sub))) for q in sub)
    except Incomplete as exc:
      blocked.append(dict(kind="equipment", key=key.stamp(), reason=str(exc)))
  return results, blocked


def capture(item, other, page, path, cache, left, right):
  if item.kind == "facility":
    return audit.record(item, other, page, cache, path, left, right, True)
  # An ordering family string with slashes is one column. Never create a separate part by splitting it.
  first = item.witnesses[1]
  try:
    primary, marks = audit.original(left, first)
    shadow, alternate = audit.original(right, other.witnesses[1])
    require(primary == shadow and re.fullmatch(r"[A-Za-z0-9+_./-]{4,50}", primary), "inconsistent_column_name")
    for evidence in (marks, alternate):
      sizes = [x.bottom - x.top for x in evidence]
      require(sizes and min(sizes) > max(sizes) * 0.81, "unbound_suffix")
    if first not in cache:
      cache[first] = audit.visible(path, page, first, primary)
    require(cache[first]["match"], "unread_column_heading")
    result = audit.record(item, other, page, cache, path, left, right, True)
    result["kind"] = "equipment"
    result["values"]["model"] = primary
    result["originals"].append(audit.token(primary.encode()))
    return result
  except Incomplete as exc:
    return dict(
      kind="equipment",
      scope=item.scope,
      page=page,
      reason=str(exc),
      status="indeterminate",
      values=item.value,
      positions=[],
      unread=[3],
      originals=[],
    )


def collect(letters, lines):
  layout = list(rows(letters))
  candidates, dropped = clauses(blocks(layout))
  extra, notes = power_cells(list(split(layout)), lines)
  return candidates + extra, dropped + notes


def scan(path):
  from collections import Counter

  counts = Counter()
  candidates = []
  blocked = []
  optics = 0
  last = 0
  for number, flags, p, both in audit.pages(path):
    last = number
    if p is None:
      counts["page_orientation_or_extent"] += 1
      continue
    q, txt = both
    a = bool(SCREEN.search(audit.compact(p.extract_text() or "")))
    b = bool(SCREEN.search(audit.compact(txt.get_text_bounded() or "")))
    if not (a and b):
      if a or b:
        counts["screen_disagreement"] += 1
      continue
    lines = audit.parser.grid.horizontal(p)
    left = list(p_marks(p))
    right = list(f_marks(q, txt))
    u, first = collect(left, lines)
    v, second = collect(right, lines)
    for role, rows_ in [("primary", first), ("secondary", second)]:
      blocked.extend(dict(page=number, lane=role, **r) for r in rows_)
    pairs, n = audit.match(u, v)
    if n:
      counts["unpaired"] += n
    cache = {}
    for one, two in pairs:
      require(len(candidates) < 300 and optics + len(cache) < 1000, "page_budget")
      candidates.append(capture(one, two, number, path, cache, left, right))
    optics += len(cache)
  return dict(pages=last, flags=flags, candidates=candidates, blocked=blocked, counts=dict(counts), crops=optics)
