"""Obstacle-aware AIDC floorplan placement and orthogonal A* 3D routing (P&R) solver.

Replaces unconstrained rectangular grid assumptions with deterministic, collision-free
placement around real structural columns, shafts, and keep-out zones, coupled with an
obstacle-avoiding orthogonal A* router for TCS liquid headers and overhead busways.
"""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Any


@dataclass(frozen=True)
class SiteObstacle:
  obstacle_id: str
  kind: str  # "column" | "shaft" | "keepout"
  x_min: float
  y_min: float
  x_max: float
  y_max: float
  height_m: float = 4.5
  clearance_m: float = 0.15

  def expanded_bounds(self) -> tuple[float, float, float, float]:
    c = self.clearance_m
    return (self.x_min - c, self.y_min - c, self.x_max + c, self.y_max + c)


@dataclass(frozen=True)
class PlacedUnit:
  unit_id: str
  kind: str  # "liquid-rack" | "air-rack" | "cdu"
  row_index: int
  x_min: float
  y_min: float
  x_max: float
  y_max: float
  height_m: float

  @property
  def cx(self) -> float:
    return 0.5 * (self.x_min + self.x_max)

  @property
  def cy(self) -> float:
    return 0.5 * (self.y_min + self.y_max)

  @property
  def width_m(self) -> float:
    return self.x_max - self.x_min

  @property
  def depth_m(self) -> float:
    return self.y_max - self.y_min


@dataclass(frozen=True)
class RoutedNet:
  net_id: str
  discipline: str  # "tcs" | "electrical"
  waypoints_3d: tuple[tuple[float, float, float], ...]
  length_m: float
  bend_count: int
  dn_mm: int | None = None


@dataclass(frozen=True)
class PnrSolution:
  hall_length_m: float
  hall_width_m: float
  used_length_m: float
  used_width_m: float
  obstacles: tuple[SiteObstacle, ...]
  units: tuple[PlacedUnit, ...]
  routes: tuple[RoutedNet, ...]
  liquid_racks_placed: int
  air_racks_placed: int
  cdus_placed: int
  drc_violations: tuple[str, ...]
  obstacle_collision_count: int
  unit_collision_count: int
  tcs_total_length_m: float
  tcs_total_bends: int
  busway_total_length_m: float
  busway_total_bends: int

  @property
  def liquid_racks(self) -> tuple[PlacedUnit, ...]:
    return tuple(u for u in self.units if u.kind == "liquid-rack")

  @property
  def air_racks(self) -> tuple[PlacedUnit, ...]:
    return tuple(u for u in self.units if u.kind == "air-rack")

  @property
  def cdus(self) -> tuple[PlacedUnit, ...]:
    return tuple(u for u in self.units if u.kind == "cdu")

  def to_pex_routing_payload(self, project_name: str) -> dict[str, Any]:
    """Emit a standard Texsys PEX routing JSON payload from the synthesized 3D routes."""
    return {
      "schema_version": 1,
      "project_name": project_name,
      "source": "texsys-datacenter-obstacle-aware-pnr",
      "routes": [
        {
          "net_id": r.net_id,
          "discipline": r.discipline,
          "dn_mm": r.dn_mm,
          "waypoints": [[round(p[0], 3), round(p[1], 3), round(p[2], 3)] for p in r.waypoints_3d],
          "length_m": round(r.length_m, 3),
          "bend_count": r.bend_count,
        }
        for r in self.routes
      ],
    }


def parse_obstacles(raw_list: Any) -> tuple[SiteObstacle, ...]:
  """Parse obstacle definitions from aidc.intent.json or hall IR format."""
  if not isinstance(raw_list, list):
    return ()
  out: list[SiteObstacle] = []
  for idx, item in enumerate(raw_list, 1):
    if not isinstance(item, dict):
      continue
    oid = str(item.get("id") or f"OBS-{idx:02d}")
    kind = str(item.get("kind") or "column")
    clearance = float(item.get("clearance_m", 0.15))
    if isinstance(item.get("origin_m"), list) and isinstance(item.get("size_m"), list):
      ox, oy = float(item["origin_m"][0]), float(item["origin_m"][1])
      sx, sy = float(item["size_m"][0]), float(item["size_m"][1])
      hz = float(item["size_m"][2]) if len(item["size_m"]) >= 3 else 4.5
      out.append(SiteObstacle(oid, kind, ox, oy, ox + sx, oy + sy, hz, clearance))
    else:
      x0 = float(item["x"])
      y0 = float(item["y"])
      w = float(item["width_m"])
      d = float(item["depth_m"])
      hz = float(item.get("height_m", 4.5))
      out.append(SiteObstacle(oid, kind, x0, y0, x0 + w, y0 + d, hz, clearance))
  return tuple(out)


def _aabb_overlaps(
  a: tuple[float, float, float, float],
  b: tuple[float, float, float, float],
  eps: float = 1e-6,
) -> bool:
  return (a[0] < b[2] - eps) and (a[2] > b[0] + eps) and (a[1] < b[3] - eps) and (a[3] > b[1] + eps)


def _subtract_intervals(
  base: tuple[float, float],
  blocked: list[tuple[float, float]],
) -> list[tuple[float, float]]:
  """Subtract blocked 1D intervals from [base_lo, base_hi] and return sorted free spans."""
  lo, hi = base
  if hi <= lo:
    return []
  if not blocked:
    return [(lo, hi)]
  merged: list[tuple[float, float]] = []
  for b_lo, b_hi in sorted(blocked):
    if b_hi <= lo or b_lo >= hi:
      continue
    c_lo = max(lo, b_lo)
    c_hi = min(hi, b_hi)
    if merged and c_lo <= merged[-1][1] + 1e-9:
      merged[-1] = (merged[-1][0], max(merged[-1][1], c_hi))
    else:
      merged.append((c_lo, c_hi))
  free: list[tuple[float, float]] = []
  cursor = lo
  for b_lo, b_hi in merged:
    if b_lo > cursor + 1e-6:
      free.append((cursor, b_lo))
    cursor = max(cursor, b_hi)
  if hi > cursor + 1e-6:
    free.append((cursor, hi))
  return free


def _polyline_metrics(pts: list[tuple[float, float, float]]) -> tuple[float, int]:
  if len(pts) < 2:
    return 0.0, 0
  # Remove consecutive duplicates & collinear intermediates
  cleaned: list[tuple[float, float, float]] = [pts[0]]
  for p in pts[1:]:
    if math.dist(p, cleaned[-1]) > 1e-6:
      cleaned.append(p)
  if len(cleaned) < 2:
    return 0.0, 0
  simplified: list[tuple[float, float, float]] = [cleaned[0]]
  for i in range(1, len(cleaned) - 1):
    a, b, c = simplified[-1], cleaned[i], cleaned[i + 1]
    v1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    v2 = (c[0] - b[0], c[1] - b[1], c[2] - b[2])
    l1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2 + v1[2] ** 2)
    l2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2 + v2[2] ** 2)
    if l1 > 1e-9 and l2 > 1e-9:
      dot = (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (l1 * l2)
      if dot > 0.999:
        continue
    simplified.append(b)
  simplified.append(cleaned[-1])

  total_len = 0.0
  bends = 0
  for i in range(len(simplified) - 1):
    total_len += math.dist(simplified[i], simplified[i + 1])
  for i in range(1, len(simplified) - 1):
    a, b, c = simplified[i - 1], simplified[i], simplified[i + 1]
    v1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    v2 = (c[0] - b[0], c[1] - b[1], c[2] - b[2])
    l1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2 + v1[2] ** 2)
    l2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2 + v2[2] ** 2)
    if l1 > 1e-9 and l2 > 1e-9:
      cos_a = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (l1 * l2)))
      if math.degrees(math.acos(cos_a)) >= 20.0:
        bends += 1
  return total_len, bends


def _astar_orthogonal_2d(
  start_xy: tuple[float, float],
  goal_xy: tuple[float, float],
  hall_length_m: float,
  hall_width_m: float,
  obstacles: tuple[SiteObstacle, ...],
  *,
  grid_step_m: float = 0.5,
  turn_penalty_m: float = 0.65,
) -> list[tuple[float, float]]:
  """Obstacle-avoiding 2D orthogonal A* router with explicit 90-degree turn minimization."""
  nx = max(4, int(math.ceil(hall_length_m / grid_step_m)) + 1)
  ny = max(4, int(math.ceil(hall_width_m / grid_step_m)) + 1)

  def to_cell(x: float, y: float) -> tuple[int, int]:
    return (
      max(0, min(nx - 1, int(round(x / grid_step_m)))),
      max(0, min(ny - 1, int(round(y / grid_step_m)))),
    )

  def to_xy(ix: int, iy: int) -> tuple[float, float]:
    return (min(hall_length_m, ix * grid_step_m), min(hall_width_m, iy * grid_step_m))

  blocked: set[tuple[int, int]] = set()
  for obs in obstacles:
    x0, y0, x1, y1 = obs.expanded_bounds()
    ix0 = max(0, int(math.floor(x0 / grid_step_m)))
    ix1 = min(nx - 1, int(math.ceil(x1 / grid_step_m)))
    iy0 = max(0, int(math.floor(y0 / grid_step_m)))
    iy1 = min(ny - 1, int(math.ceil(y1 / grid_step_m)))
    for ix in range(ix0, ix1 + 1):
      for iy in range(iy0, iy1 + 1):
        blocked.add((ix, iy))

  sc = to_cell(*start_xy)
  gc = to_cell(*goal_xy)
  blocked.discard(sc)
  blocked.discard(gc)

  # State: (ix, iy, dir_idx) where dir_idx in {0:(1,0), 1:(-1,0), 2:(0,1), 3:(0,-1), -1:start}
  dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
  open_heap: list[tuple[float, float, int, int, int]] = []
  h0 = (abs(gc[0] - sc[0]) + abs(gc[1] - sc[1])) * grid_step_m
  heapq.heappush(open_heap, (h0, 0.0, sc[0], sc[1], -1))
  best_g: dict[tuple[int, int, int], float] = {(sc[0], sc[1], -1): 0.0}
  parent: dict[tuple[int, int, int], tuple[int, int, int]] = {}
  goal_state: tuple[int, int, int] | None = None

  while open_heap:
    _f, g, ix, iy, prev_d = heapq.heappop(open_heap)
    state = (ix, iy, prev_d)
    if g > best_g.get(state, float("inf")) + 1e-9:
      continue
    if (ix, iy) == gc:
      goal_state = state
      break
    for d_idx, (dx, dy) in enumerate(dirs):
      nx_i, ny_i = ix + dx, iy + dy
      if not (0 <= nx_i < nx and 0 <= ny_i < ny):
        continue
      if (nx_i, ny_i) in blocked:
        continue
      step_cost = grid_step_m + (turn_penalty_m if (prev_d != -1 and prev_d != d_idx) else 0.0)
      ng = g + step_cost
      nstate = (nx_i, ny_i, d_idx)
      if ng < best_g.get(nstate, float("inf")) - 1e-9:
        best_g[nstate] = ng
        parent[nstate] = state
        nh = (abs(gc[0] - nx_i) + abs(gc[1] - ny_i)) * grid_step_m
        heapq.heappush(open_heap, (ng + nh, ng, nx_i, ny_i, d_idx))

  if goal_state is None:
    # Fallback L-bend if completely enclosed
    return [start_xy, (goal_xy[0], start_xy[1]), goal_xy]

  cells: list[tuple[int, int]] = []
  cur = goal_state
  while True:
    cells.append((cur[0], cur[1]))
    if cur not in parent:
      break
    cur = parent[cur]
  cells.reverse()

  pts: list[tuple[float, float]] = [start_xy]
  for c in cells[1:-1]:
    pts.append(to_xy(c[0], c[1]))
  pts.append(goal_xy)

  # Compress collinear 2D points
  compressed: list[tuple[float, float]] = [pts[0]]
  for i in range(1, len(pts) - 1):
    a, b, c = compressed[-1], pts[i], pts[i + 1]
    if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) < 1e-6:
      continue
    compressed.append(b)
  compressed.append(pts[-1])
  return compressed


def place_and_route_hall(
  *,
  hall_length_m: float,
  hall_width_m: float,
  liquid_rack_count: int,
  air_rack_count: int,
  rack_width_m: float,
  rack_depth_m: float,
  rack_height_m: float = 2.495,
  row_count: int,
  aisle_width_m: float,
  cdu_total: int,
  cdu_topology: str,
  cdu_width_m: float = 0.9,
  cdu_depth_m: float = 1.243,
  cdu_height_m: float = 2.069,
  tcs_header_dn_mm: int = 200,
  obstacles: tuple[SiteObstacle, ...] = (),
  enable_astar_routing: bool = True,
) -> PnrSolution:
  """Place racks & CDUs around site obstacles with zero collisions and route 3D TCS/busway networks."""
  x_margin_left = 1.4
  x_margin_right = 1.4
  y_margin = 1.4
  cdu_gallery_w = (max(cdu_depth_m, cdu_width_m) + 1.8) if cdu_topology == "end-of-row" else 0.0
  row_x_end = hall_length_m - x_margin_right - cdu_gallery_w

  row_pitch = rack_depth_m + aisle_width_m
  total_rows_span = row_count * rack_depth_m + max(0, row_count - 1) * aisle_width_m
  drc_violations: list[str] = []

  if total_rows_span + 2.0 * y_margin > hall_width_m + 1e-6:
    drc_violations.append(
      f"pnr-row-span:{total_rows_span + 2.0 * y_margin:.2f}m>{hall_width_m:.2f}m"
    )
  if row_x_end <= x_margin_left + rack_width_m:
    drc_violations.append(
      f"pnr-x-span-exhausted:usable={row_x_end - x_margin_left:.2f}m"
    )

  # Center the row array vertically within the available hall width
  y_origin = max(y_margin, 0.5 * (hall_width_m - total_rows_span))
  placed: list[PlacedUnit] = []
  cdu_units: list[PlacedUnit] = []
  liq_placed = 0
  air_placed = 0

  # 1. Place End-of-Row CDUs in the right mechanical gallery (avoiding obstacles)
  if cdu_topology == "end-of-row":
    cdu_x0 = max(row_x_end + 0.6, hall_length_m - x_margin_right - cdu_depth_m)
    cdu_x1 = cdu_x0 + cdu_depth_m
    blocked_y: list[tuple[float, float]] = []
    for obs in obstacles:
      ox0, oy0, ox1, oy1 = obs.expanded_bounds()
      if ox0 < cdu_x1 and ox1 > cdu_x0:
        blocked_y.append((oy0, oy1))
    free_y_spans = _subtract_intervals((y_margin, hall_width_m - y_margin), blocked_y)
    cdu_gap = 0.35
    for span_lo, span_hi in free_y_spans:
      cur_y = span_lo
      while len(cdu_units) < cdu_total and cur_y + cdu_width_m <= span_hi + 1e-6:
        u = PlacedUnit(
          unit_id=f"CDU-{len(cdu_units) + 1:02d}",
          kind="cdu",
          row_index=-1,
          x_min=cdu_x0,
          y_min=cur_y,
          x_max=cdu_x1,
          y_max=cur_y + cdu_width_m,
          height_m=cdu_height_m,
        )
        cdu_units.append(u)
        placed.append(u)
        cur_y += cdu_width_m + cdu_gap

  # 2. Compute collision-free x-intervals for every rack row (explicitly jumping over columns!)
  row_intervals: list[tuple[int, float, float, list[tuple[float, float]]]] = []
  for r_idx in range(row_count):
    y0 = y_origin + r_idx * row_pitch
    y1 = y0 + rack_depth_m
    band_depth = max(rack_depth_m, cdu_depth_m if cdu_topology == "in-row-distributed" else rack_depth_m)
    band_y0 = y0 - 0.5 * (band_depth - rack_depth_m)
    band_y1 = y1 + 0.5 * (band_depth - rack_depth_m)
    blocked_x: list[tuple[float, float]] = []
    for obs in obstacles:
      ox0, oy0, ox1, oy1 = obs.expanded_bounds()
      if oy0 < band_y1 and oy1 > band_y0:
        blocked_x.append((ox0, ox1))
    free_x = _subtract_intervals((x_margin_left, row_x_end), blocked_x)
    row_intervals.append((r_idx, y0, y1, free_x))

  # Target balanced distribution across rows
  liq_per_row_target = math.ceil(liquid_rack_count / max(1, row_count))
  cdus_per_row_target = math.ceil(cdu_total / max(1, row_count)) if cdu_topology == "in-row-distributed" else 0

  # 3. Pack CDUs (if in-row) + liquid racks + air racks strictly inside free intervals
  for r_idx, y0, y1, free_x in row_intervals:
    row_cdus = 0
    row_liq = 0
    cdu_slot_stride = max(2, liq_per_row_target // max(1, cdus_per_row_target)) if cdus_per_row_target > 0 else 999
    for span_lo, span_hi in free_x:
      cursor = span_lo
      while cursor + rack_width_m <= span_hi + 1e-6:
        # Insert distributed in-row CDU at balanced stride if needed & space permits
        if (
          cdu_topology == "in-row-distributed"
          and len(cdu_units) < cdu_total
          and row_cdus < cdus_per_row_target
          and (row_liq > 0 and row_liq % cdu_slot_stride == 0)
          and cursor + cdu_width_m + 0.2 <= span_hi + 1e-6
        ):
          u = PlacedUnit(
            unit_id=f"CDU-{len(cdu_units) + 1:02d}",
            kind="cdu",
            row_index=r_idx,
            x_min=cursor,
            y_min=y0,
            x_max=cursor + cdu_width_m,
            y_max=y0 + min(rack_depth_m, cdu_depth_m),
            height_m=cdu_height_m,
          )
          cdu_units.append(u)
          placed.append(u)
          row_cdus += 1
          cursor += cdu_width_m + 0.2
          continue

        if liq_placed < liquid_rack_count and row_liq < liq_per_row_target:
          liq_placed += 1
          row_liq += 1
          placed.append(
            PlacedUnit(
              unit_id=f"LR-{liq_placed:03d}",
              kind="liquid-rack",
              row_index=r_idx,
              x_min=cursor,
              y_min=y0,
              x_max=cursor + rack_width_m,
              y_max=y1,
              height_m=rack_height_m,
            )
          )
          cursor += rack_width_m
        elif air_placed < air_rack_count:
          air_placed += 1
          placed.append(
            PlacedUnit(
              unit_id=f"AR-{air_placed:03d}",
              kind="air-rack",
              row_index=r_idx,
              x_min=cursor,
              y_min=y0,
              x_max=cursor + rack_width_m,
              y_max=y1,
              height_m=rack_height_m,
            )
          )
          cursor += rack_width_m
        else:
          break

  # Second pass: place any spill-over liquid racks / in-row CDUs / air racks into remaining row capacity
  if liq_placed < liquid_rack_count or air_placed < air_rack_count or len(cdu_units) < cdu_total:
    for r_idx, y0, y1, free_x in row_intervals:
      row_existing = [
        (u.x_min, u.x_max)
        for u in placed
        if u.row_index == r_idx
      ]
      for span_lo, span_hi in free_x:
        sub_free = _subtract_intervals((span_lo, span_hi), row_existing)
        for s_lo, s_hi in sub_free:
          cursor = s_lo
          while cursor + rack_width_m <= s_hi + 1e-6:
            if cdu_topology == "in-row-distributed" and len(cdu_units) < cdu_total and cursor + cdu_width_m <= s_hi + 1e-6:
              u = PlacedUnit(
                unit_id=f"CDU-{len(cdu_units) + 1:02d}",
                kind="cdu",
                row_index=r_idx,
                x_min=cursor,
                y_min=y0,
                x_max=cursor + cdu_width_m,
                y_max=y0 + min(rack_depth_m, cdu_depth_m),
                height_m=cdu_height_m,
              )
              cdu_units.append(u)
              placed.append(u)
              cursor += cdu_width_m + 0.2
            elif liq_placed < liquid_rack_count:
              liq_placed += 1
              placed.append(
                PlacedUnit(
                  unit_id=f"LR-{liq_placed:03d}",
                  kind="liquid-rack",
                  row_index=r_idx,
                  x_min=cursor,
                  y_min=y0,
                  x_max=cursor + rack_width_m,
                  y_max=y1,
                  height_m=rack_height_m,
                )
              )
              cursor += rack_width_m
            elif air_placed < air_rack_count:
              air_placed += 1
              placed.append(
                PlacedUnit(
                  unit_id=f"AR-{air_placed:03d}",
                  kind="air-rack",
                  row_index=r_idx,
                  x_min=cursor,
                  y_min=y0,
                  x_max=cursor + rack_width_m,
                  y_max=y1,
                  height_m=rack_height_m,
                )
              )
              cursor += rack_width_m
            else:
              break

  # 4. Exact AABB DRC Collision & Placement Completeness Verification
  obs_collisions = 0
  unit_collisions = 0
  for u in placed:
    ub = (u.x_min, u.y_min, u.x_max, u.y_max)
    if u.x_min < -1e-6 or u.y_min < -1e-6 or u.x_max > hall_length_m + 1e-6 or u.y_max > hall_width_m + 1e-6:
      drc_violations.append(f"pnr-out-of-bounds:{u.unit_id}")
    for obs in obstacles:
      if _aabb_overlaps(ub, obs.expanded_bounds()):
        obs_collisions += 1
        drc_violations.append(f"pnr-obstacle-collision:{u.unit_id}<->{obs.obstacle_id}")
  for i in range(len(placed)):
    ua = (placed[i].x_min, placed[i].y_min, placed[i].x_max, placed[i].y_max)
    for j in range(i + 1, len(placed)):
      ub = (placed[j].x_min, placed[j].y_min, placed[j].x_max, placed[j].y_max)
      if _aabb_overlaps(ua, ub):
        unit_collisions += 1
        drc_violations.append(f"pnr-unit-overlap:{placed[i].unit_id}<->{placed[j].unit_id}")

  if liq_placed < liquid_rack_count:
    drc_violations.append(f"pnr-unplaced-liquid-racks:{liq_placed}/{liquid_rack_count}")
  if air_placed < air_rack_count:
    drc_violations.append(f"pnr-unplaced-air-racks:{air_placed}/{air_rack_count}")
  if len(cdu_units) < cdu_total:
    drc_violations.append(f"pnr-unplaced-cdus:{len(cdu_units)}/{cdu_total}")

  # 5. Obstacle-Avoiding Orthogonal A* 3D Routing (TCS Liquid Headers + Overhead Busways)
  routes: list[RoutedNet] = []
  tcs_len = 0.0
  tcs_bends = 0
  bus_len = 0.0
  bus_bends = 0

  if enable_astar_routing and placed and cdu_units:
    # TCS Supply + Return (x2 factor for paired supply/return ring) from nearest CDU to each liquid row
    rows_with_liquid: dict[int, list[PlacedUnit]] = {}
    rows_all_racks: dict[int, list[PlacedUnit]] = {}
    for u in placed:
      if u.kind == "liquid-rack":
        rows_with_liquid.setdefault(u.row_index, []).append(u)
      if u.kind in {"liquid-rack", "air-rack"}:
        rows_all_racks.setdefault(u.row_index, []).append(u)

    for r_idx, lracks in sorted(rows_with_liquid.items()):
      lracks_sorted = sorted(lracks, key=lambda u: u.x_min)
      row_start = (lracks_sorted[0].cx, lracks_sorted[0].y_max + 0.15)
      row_end = (lracks_sorted[-1].cx, lracks_sorted[-1].y_max + 0.15)
      nearest_cdu = min(cdu_units, key=lambda c: abs(c.cx - row_end[0]) + abs(c.cy - row_end[1]))
      cdu_port = (nearest_cdu.cx, nearest_cdu.cy)
      # Route CDU -> row_end -> row_start via obstacle-avoiding A*
      leg1 = _astar_orthogonal_2d(cdu_port, row_end, hall_length_m, hall_width_m, obstacles)
      leg2 = _astar_orthogonal_2d(row_end, row_start, hall_length_m, hall_width_m, obstacles)
      full_2d = leg1 + leg2[1:]
      # Supply header at z=2.70m, Return header at z=2.85m
      for side, z_m in (("SUP", 2.70), ("RET", 2.85)):
        pts_3d = [(cdu_port[0], cdu_port[1], 2.05)] + [(p[0], p[1], z_m) for p in full_2d]
        l_m, b_cnt = _polyline_metrics(pts_3d)
        tcs_len += l_m
        tcs_bends += b_cnt
        routes.append(
          RoutedNet(
            net_id=f"TCS-ROW{r_idx + 1}-{side}",
            discipline="tcs",
            waypoints_3d=tuple(pts_3d),
            length_m=l_m,
            bend_count=b_cnt,
            dn_mm=tcs_header_dn_mm,
          )
        )

    # Overhead Busway A/B feeders from left electrical gallery (x=0.6) to each rack row
    elec_gallery_x = 0.6
    for r_idx, racks in sorted(rows_all_racks.items()):
      racks_sorted = sorted(racks, key=lambda u: u.x_min)
      row_y = racks_sorted[0].cy
      src_xy = (elec_gallery_x, row_y)
      dst_xy = (racks_sorted[-1].cx, row_y)
      path_2d = _astar_orthogonal_2d(src_xy, dst_xy, hall_length_m, hall_width_m, obstacles)
      pts_3d = [(p[0], p[1], 3.05) for p in path_2d]
      l_m, b_cnt = _polyline_metrics(pts_3d)
      bus_len += l_m
      bus_bends += b_cnt
      routes.append(
        RoutedNet(
          net_id=f"BUSWAY-ROW{r_idx + 1}-AB",
          discipline="electrical",
          waypoints_3d=tuple(pts_3d),
          length_m=l_m,
          bend_count=b_cnt,
        )
      )

  used_l = max((u.x_max for u in placed), default=0.0) + x_margin_right
  used_w = max((u.y_max for u in placed), default=0.0) + y_margin

  return PnrSolution(
    hall_length_m=round(hall_length_m, 3),
    hall_width_m=round(hall_width_m, 3),
    used_length_m=round(min(hall_length_m, used_l), 3),
    used_width_m=round(min(hall_width_m, used_w), 3),
    obstacles=obstacles,
    units=tuple(placed),
    routes=tuple(routes),
    liquid_racks_placed=liq_placed,
    air_racks_placed=air_placed,
    cdus_placed=len(cdu_units),
    drc_violations=tuple(drc_violations),
    obstacle_collision_count=obs_collisions,
    unit_collision_count=unit_collisions,
    tcs_total_length_m=round(tcs_len, 2),
    tcs_total_bends=tcs_bends,
    busway_total_length_m=round(bus_len, 2),
    busway_total_bends=bus_bends,
  )


def render_pnr_solution_usda(
  project_name: str,
  candidate_id: str,
  solution: PnrSolution,
  buffer_tank_m3: float,
) -> str:
  """Render an OpenUSD (.usda) 3D scene with structural obstacles, collision-free units, and routed 3D pipes/busways."""
  hl = solution.hall_length_m
  hw = solution.hall_width_m
  lines = [
    '#usda 1.0',
    '(',
    '  upAxis = "Z"',
    '  metersPerUnit = 1.0',
    f'  doc = "Texsys SysDA Obstacle-Aware P&R Champion: {project_name} ({candidate_id})"',
    ')',
    '',
    'def Xform "AidcHall" {',
    '  def Cube "FloorSlab" {',
    '    double size = 1',
    f'    double3 xformOp:translate = ({hl / 2:.3f}, {hw / 2:.3f}, -0.15)',
    f'    float3 xformOp:scale = ({hl:.3f}, {hw:.3f}, 0.30)',
    '    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    '    color3f[] primvars:displayColor = [(0.16, 0.20, 0.26)]',
    '  }',
  ]

  if solution.obstacles:
    lines.append('  def Xform "StructuralObstacles" {')
    for obs in solution.obstacles:
      cx = 0.5 * (obs.x_min + obs.x_max)
      cy = 0.5 * (obs.y_min + obs.y_max)
      sx = obs.x_max - obs.x_min
      sy = obs.y_max - obs.y_min
      safe_id = obs.obstacle_id.replace("-", "_")
      lines.extend([
        f'    def Cube "{safe_id}" {{',
        '      double size = 1',
        f'      double3 xformOp:translate = ({cx:.3f}, {cy:.3f}, {obs.height_m / 2:.3f})',
        f'      float3 xformOp:scale = ({sx:.3f}, {sy:.3f}, {obs.height_m:.3f})',
        '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
        '      color3f[] primvars:displayColor = [(0.58, 0.56, 0.52)]',
        '    }',
      ])
    lines.append('  }')

  lines.append('  def Xform "Equipment" {')
  color_map = {
    "liquid-rack": "(0.14, 0.54, 0.80)",
    "air-rack": "(0.36, 0.44, 0.54)",
    "cdu": "(0.12, 0.74, 0.54)",
  }
  for u in solution.units:
    safe_id = u.unit_id.replace("-", "_")
    lines.extend([
      f'    def Cube "{safe_id}" {{',
      '      double size = 1',
      f'      double3 xformOp:translate = ({u.cx:.3f}, {u.cy:.3f}, {u.height_m / 2:.3f})',
      f'      float3 xformOp:scale = ({max(0.1, u.width_m - 0.03):.3f}, {u.depth_m:.3f}, {u.height_m:.3f})',
      '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
      f'      color3f[] primvars:displayColor = [{color_map.get(u.kind, "(0.5, 0.5, 0.5)")}]',
      '    }',
    ])
  lines.append('  }')

  if solution.routes:
    lines.append('  def Xform "RoutedNetworks" {')
    placed_boxes: list[tuple[float, float, float, float, float, float]] = [
      (u.cx - max(0.1, u.width_m - 0.03) / 2.0, u.cy - u.depth_m / 2.0, 0.0,
       u.cx + max(0.1, u.width_m - 0.03) / 2.0, u.cy + u.depth_m / 2.0, u.height_m)
      for u in solution.units
    ] + [
      (obs.x_min, obs.y_min, 0.0, obs.x_max, obs.y_max, obs.height_m)
      for obs in solution.obstacles
    ]

    def _trim_along_axis(box: tuple[float, float, float, float, float, float], axis: int) -> list[tuple[float, float, float, float, float, float]]:
      pieces = [box]
      eps = 1e-4
      o1, o2 = (axis + 1) % 3, (axis + 2) % 3
      for other in placed_boxes:
        next_pieces: list[tuple[float, float, float, float, float, float]] = []
        for cur in pieces:
          if (min(cur[o1 + 3], other[o1 + 3]) - max(cur[o1], other[o1]) <= eps
              or min(cur[o2 + 3], other[o2 + 3]) - max(cur[o2], other[o2]) <= eps
              or other[axis + 3] <= cur[axis] + eps
              or other[axis] >= cur[axis + 3] - eps):
            next_pieces.append(cur)
            continue
          if other[axis] > cur[axis] + 1e-3:
            p_lo = list(cur)
            p_lo[axis + 3] = other[axis]
            next_pieces.append(tuple(p_lo))  # type: ignore[arg-type]
          if cur[axis + 3] > other[axis + 3] + 1e-3:
            p_hi = list(cur)
            p_hi[axis] = other[axis + 3]
            next_pieces.append(tuple(p_hi))  # type: ignore[arg-type]
        pieces = next_pieces
      return [p for p in pieces if (p[3] - p[0]) >= 6e-3 and (p[4] - p[1]) >= 6e-3 and (p[5] - p[2]) >= 6e-3]

    for r in solution.routes:
      r_id = r.net_id.replace("-", "_")
      col = "(0.20, 0.72, 0.96)" if "SUP" in r.net_id else ("(0.92, 0.36, 0.32)" if "RET" in r.net_id else "(0.94, 0.72, 0.22)")
      thick = 0.14 if r.discipline == "tcs" else 0.18
      half = thick * 0.5
      for s_idx in range(len(r.waypoints_3d) - 1):
        a = r.waypoints_3d[s_idx]
        b = r.waypoints_3d[s_idx + 1]
        dx, dy, dz = abs(b[0] - a[0]), abs(b[1] - a[1]), abs(b[2] - a[2])
        if max(dx, dy, dz) < 1e-4:
          continue
        if dx >= dy and dx >= dz:
          axis = 0
          raw = (min(a[0], b[0]) - half, a[1] - half, a[2] - half, max(a[0], b[0]) + half, a[1] + half, a[2] + half)
        elif dy >= dz:
          axis = 1
          raw = (a[0] - half, min(a[1], b[1]) - half, a[2] - half, a[0] + half, max(a[1], b[1]) + half, a[2] + half)
        else:
          axis = 2
          raw = (a[0] - half, a[1] - half, min(a[2], b[2]) - half, a[0] + half, a[1] + half, max(a[2], b[2]) + half)
        segs = _trim_along_axis(raw, axis)
        for p_idx, (x0, y0, z0, x1, y1, z1) in enumerate(segs):
          placed_boxes.append((x0, y0, z0, x1, y1, z1))
          mx, my, mz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
          sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
          suffix = "" if p_idx == 0 else f"_{p_idx}"
          lines.extend([
            f'    def Cube "{r_id}_S{s_idx:02d}{suffix}" {{',
            '      double size = 1',
            f'      double3 xformOp:translate = ({mx:.4f}, {my:.4f}, {mz:.4f})',
            f'      float3 xformOp:scale = ({sx:.4f}, {sy:.4f}, {sz:.4f})',
            '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
            f'      color3f[] primvars:displayColor = [{col}]',
            '    }',
          ])
    lines.append('  }')

  tank_r = max(0.8, math.sqrt(max(1.0, buffer_tank_m3) / (math.pi * 4.0)))
  lines.extend([
    '  def Cylinder "ThermalBufferTank" {',
    f'    double radius = {tank_r:.3f}',
    '    double height = 4.0',
    f'    double3 xformOp:translate = ({hl + tank_r + 1.5:.3f}, {hw / 2:.3f}, 2.0)',
    '    uniform token[] xformOpOrder = ["xformOp:translate"]',
    '    color3f[] primvars:displayColor = [(0.88, 0.58, 0.16)]',
    '  }',
    '}',
  ])
  return "\n".join(lines) + "\n"
