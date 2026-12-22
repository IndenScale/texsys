"""Plan clearance and slab regions for structural openings."""

from dataclasses import dataclass
from itertools import pairwise
from math import hypot, isfinite


@dataclass(frozen=True)
class PlanRect:
  left: float
  bottom: float
  right: float
  top: float

  def __post_init__(self):
    if not all(map(isfinite, self.xyxy)) or self.left >= self.right or self.bottom >= self.top:
      raise ValueError("A plan rectangle requires finite positive extents.")

  @property
  def xyxy(self):
    return self.left, self.bottom, self.right, self.top

  def inset(self, amount):
    return PlanRect(self.left + amount, self.bottom + amount, self.right - amount, self.top - amount)

  def contains(self, other, clearance=0.):
    return min(other.left - self.left, other.bottom - self.bottom,
               self.right - other.right, self.top - other.top) >= clearance - 1e-9

  def gap(self, other):
    return hypot(max(0., self.left - other.right, other.left - self.right),
                 max(0., self.bottom - other.top, other.bottom - self.top))

  def overlaps(self, other):
    return max(self.left, other.left) < min(self.right, other.right) and max(self.bottom, other.bottom) < min(self.top, other.top)


@dataclass(frozen=True)
class Sleeve:
  centre_m: tuple[float, float]
  radius_m: float

  def __post_init__(self):
    if (len(self.centre_m) != 2 or not all(map(isfinite, (*self.centre_m, self.radius_m)))
        or self.radius_m <= 0):
      raise ValueError("A sleeve needs a finite plan centre and positive radius.")

  @property
  def bounds(self):
    x, y = self.centre_m
    r = self.radius_m
    return PlanRect(x - r, y - r, x + r, y + r)

  def gap(self, rect):
    x, y = self.centre_m
    return hypot(max(0., rect.left - x, x - rect.right), max(0., rect.bottom - y, y - rect.top)) - self.radius_m


def slab_regions(bounds, holes):
  """Partition a rectangle outside its cutouts into nonoverlapping regions."""
  active = tuple(hole for hole in holes if bounds.overlaps(hole))
  xs = sorted({bounds.left, bounds.right, *(max(bounds.left, hole.left) for hole in active),
               *(min(bounds.right, hole.right) for hole in active)})
  for a, b in pairwise(xs):
    cuts = sorted((max(bounds.bottom, hole.bottom), min(bounds.top, hole.top))
                  for hole in active if hole.left < b and a < hole.right)
    current = bounds.bottom
    for start, end in cuts:
      if current < start:
        yield PlanRect(a, current, b, start)
      current = max(current, end)
    if current < bounds.top:
      yield PlanRect(a, current, b, bounds.top)


@dataclass(frozen=True)
class BeamWebOpeningSpec:
  """Controlled steel/concrete beam web sleeve penetration parameters (AISC Design Guide 2)."""

  beam_id: str
  span_m: float
  beam_depth_m: float
  flange_thickness_m: float
  web_thickness_m: float
  opening_center_along_span_m: float
  opening_diameter_m: float
  opening_eccentricity_m: float = 0.0
  steel_fy_mpa: float = 345.0
  factored_shear_kn: float = 180.0
  factored_moment_knm: float = 260.0
  fire_rating_hr: float = 2.0
  firestop_collar_present: bool = True


@dataclass(frozen=True)
class BeamWebOpeningVerdict:
  status: str
  code: str | None
  beam_id: str
  utilization_ratio: float
  shear_capacity_kn: float
  max_allowable_diameter_m: float
  reason: str

  def as_dict(self) -> dict[str, object]:
    return {
      "status": self.status,
      "code": self.code,
      "beam_id": self.beam_id,
      "utilization_ratio": round(self.utilization_ratio, 4),
      "shear_capacity_kn": round(self.shear_capacity_kn, 2),
      "max_allowable_diameter_m": round(self.max_allowable_diameter_m, 4),
      "reason": self.reason,
    }


def check_beam_web_opening(spec: BeamWebOpeningSpec) -> BeamWebOpeningVerdict:
  """Verify whether a circular web sleeve penetration is structurally permissible (AISC DG-2 / GB 50017)."""
  clear_web_m = spec.beam_depth_m - 2.0 * spec.flange_thickness_m
  if clear_web_m <= 0.05 or spec.span_m <= 0.0 or spec.opening_diameter_m <= 0.0:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=9.99,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=0.0,
      reason="Invalid beam web geometry or opening diameter.",
    )

  rel_pos = spec.opening_center_along_span_m / spec.span_m
  max_diam = 0.50 * clear_web_m

  if rel_pos < 0.15 or rel_pos > 0.85:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=1.85,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=max_diam,
      reason=f"Opening at x/L={rel_pos:.2f} encroaches high-shear support zone (allowed 0.15..0.85).",
    )

  if 0.38 <= rel_pos <= 0.62:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=1.62,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=max_diam,
      reason=f"Opening at x/L={rel_pos:.2f} violates primary beam mid-span bending zone (forbidden 0.38..0.62).",
    )

  if spec.opening_diameter_m > max_diam + 1e-9:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=spec.opening_diameter_m / max_diam,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=max_diam,
      reason=f"Sleeve diameter {spec.opening_diameter_m * 1000:.0f} mm exceeds 0.50*h_web ({max_diam * 1000:.0f} mm).",
    )

  min_tee = 0.5 * (clear_web_m - spec.opening_diameter_m) - abs(spec.opening_eccentricity_m)
  if min_tee < 0.15 * spec.beam_depth_m:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=1.45,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=max_diam,
      reason=f"Remaining web tee depth {min_tee * 1000:.0f} mm is below 0.15*d minimum.",
    )

  if spec.fire_rating_hr > 0.0 and not spec.firestop_collar_present:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FIRESTOP-MISSING",
      beam_id=spec.beam_id,
      utilization_ratio=1.10,
      shear_capacity_kn=0.0,
      max_allowable_diameter_m=max_diam,
      reason="Fire-rated beam sleeve penetration requires certified intumescent firestop collar.",
    )

  net_web_height_m = max(0.0, clear_web_m - spec.opening_diameter_m)
  net_web_area_m2 = net_web_height_m * spec.web_thickness_m
  shear_capacity_kn = 0.90 * 0.60 * spec.steel_fy_mpa * 1000.0 * net_web_area_m2
  moment_factor = 1.0 + 0.18 * (spec.opening_diameter_m / clear_web_m)
  utilization = (spec.factored_shear_kn * moment_factor) / max(1e-6, shear_capacity_kn)

  if utilization > 1.0:
    return BeamWebOpeningVerdict(
      status="fail",
      code="SRC-BEAM-SLEEVE-FORBIDDEN",
      beam_id=spec.beam_id,
      utilization_ratio=utilization,
      shear_capacity_kn=shear_capacity_kn,
      max_allowable_diameter_m=max_diam,
      reason=f"Net-web shear utilization {utilization:.2f} > 1.00.",
    )

  return BeamWebOpeningVerdict(
    status="pass",
    code=None,
    beam_id=spec.beam_id,
    utilization_ratio=utilization,
    shear_capacity_kn=shear_capacity_kn,
    max_allowable_diameter_m=max_diam,
    reason=f"Approved web sleeve at x/L={rel_pos:.2f}: D={spec.opening_diameter_m * 1000:.0f} mm, util={utilization:.2f}.",
  )
