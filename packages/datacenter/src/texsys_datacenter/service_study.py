"""Locked, headless service routing, parameter extraction and local field replay.

One ordered series per branch. Each branch is either single-phase-equivalent cable or
water. The caller supplies the operating point and reruns its network after extraction.
"""

from dataclasses import asdict
from itertools import combinations
from pathlib import Path, PurePosixPath
import re

from texsys.evidence import canonical_json_digest, write_json
from texsys.formal import _load_json
from texsys.project import inspect_project
from texsys.targets import Artifact, TargetResult

from .field_exchange import serial_fields
from .series_branch import phase_series, thermal_pulse, water_series
from .service_routes import Box, Link, Port, route_bundle


def inputs(context):
  if set(context.scope) != {"source"} or not isinstance(context.scope["source"], str):
    raise ValueError("service study requires one source")
  source = PurePosixPath(context.scope["source"])
  info = inspect_project(context.root)
  if (
    not source.parts
    or source.is_absolute()
    or ".." in source.parts
    or source.parts[0] not in (info.source, info.assets)
    or source.suffix != ".json"
  ):
    raise ValueError("invalid service study path")
  path = context.root / source
  if path.resolve() != path or not path.is_file():
    raise ValueError(f"missing or linked service study input: {path}")
  return (source.as_posix(),)


def _require(row, keys, optional=()):
  if not isinstance(row, dict) or set(row) - set(keys) - set(optional) or not set(keys) <= set(row):
    raise ValueError(f"expected fields {keys}, optional {optional}")


def _inside(world, box):
  if any(a < b - 1e-8 or c > d + 1e-8 for a, b, c, d in zip(box.lo, world.lo, box.hi, world.hi, strict=True)):
    raise ValueError(f"{box.name}: outside routing domain")


def _geometry(geometry):
  _require(geometry, ("world", "units", "obstacles", "x", "y", "clearance_m", "links"))
  world = Box(**geometry["world"])
  units = [Box(**v) for v in geometry["units"]]
  obstacles = [Box(**v) for v in geometry["obstacles"]]
  for unit in units:
    _inside(world, unit)
    for obstacle in obstacles:
      if obstacle.violates(unit.lo, unit.hi, 0):
        raise ValueError("equipment interference: " + unit.name + " / " + obstacle.name)
  for a, b in combinations(units, 2):
    if a.violates(b.lo, b.hi, 0):
      raise ValueError("equipment interference: " + a.name + " / " + b.name)
  links = []
  for entry in geometry["links"]:
    _require(entry, ("net", "start", "end", "levels", "radius", "turn_cost"), ("bend_radius_m",))
    link = Link(**(entry | {"start": Port(**entry["start"]), "end": Port(**entry["end"])}))
    if not {link.start.unit, link.end.unit} <= {b.name for b in units}:
      raise ValueError(f"{link.net}: unknown equipment")
    links.append(link)
  paths = route_bundle(links, [*units, *obstacles], geometry["x"], geometry["y"], geometry["clearance_m"])
  for link in links:
    for segment in paths[link.net].occupied(link.planning_radius):
      _inside(world, segment)
  return {link.net: link for link in links}, paths


def _branch(row, legs, export):
  parameters = row["parameters"]
  case = row.get("operating", {})
  result = {}
  if row["kind"] == "water":
    _require(case, (), ("tube", "pulse"))
    _require(parameters, ("inside_m", "k_equipment", "k_elbow"), ("closed",))
    branch = water_series(legs, **parameters)
    if any(branch.inside_m / 2 >= radius for radius in row["envelopes"]):
      raise ValueError("bore exceeds envelope")
    if "tube" in case:
      from texsys_hvac.pipe_wall_fem import Tube, solve_tube

      wall = case["tube"]
      _require(wall, ("tube", "pressure_pa", "mesh_m"))
      spec = Tube(inside_m=branch.inside_m, **wall["tube"])
      if any(spec.outer_m / 2 > link_radius for link_radius in row["envelopes"]):
        raise ValueError("pipe outside routing envelope")
      with serial_fields():
        result["tube"] = solve_tube(spec, wall["pressure_pa"], wall["mesh_m"], field_sink=export)
    if "pulse" in case:
      spec = case["pulse"].copy()
      net = spec.pop("net")
      if net not in row["legs"]:
        raise ValueError("unbound thermal pulse")
      length = next(leg.length for leg in legs if leg.net == net)
      result["pulse"] = thermal_pulse(length_m=length, inside_m=branch.inside_m, **spec)
  elif row["kind"] == "phase":
    _require(case, (), ("terminal",))
    params = parameters.copy()
    if "terminal" in case:
      from texsys_electrical.terminal_fem import Terminal, solve_terminal

      lug = case["terminal"]
      _require(lug, ("terminal", "current_a", "mesh_m"))
      if "terminal_r_ohm" in parameters:
        raise ValueError("provide one terminal model or one resistance, never both")
      spec = Terminal(**lug["terminal"])
      with serial_fields():
        result["terminal"] = solve_terminal(spec, lug["current_a"], lug["mesh_m"], field_sink=export)
      params["terminal_r_ohm"] = result["terminal"]["terminal_ohm"]
    branch = phase_series(legs, **params)
  else:
    raise ValueError("unsupported branch medium")
  return {
    "kind": row["kind"],
    "legs": row["legs"],
    "extracted": asdict(branch),
    "network": branch.parameters(),
    **result,
  }


def evaluate_services(data, field_sink=None):
  _require(data, ("schema_version", "geometry", "branches"))
  if type(data["schema_version"]) is not int or data["schema_version"] != 1:
    raise ValueError("unsupported study schema")
  links, paths = _geometry(data["geometry"])
  result = {}
  used = []
  for row in data["branches"]:
    _require(row, ("id", "kind", "legs", "parameters"), ("operating",))
    name = row["id"]
    if (
      not isinstance(name, str)
      or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_.-]*", name)
      or name.lower() in {s.lower() for s in result}
    ):
      raise ValueError("invalid or duplicate series id")
    order = row["legs"]
    if not isinstance(order, list) or not order or any(k not in paths for k in order):
      raise ValueError(f"{name}: incomplete series")
    if any(links[a].end.unit != links[b].start.unit for a, b in zip(order, order[1:])):
      raise ValueError(f"{name}: series route order or junction mismatch")
    for key in order:
      if key in used:
        raise ValueError(f"{key}: reused series leg")
      used.append(key)
    sink = field_sink(name) if field_sink else None
    result[name] = _branch(row | {"envelopes": [links[k].radius for k in order]}, tuple(paths[n] for n in order), sink)
  if set(used) != set(paths):
    raise ValueError("unassigned service legs")
  return {
    "schema_version": 1,
    "engineering_acceptance": "indeterminate",
    "input_digest": canonical_json_digest(data),
    "routes": {
      k: {
        "points": p.points,
        "polyline_m": p.polyline_length,
        "length_m": p.length,
        "bends": p.bends,
        "link": asdict(links[k]),
      }
      for k, p in paths.items()
    },
    "branches": result,
  }


def build_service_study(context):
  from .field_exchange import vtu

  source = context.root / inputs(context)[0]
  output = Path(context.output or "datacenter/services.json")
  if output.name != "services.json":
    raise ValueError("expected services.json output")
  folder = context.build_path / output.parent
  fields = {}

  def save(name):
    def store(mesh, values):
      fields[name] = vtu(mesh, values)

    return store

  try:
    result = evaluate_services(_load_json(source.read_text(encoding="utf-8")), save)
  except (KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
    raise ValueError(f"{source}:1 service study: {exc}") from exc
  report = folder / output.name
  folder.mkdir(parents=True, exist_ok=True)
  write_json(report, result)
  artifacts = [Artifact("service-study", report.relative_to(context.root).as_posix())]
  for name, blob in fields.items():
    path = folder / (name + ".vtu")
    path.write_bytes(blob)
    artifacts.append(Artifact("field-" + name, path.relative_to(context.root).as_posix(), kind="diagnostic"))
  return TargetResult(
    artifacts=tuple(artifacts),
    details={
      "engineering_acceptance": "indeterminate",
      "routes": len(result["routes"]),
      "branches": len(result["branches"]),
    },
  )
