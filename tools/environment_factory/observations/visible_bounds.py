"""Authenticate the visible extent of every anchor in both decoders before requesting an optical crop."""

from __future__ import annotations
from collections import Counter
from math import ceil, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clauses as text  # noqa:E402
import dual_evidence as audit  # noqa:E402


def admissible(extent, box):
  if not all(map(isfinite, (*extent, *box))):
    return False
  x, y, u, v = box
  w, h = extent
  return (
    0 <= x < u <= w
    and 0 <= y < v <= h
    and ceil((u - x + 4) * 6) < 32768
    and ceil((v - y + 3.2) * 6) < 32768
    and 6 * max(x, y) < 32768
    and ceil((u - x + 4) * 6) * ceil((v - y + 3.2) * 6) < 28_000_000
  )


def inspect(a, b, p, q):
  if len(a.anchors()) != len(b.anchors()):
    raise ValueError("Mismatched evidence count")
  return [
    dict(lane=name, anchor=i, box=list(cell.box), extent=list(rect))
    for name, row, rect in [("primary", a, p), ("secondary", b, q)]
    for i, cell in enumerate(row.anchors())
    if not admissible(rect, cell.box)
  ]


def collect(marks, lines, phrases):
  if phrases:
    return text.collect(marks, lines)
  return audit.parser.extract(list(audit.split(audit.rows(marks))), lines)


def scan(path, phrases):
  screen = text.SCREEN if phrases else audit.SIGNAL
  counts = Counter()
  candidates = []
  blocked = []
  optics = 0
  last = 0
  for number, flags, p, pair in audit.pages(path):
    last = number
    if p is None:
      counts["page_orientation_or_extent"] += 1
      continue
    q, txt = pair
    a = bool(screen.search(audit.compact(p.extract_text() or "")))
    b = bool(screen.search(audit.compact(txt.get_text_bounded() or "")))
    if not (a and b):
      if a or b:
        counts["screen_disagreement"] += 1
      continue
    lines = audit.parser.grid.horizontal(p)
    left = list(audit.p_marks(p))
    right = list(audit.f_marks(q, txt))
    u, first = collect(left, lines, phrases)
    v, second = collect(right, lines, phrases)
    for role, rows in [("primary", first), ("secondary", second)]:
      blocked.extend(dict(page=number, lane=role, **r) for r in rows)
    matches, n = audit.match(u, v)
    if n:
      counts["unpaired" if phrases else "unpaired_readings"] += n
    cache = {}
    for one, two in matches:
      audit.require(len(candidates) < 300 and optics + len(cache) < 1000, "page_budget" if phrases else "optics_budget")
      outside = inspect(one, two, (p.width, p.height), q.get_size())
      if outside:
        kind = "equipment" if one.kind == "series" else one.kind
        candidates.append(
          dict(
            kind=kind,
            scope=one.scope,
            page=number,
            reason="unsupported_visible_extent",
            status="indeterminate",
            values=one.value,
            positions=[],
            unread=sorted({v["anchor"] for v in outside}),
            originals=[],
            excluded=outside,
          )
        )
      elif phrases:
        candidates.append(text.capture(one, two, number, path, cache, left, right))
      else:
        candidates.append(audit.record(one, two, number, cache, path, left, right, True))
    optics += len(cache)
  return dict(pages=last, flags=flags, candidates=candidates, blocked=blocked, counts=dict(counts), crops=optics)
