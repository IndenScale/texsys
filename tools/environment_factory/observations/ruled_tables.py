"""Evidence for text that is horizontally aligned by explicit table rules."""

from __future__ import annotations

from pdf_geometry import require


def horizontal(page):
  found = set()
  for line in page.edges:
    start, end = line["x0"], line["x1"]
    if end - start < 8 or line["bottom"] - line["top"] > 0.15:
      continue
    found.add((round(line["top"], 2), round(start, 2), round(end, 2)))
  require(len(found) < 12_000, "excessive_table_grid")
  return sorted(found)


def partitions(key, lines):
  # Take the nearest top and bottom strokes crossing the key, then only the contiguous table.
  def edge(sign):
    probes = [
      (abs(y - key.y), y)
      for y, x, end in lines
      if x <= key.mid <= end and 0.32 * key.size < sign * (y - key.y) <= 2.5 * key.size
    ]
    if not probes:
      return ()
    height = min(probes)[1]
    fragments = sorted((x, end) for y, x, end in lines if abs(y - height) < 0.4)
    start = next((x for x, end in fragments if x <= key.mid <= end), None)
    if start is None:
      return ()
    until = start
    spans = []
    for x, end in fragments:
      if x > until + 0.8:
        break
      if x >= start and x >= until - 0.8:
        spans.append([x, end])
        until = end
    return tuple(tuple(z) for z in spans)

  return edge(-1), edge(1)


def extent(key, lines):
  a, b = partitions(key, lines)
  if a and b and abs(a[-1][1] - b[-1][1]) < 0.9:
    return min(a[-1][1], b[-1][1])
  return None


def expanded(key, headers, amounts, lines):
  """Do not interpolate a missing rating. Require two printed strokes enclosing the full merged span."""
  if len(headers) == len(amounts):
    return [(x, 1, []) for x in amounts]
  require(1 <= len(amounts) < len(headers) <= 20, "merged_or_missing_column")
  ceiling, floor = partitions(key, lines)
  require(len(ceiling) == len(floor) == len(amounts) + 1, "no_grid_for_merged_column")
  result = []
  for item, above, below in zip(amounts, ceiling[1:], floor[1:], strict=True):
    require(all(abs(a - b) <= 0.85 for a, b in zip(above, below, strict=True)), "inconsistent_rule_span")
    lo, hi = above
    require(lo < item.x < item.box[2] < hi and abs((lo + hi) / 2 - item.mid) < 0.8 * item.size, "off_center_span")
    group = [h for h in headers if lo < h.x < h.box[2] < hi]
    require(group and headers[len(result) : len(result) + len(group)] == group, "disconnected_span")
    for j, h in enumerate(group):
      delta = (hi - lo) / len(group)
      require(abs(lo + (j + 0.5) * delta - h.mid) < min(0.15 * delta, 1.5 * h.size), "uneven_rule_span")
      result.append((item, len(group), [list(above), list(below)]))
  require(len(result) == len(headers), "unresolved_span")
  return result
