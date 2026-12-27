"""Multi-level process and cable routes on discrete rails, with collision and endpoint replay.

Points in metres, Z up. Top-entry terminals have vertical leads to the first service plane
above them. Levels and rails are input data. The objective is centreline length plus an
equivalent penalty for each right-angle turn. Sequential reservation is not a global optimum.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import heapq
from itertools import pairwise
import math

from .pex import _analyze_polyline_geometry


Point = tuple[float, float, float]
TOL = 1e-7


def _valid(v):
  return type(v) in (int, float) and math.isfinite(v)


def _point(p):
  if not isinstance(p, (list, tuple)) or len(p) != 3 or not all(_valid(v) for v in p):
    raise ValueError("expected three finite metre coordinates")
  return tuple(p)


@dataclass(frozen=True)
class Box:
  name: str
  lo: Point
  hi: Point

  def __post_init__(self):
    object.__setattr__(self, "lo", _point(self.lo))
    object.__setattr__(self, "hi", _point(self.hi))
    if (
      not isinstance(self.name, str)
      or not self.name.strip()
      or any(a >= b for a, b in zip(self.lo, self.hi, strict=True))
    ):
      raise ValueError(f"invalid volume {self.name}")

  def violates(self, a, b, offset):
    # Segment vs expanded box is exact in the L-infinity metric for an axial stroke.
    for i in range(3):
      if max(a[i], b[i]) <= self.lo[i] - offset + TOL or min(a[i], b[i]) >= self.hi[i] + offset - TOL:
        return False
    return True


@dataclass(frozen=True)
class Port:
  unit: str
  name: str
  point: Point

  def __post_init__(self):
    if not all(isinstance(s, str) and s.strip() for s in (self.name, self.unit)):
      raise ValueError("invalid terminal")
    object.__setattr__(self, "point", _point(self.point))


@dataclass(frozen=True)
class Link:
  net: str
  start: Port
  end: Port
  levels: tuple[float, ...]
  radius: float
  turn_cost: float
  bend_radius_m: float = 0

  @property
  def planning_radius(self):
    # The farthest point of a tangent quarter arc from the closer original ray.
    return self.radius + (1 - 1 / math.sqrt(2)) * self.bend_radius_m

  def __post_init__(self):
    if not isinstance(self.net, str) or not self.net.strip() or self.start.unit == self.end.unit:
      raise ValueError(f"invalid terminal pair {self.net}")
    if (
      not self.levels
      or any(not _valid(z) for z in self.levels)
      or len(set(self.levels)) != len(self.levels)
      or not _valid(self.radius)
      or self.radius <= 0
      or not _valid(self.turn_cost)
      or self.turn_cost < 0
      or not _valid(self.bend_radius_m)
      or (self.bend_radius_m != 0 and self.bend_radius_m <= self.radius)
    ):
      raise ValueError(f"{self.net}: invalid rail levels, service envelope or bend penalty")
    object.__setattr__(self, "levels", tuple(self.levels))


@dataclass(frozen=True)
class Piece:
  start: Point
  end: Point
  centre: Point | None = None

  @property
  def length(self):
    if self.centre is None:
      return math.dist(self.start, self.end)
    return math.dist(self.start, self.centre) * math.pi / 2


@dataclass(frozen=True)
class Path3D:
  net: str
  points: tuple[Point, ...]
  bend_radius_m: float = 0

  def __post_init__(self):
    if not isinstance(self.net, str) or not self.net.strip() or len(self.points) < 2:
      raise ValueError("invalid route")
    object.__setattr__(self, "points", tuple(_point(p) for p in self.points))

    if not _valid(self.bend_radius_m) or self.bend_radius_m < 0:
      raise ValueError("invalid bend radius")

  @property
  def polyline_length(self):
    return _analyze_polyline_geometry(self.points, net_id=self.net)[0]

  @property
  def pieces(self):
    """Trim each straight to its tangent points and insert actual circular elbows."""
    r = self.bend_radius_m
    parts = []
    last = None
    for i, (a, b) in enumerate(pairwise(self.points)):
      direction = _direction(a, b)
      if last and abs(last) == abs(direction):
        raise ValueError(f"{self.net}: adjacent strokes must be perpendicular")
      before = r if i else 0
      after = r if i < len(self.points) - 2 else 0
      if math.dist(a, b) <= before + after + TOL:
        raise ValueError(f"{self.net}: insufficient straight for bend tangency")
      j = abs(direction) - 1

      def shift(point, offset, axis=j, sign=direction):
        return tuple(x + (offset * (1 if sign > 0 else -1) if k == axis else 0) for k, x in enumerate(point))

      start, end = shift(a, before), shift(b, -after)
      if i and r:
        prev = parts[-1].end
        parts.append(Piece(prev, start, shift(prev, r)))
      parts.append(Piece(start, end))
      last = direction
    return tuple(parts)

  @property
  def length(self):
    return math.fsum(p.length for p in self.pieces) if self.bend_radius_m else self.polyline_length

  @property
  def bends(self):
    return _analyze_polyline_geometry(self.points, net_id=self.net)[1]

  def occupied(self, r):
    return tuple(
      Box(
        f"@{self.net}/{i}",
        tuple(min(x, y) - r for x, y in zip(a, b, strict=True)),
        tuple(max(x, y) + r for x, y in zip(a, b, strict=True)),
      )
      for i, (a, b) in enumerate(pairwise(self.points))
    )


def _direction(a, b):
  axes = [k for k in range(3) if a[k] != b[k]]
  if len(axes) != 1:
    raise ValueError("non-axial or zero-length route segment")
  i = axes[0]
  return (i + 1) if b[i] > a[i] else -(i + 1)


def _compact(pts):
  result = []
  for p in pts:
    if len(result) >= 2 and _direction(result[-2], result[-1]) == _direction(result[-1], p):
      result[-1] = p
    else:
      result.append(p)
  return tuple(result)


def _terminals(link, boxes, clearance):
  by_name = {b.name: b for b in boxes}
  if len(boxes) != len(by_name):
    raise ValueError("duplicate volume")
  result = []
  for port in (link.start, link.end):
    unit = by_name.get(port.unit)
    if (
      not unit
      or abs(unit.hi[2] - port.point[2]) > TOL
      or any(not unit.lo[i] + link.radius <= port.point[i] <= unit.hi[i] - link.radius for i in (0, 1))
    ):
      raise ValueError(f"{link.net}: {port.unit}.{port.name} is not on its top face")
    z = min(
      (
        h
        for h in link.levels
        if h >= port.point[2] + max(link.planning_radius + clearance, link.bend_radius_m + 2 * TOL)
      ),
      default=None,
    )
    if z is None:
      raise ValueError(f"{link.net}: no level above {port.unit}")
    result.append((port.point[0], port.point[1], z))
  return result


def _free(a, b, boxes, offset, owner=None):
  return all(o.name == owner or not o.violates(a, b, offset) for o in boxes)


def verify_route(link, route, boxes, clearance):
  """Recheck the continuous strokes including risers, not only the vertices visited by the search."""
  if not _valid(clearance) or clearance < 0:
    raise ValueError("invalid clearance")
  _terminals(link, boxes, clearance)
  pts = tuple(_point(p) for p in route.points)
  if (
    route.net != link.net
    or route.bend_radius_m != link.bend_radius_m
    or len(pts) < 4
    or pts[0] != _point(link.start.point)
    or pts[-1] != _point(link.end.point)
    or _direction(pts[0], pts[1]) != 3
    or _direction(pts[-2], pts[-1]) != -3
  ):
    raise ValueError(f"{link.net}: disconnected or reversed lead")
  for i, (a, b) in enumerate(pairwise(pts)):
    axis = abs(_direction(a, b))
    if i and axis == abs(_direction(pts[i - 1], a)):
      raise ValueError(f"{link.net}: redundant turn or reversal")
    if axis != 3 and a[2] not in link.levels:
      raise ValueError(f"{link.net}: off service plane")
    owner = link.start.unit if i == 0 else link.end.unit if i == len(pts) - 2 else None
    if not _free(a, b, boxes, link.planning_radius + clearance, owner):
      raise ValueError(f"{link.net}: blocked segment {i}")
  own = route.occupied(link.planning_radius)
  for i, (a, b) in enumerate(pairwise(pts)):
    if not _free(a, b, own[: max(0, i - 1)], link.planning_radius + clearance):
      raise ValueError(f"{link.net}: self intersection or short offset at {i}")
  if route.bends != len(pts) - 2 or not route.pieces:
    raise ValueError(f"{link.net}: incorrect bend count")


def route_3d(link, boxes, x_rails, y_rails, clearance):
  if not _valid(clearance) or clearance < 0:
    raise ValueError("invalid clearance")
  for axis in (x_rails, y_rails):
    if not all(_valid(c) for c in axis):
      raise ValueError("non-finite rail")
  p, q = _terminals(link, boxes, clearance)
  offset = link.planning_radius + clearance
  for port, point in zip((link.start, link.end), (p, q), strict=True):
    if not _free(port.point, point, boxes, offset, port.unit):
      raise ValueError(f"{link.net}: blocked lead at {port.unit}")
  axes = [sorted({*arr, p[i], q[i]}) for i, arr in enumerate([x_rails, y_rails, link.levels])]
  positions = [{x: i for i, x in enumerate(line)} for line in axes]
  # A turn consumes a tangent of length R on each neighbouring stroke. Keep only
  # the distance still relevant to the next turn, otherwise the graph is unbounded.
  needed = 2 * link.bend_radius_m + 2 * TOL if link.bend_radius_m else 0
  best = {(p, 3, needed): 0.0}
  back = {}
  heap = [(math.dist(p, q), 0.0, p, 3, needed)]

  @lru_cache(maxsize=None)
  def can_go(a, b):
    return _free(a, b, boxes, offset)

  while heap:
    _, g, a, previous, run = heapq.heappop(heap)
    if g != best[a, previous, run]:
      continue
    if a == q and (previous == -3 or (abs(previous) != 3 and run >= needed)):
      history = [q]
      state = a, previous, run
      while state in back:
        state = back[state]
        history.append(state[0])
      pts = _compact([_point(link.start.point), *reversed(history), _point(link.end.point)])
      route = Path3D(link.net, pts, link.bend_radius_m)
      verify_route(link, route, boxes, clearance)
      return route
    for i, line in enumerate(axes):
      here = positions[i][a[i]]
      for step in (-1, 1):
        direction = step * (i + 1)
        if direction == -previous or (direction != previous and run < needed) or not 0 <= here + step < len(line):
          continue
        b = (*a[:i], line[here + step], *a[i + 1 :])
        if not can_go(min(a, b), max(a, b)):
          continue
        cost = g + abs(b[i] - a[i]) + (link.turn_cost if direction != previous else 0)
        nxt = min(needed, (run if direction == previous else 0) + abs(b[i] - a[i]))
        if cost >= best.get((b, direction, nxt), math.inf) - TOL:
          continue
        best[b, direction, nxt] = cost
        back[b, direction, nxt] = a, previous, run
        d_left = sum(abs(v - u) for u, v in zip(b, q, strict=True))
        if b == q and abs(direction) != 3:
          d_left += link.turn_cost
        heapq.heappush(heap, (cost + d_left, cost, b, direction, nxt))
  raise ValueError(f"{link.net}: no connected path over the available rails")


def route_bundle(links, boxes, x_rails, y_rails, clearance):
  """Reserve complete swept envelopes in caller-defined priority order. No straight-line fallback."""
  if not _valid(clearance) or clearance < 0:
    raise ValueError("invalid clearance")
  if not links or len({r.net for r in links}) != len(links):
    raise ValueError("empty or duplicate net")
  ports = [(p.unit, p.name) for r in links for p in [r.start, r.end]]
  if len(set(ports)) != len(ports):
    raise ValueError("duplicate service port")
  occupied = list(boxes)
  paths = {}
  # Reserve every pending equipment riser first. A greedy first leg must not cap another nozzle.
  reserved = {}
  for task in links:
    ends = _terminals(task, boxes, clearance)
    reserved[task.net] = [
      v
      for i, (end, port) in enumerate(zip(ends, (task.start, task.end), strict=True))
      for v in Path3D(task.net + f"/lead{i}", (_point(port.point), end)).occupied(task.planning_radius)
    ]
  for link in links:
    del reserved[link.net]
    leads = [b for items in reserved.values() for b in items]
    path = route_3d(link, [*occupied, *leads], x_rails, y_rails, clearance)
    occupied.extend(path.occupied(link.planning_radius))
    paths[link.net] = path
  return paths
