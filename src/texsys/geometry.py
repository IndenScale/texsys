"""Geometry-kernel abstractions, B-rep adapter contracts, and analytic event checks."""

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, Literal, Protocol

Status4 = Literal["pass", "fail", "error", "indeterminate"]
VALID_STATUS4 = frozenset({"pass", "fail", "error", "indeterminate"})

GeometryRepresentation = Literal["engineering_brep", "promo_mesh"]
REPRESENTATION_ENGINEERING_BREP: GeometryRepresentation = "engineering_brep"
REPRESENTATION_PROMO_MESH: GeometryRepresentation = "promo_mesh"

BREP_ERR_BACKEND_UNAVAILABLE = "BREP-BACKEND-UNAVAILABLE"
BREP_ERR_PROVENANCE_MISMATCH = "BREP-PROVENANCE-MISMATCH"
BREP_ERR_TOPOLOGY_INVALID = "BREP-TOPOLOGY-INVALID"
BREP_ERR_INPUT_INVALID = "BREP-INPUT-INVALID"
BREP_ERR_USD_ROUNDTRIP = "BREP-USD-ROUNDTRIP-ERROR"
BREP_ERR_IDENTITY_DRIFT = "BREP-IDENTITY-DRIFT"


@dataclass(frozen=True)
class BrepRuntimeStatus:
  """Truthful runtime probe result for OpenUSD and NVIDIA usd-brep/SMLib."""

  pxr_available: bool
  pxr_version: str | None
  usd_brep_available: bool
  usd_brep_version: str | None
  smlib_available: bool
  brep_schema_registered: bool
  detail: str

  def as_dict(self) -> dict[str, Any]:
    return {
      "pxr_available": self.pxr_available,
      "pxr_version": self.pxr_version,
      "usd_brep_available": self.usd_brep_available,
      "usd_brep_version": self.usd_brep_version,
      "smlib_available": self.smlib_available,
      "brep_schema_registered": self.brep_schema_registered,
      "detail": self.detail,
    }


@dataclass(frozen=True)
class TopologyReport:
  """Independent geometric/topological verification report for a B-rep shell."""

  valid: bool
  watertight: bool
  manifold: bool
  positive_volume: bool
  consistent_normals: bool
  finite_vertices: bool
  vertex_count: int
  edge_count: int
  face_count: int
  signed_volume: float
  euler_characteristic: int
  boundary_edges: int
  non_manifold_edges: int
  issues: tuple[str, ...] = ()

  def as_dict(self) -> dict[str, Any]:
    return {
      "valid": self.valid,
      "watertight": self.watertight,
      "manifold": self.manifold,
      "positive_volume": self.positive_volume,
      "consistent_normals": self.consistent_normals,
      "finite_vertices": self.finite_vertices,
      "vertex_count": self.vertex_count,
      "edge_count": self.edge_count,
      "face_count": self.face_count,
      "signed_volume": self.signed_volume,
      "euler_characteristic": self.euler_characteristic,
      "boundary_edges": self.boundary_edges,
      "non_manifold_edges": self.non_manifold_edges,
      "issues": list(self.issues),
    }


@dataclass(frozen=True)
class BrepOperationResult:
  """Strict 4-state B-rep operation envelope separating API success from topology validity."""

  operation: str
  status: Status4
  api_ok: bool
  topology_valid: bool
  error_code: str | None = None
  value: Any = None
  backend: str = ""
  diagnostics: tuple[str, ...] = ()

  def __post_init__(self) -> None:
    if self.status not in VALID_STATUS4:
      raise ValueError(f"Unsupported 4-state status: {self.status!r}")

  def as_dict(self) -> dict[str, Any]:
    return {
      "operation": self.operation,
      "status": self.status,
      "api_ok": self.api_ok,
      "topology_valid": self.topology_valid,
      "error_code": self.error_code,
      "backend": self.backend,
      "diagnostics": list(self.diagnostics),
    }


@dataclass(frozen=True)
class BrepSolid:
  """Closed polyhedral B-rep solid with explicit engineering vs promo provenance."""

  identity: str
  vertices: tuple[tuple[float, float, float], ...]
  faces: tuple[tuple[int, int, int], ...]
  representation: str = REPRESENTATION_ENGINEERING_BREP
  provenance: str = "reference-polyhedral-brep"
  metadata: tuple[tuple[str, str], ...] = ()

  @property
  def extent(self) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    if not self.vertices:
      return None
    xs = [pt[0] for pt in self.vertices]
    ys = [pt[1] for pt in self.vertices]
    zs = [pt[2] for pt in self.vertices]
    return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def validate_engineering_provenance(
  representation: str | None,
  operation: str,
  backend: str = "",
) -> BrepOperationResult | None:
  """Reject promo_mesh or unknown/missing geometry representation on engineering paths."""
  if representation == REPRESENTATION_ENGINEERING_BREP:
    return None
  if representation == REPRESENTATION_PROMO_MESH:
    return BrepOperationResult(
      operation=operation,
      status="error",
      api_ok=False,
      topology_valid=False,
      error_code=BREP_ERR_PROVENANCE_MISMATCH,
      backend=backend,
      diagnostics=(
        "Promotional discrete mesh (representation='promo_mesh') is forbidden on engineering B-rep evaluation paths.",
      ),
    )
  return BrepOperationResult(
    operation=operation,
    status="indeterminate",
    api_ok=False,
    topology_valid=False,
    error_code=BREP_ERR_PROVENANCE_MISMATCH,
    backend=backend,
    diagnostics=(
      f"Missing or unrecognized geometry representation {representation!r}; expected 'engineering_brep'.",
    ),
  )


def native_geometry_issue(item: dict[str, Any]) -> dict[str, str] | None:
  """Native typed primitives carry dimensions. An explicit asset claim must agree."""
  target = str(item.get("id") or "geometry_3d")
  flags = [item[k] for k in ("engineering_valid", "engineeringValid", "texsys:engineeringValid") if k in item]
  reps = [item[k] for k in ("representation", "texsys:representation") if k in item]
  if REPRESENTATION_PROMO_MESH in reps or any(flag is False for flag in flags):
    return {"status": "fail", "rule": BREP_ERR_PROVENANCE_MISMATCH, "domain": "TRUST", "target": target,
            "reason": "visual-geometry-excluded",
            "message": "promo_mesh or engineeringValid=false cannot supply engineering geometry."}
  if any(rep != REPRESENTATION_ENGINEERING_BREP for rep in reps) or any(flag is not True for flag in flags):
    return {"status": "indeterminate", "rule": BREP_ERR_PROVENANCE_MISMATCH, "domain": "TRUST", "target": target,
            "reason": "missing-geometry-provenance", "message": f"{target}: unknown engineering representation."}
  return None


def native_geometry_issues(design: dict, sections=("placements", "obstacles", "pipe_segments_3d")) -> list[dict]:
  return [issue for section in sections for item in design.get(section) or [] if (issue := native_geometry_issue(item))]


def _sub3(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross3(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  )


def _dot3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def validate_brep_solid_topology(solid: BrepSolid) -> TopologyReport:
  """Independently verify watertightness, 2-manifold edges, winding, and positive volume."""
  issues: list[str] = []
  vertices = solid.vertices
  faces = solid.faces
  finite_vertices = bool(vertices) and all(
    len(pt) == 3 and all(math.isfinite(coord) for coord in pt) for pt in vertices
  )
  if not vertices:
    issues.append("Solid has no vertices.")
  elif not finite_vertices:
    issues.append("Solid contains non-finite vertex coordinates.")
  if not faces:
    issues.append("Solid has no faces.")

  num_verts = len(vertices)
  directed_edges: Counter[tuple[int, int]] = Counter()
  used_vertices: set[int] = set()
  degenerate_faces = 0
  index_error = False

  for face in faces:
    if len(face) != 3:
      issues.append(f"Face does not have 3 vertex indices: {face}")
      index_error = True
      continue
    a, b, c = face
    if min(a, b, c) < 0 or max(a, b, c) >= num_verts:
      issues.append(f"Face index out of range: {face}")
      index_error = True
      continue
    if len({a, b, c}) != 3:
      degenerate_faces += 1
      continue
    used_vertices.update((a, b, c))
    directed_edges[(a, b)] += 1
    directed_edges[(b, c)] += 1
    directed_edges[(c, a)] += 1
    if finite_vertices:
      area2 = _cross3(_sub3(vertices[b], vertices[a]), _sub3(vertices[c], vertices[a]))
      if _dot3(area2, area2) <= 1e-22:
        degenerate_faces += 1

  if degenerate_faces:
    issues.append(f"Solid has {degenerate_faces} degenerate face(s).")

  boundary_edges = 0
  non_manifold_edges = 0
  undirected_edges: set[tuple[int, int]] = set()
  for (u, v), count in directed_edges.items():
    undirected_edges.add((u, v) if u < v else (v, u))
    if count > 1:
      non_manifold_edges += 1
    if directed_edges.get((v, u), 0) == 0:
      boundary_edges += 1

  if boundary_edges:
    issues.append(f"Shell is not watertight: {boundary_edges} boundary half-edge(s) without twin.")
  if non_manifold_edges:
    issues.append(f"Shell is non-manifold: {non_manifold_edges} duplicate directed half-edge(s).")

  signed_volume = 0.0
  if finite_vertices and not index_error and faces:
    total = 0.0
    for a, b, c in faces:
      total += _dot3(vertices[a], _cross3(vertices[b], vertices[c]))
    signed_volume = total / 6.0

  positive_volume = math.isfinite(signed_volume) and signed_volume > 1e-12
  if not positive_volume:
    issues.append(f"Solid signed volume is not strictly positive ({signed_volume:.6g}).")

  watertight = bool(faces) and not index_error and boundary_edges == 0
  manifold = bool(faces) and not index_error and non_manifold_edges == 0 and boundary_edges == 0
  consistent_normals = watertight and manifold and positive_volume
  euler = len(used_vertices) - len(undirected_edges) + len(faces)
  valid = (
    finite_vertices
    and bool(faces)
    and not index_error
    and degenerate_faces == 0
    and watertight
    and manifold
    and positive_volume
    and consistent_normals
  )
  return TopologyReport(
    valid=valid,
    watertight=watertight,
    manifold=manifold,
    positive_volume=positive_volume,
    consistent_normals=consistent_normals,
    finite_vertices=finite_vertices,
    vertex_count=len(used_vertices),
    edge_count=len(undirected_edges),
    face_count=len(faces),
    signed_volume=signed_volume,
    euler_characteristic=euler,
    boundary_edges=boundary_edges,
    non_manifold_edges=non_manifold_edges,
    issues=tuple(issues),
  )


class BrepBackend(Protocol):
  """Thin adapter boundary for exact B-rep kernels and OpenUSD persistence."""

  name: str

  def runtime_status(self) -> BrepRuntimeStatus: ...

  def create_box(
    self,
    identity: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
    *,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult: ...

  def create_cylinder(
    self,
    identity: str,
    base_center: tuple[float, float, float],
    radius: float,
    height: float,
    *,
    axis: str = "Z",
    segments: int = 48,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult: ...

  def create_box_with_hole(
    self,
    identity: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
    hole_center_xy: tuple[float, float],
    hole_radius: float,
    *,
    segments: int = 32,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult: ...

  def boolean_op(
    self,
    op: Literal["union", "difference", "intersection"],
    first: BrepSolid,
    second: BrepSolid,
    *,
    identity: str | None = None,
  ) -> BrepOperationResult: ...

  def measure_volume(self, solid: BrepSolid) -> BrepOperationResult: ...

  def measure_min_distance(self, first: BrepSolid, second: BrepSolid) -> BrepOperationResult: ...

  def validate_topology(self, solid: BrepSolid) -> BrepOperationResult: ...

  def triangulate(self, solid: BrepSolid) -> BrepOperationResult: ...

  def export_usda(
    self,
    solids: tuple[BrepSolid, ...],
    target: Path,
    *,
    identity_map: Any = None,
    candidate_variants: dict[str, tuple[BrepSolid, ...]] | None = None,
    active_candidate: str | None = None,
    override_layer: Path | None = None,
  ) -> BrepOperationResult: ...

  def import_usda(
    self,
    source: Path,
    *,
    variant_selection: str | None = None,
  ) -> BrepOperationResult: ...


@dataclass(frozen=True)
class Box:
  identity: str
  origin: tuple[float, float, float]
  size: tuple[float, float, float]

  def __post_init__(self) -> None:
    if any(value <= 0 for value in self.size):
      raise ValueError(f"Box dimensions must be positive: {self.identity}")

  @property
  def maximum(self) -> tuple[float, float, float]:
    return tuple(self.origin[index] + self.size[index] for index in range(3))

  @property
  def volume(self) -> float:
    return self.size[0] * self.size[1] * self.size[2]


class GeometryKernel(Protocol):
  def create_box(
    self,
    identity: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
  ) -> Box: ...

  def volume(self, solid: Box) -> float: ...

  def intersects(self, first: Box, second: Box, clearance: float = 0.0) -> bool: ...

  def write_usd(self, solids: tuple[Box, ...], target: Path, asset: Path) -> None: ...


class AnalyticBoxKernel:
  """Exact axis-aligned box operations; USD BRep export is a separate adapter."""

  def create_box(
    self,
    identity: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
  ) -> Box:
    return Box(identity, origin, size)

  def volume(self, solid: Box) -> float:
    return solid.volume

  def intersects(self, first: Box, second: Box, clearance: float = 0.0) -> bool:
    for axis in range(3):
      if (
        first.maximum[axis] + clearance <= second.origin[axis]
        or second.maximum[axis] + clearance <= first.origin[axis]
      ):
        return False
    return True

  def write_usd(self, solids: tuple[Box, ...], target: Path, asset: Path) -> None:
    from texsys.usd_brep import write_box_scene

    write_box_scene(solids, target, asset)


@dataclass(frozen=True)
class InstallationEvent:
  action: str
  identity: str


@dataclass(frozen=True)
class GeometryStimulus:
  solids: tuple[Box, ...]
  events: tuple[InstallationEvent, ...]
  clearance: float = 0.0


@dataclass(frozen=True)
class Collision:
  event_index: int
  first: str
  second: str


@dataclass(frozen=True)
class GeometrySolution:
  status: str
  collisions: tuple[Collision, ...]
  visited: tuple[str, ...]
  diagnostics: tuple[str, ...] = ()

  def as_dict(self) -> dict[str, Any]:
    return {
      "status": self.status,
      "collisions": [
        {"event_index": item.event_index, "first": item.first, "second": item.second}
        for item in self.collisions
      ],
      "visited": list(self.visited),
      "diagnostics": list(self.diagnostics),
    }


class GeometryEventSimulator:
  kind = "event"
  version = "analytic-box-events/0.1.0"

  def __init__(self, kernel: GeometryKernel) -> None:
    self.kernel = kernel

  def solve(self, stimulus: GeometryStimulus) -> GeometrySolution:
    solids = {solid.identity: solid for solid in stimulus.solids}
    placed: dict[str, Box] = {}
    collisions: list[Collision] = []
    visited: list[str] = []
    for index, event in enumerate(stimulus.events):
      if event.action != "install" or event.identity not in solids:
        return GeometrySolution(
          "error", (), tuple(visited), (f"Unsupported installation event: {event}",)
        )
      if event.identity in placed:
        return GeometrySolution(
          "error", (), tuple(visited), (f"Duplicate installation: {event.identity}",)
        )
      solid = solids[event.identity]
      for other in placed.values():
        if self.kernel.intersects(solid, other, stimulus.clearance):
          collisions.append(Collision(index, solid.identity, other.identity))
      placed[event.identity] = solid
      visited.append(event.identity)
    status = "solved" if len(visited) == len(solids) else "indeterminate"
    return GeometrySolution(status, tuple(collisions), tuple(visited))
