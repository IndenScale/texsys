"""Measure obstacle-limited orthogonal clearances in metres."""

from itertools import pairwise


def section_coordinates(elevation_m, axis, station, left, right):
  point = [station, station, elevation_m]
  point[1 - axis] = left
  end = point.copy()
  end[1 - axis] = right
  return [point, end]


def clear_sections(elevation_m, route, direction, obstacles, extra_cuts=()):
  """Find the connected clear interval containing the declared corridor centerline."""
  across = 1 - direction
  start, end = route.span(direction)
  left, right = route.span(across)
  center = left + (right - left) / 2
  obstacles = {key: box for key, box in obstacles.items() if route.overlaps(box)}
  edges = (*extra_cuts, *(edge for box in obstacles.values() for edge in box.span(direction)))
  cuts = sorted({start, end, *(edge for edge in edges if start < edge < end)})
  for low, high in pairwise(cuts):
    active = {key: box.span(across) for key, box in obstacles.items()
              if box.low[direction] < high and low < box.high[direction]}
    blocking = sorted(key for key, (a, b) in active.items() if a <= center <= b)
    if blocking:
      width, clear_left, clear_right = 0.0, center, center
    else:
      clear_left = max([left, *(b for _, b in active.values() if b < center)])
      clear_right = min([right, *(a for a, _ in active.values() if a > center)])
      width = clear_right - clear_left
      blocking = sorted(key for key, (a, b) in active.items() if b == clear_left or a == clear_right)
    yield {
      "observed_m": width,
      "station_range_m": [low, high],
      "section_xyz_m": section_coordinates(elevation_m, direction, low + (high - low) / 2, clear_left, clear_right),
      "limiting_objects": blocking,
    }
