"""Steady mixing on a closed water network with externally solved, signed flows.

Only hydraulic power dissipates over passive legs. The non-hydraulic fraction
of pump input is split explicitly between water and the environment. Junctions
mix incoming mass streams, not volumes at a fixed nominal operating point.
"""

from pathlib import Path

import numpy as np

from texsys.evidence import canonical_json_digest, finite_scalar, write_json
from texsys.formal import _load_json
from texsys.targets import Artifact, TargetResult

from .service_study import inputs


def _require(value, message):
  if not value:
    raise ValueError(message)


def _fields(row, required, optional=()):
  _require(
    isinstance(row, dict) and set(required) <= row.keys() <= set(required) | set(optional),
    f"expected {required} and optional {optional}",
  )


def _number(row, name):
  value = row[name]
  _require(finite_scalar(value), f"invalid {name}")
  return value


def _read(data):
  _fields(data, ("schema_version", "density_kg_m3", "cp_kj_kg_k", "nodes", "legs"))
  _require(type(data["schema_version"]) is int and data["schema_version"] == 1, "schema_version")
  rho, cp = _number(data, "density_kg_m3"), _number(data, "cp_kj_kg_k")
  _require(rho > 0 and cp > 0, "fluid properties")
  _require(all(isinstance(data[k], dict) and data[k] for k in ["nodes", "legs"]), "nodes and legs")
  nodes, names = sorted(data["nodes"]), sorted(data["legs"])
  _require(all(isinstance(n, str) and n for n in nodes + names) and not set(nodes) & set(names), "object identifiers")
  _require(len(nodes) <= 2048 and len(names) <= 8192, "network outside dense solver limits")
  potential = {}
  for key in nodes:
    v = data["nodes"][key]
    _fields(v, ("pressure_kpa_g", "elevation_m"))
    potential[key] = _number(v, "pressure_kpa_g") + rho * 9.80665 * _number(v, "elevation_m") / 1000
  edges = []
  for key in names:
    v = data["legs"][key]
    fields = {"from", "to", "flow_lpm", "dp_kpa", "kind"}
    if v.get("kind") == "pump":
      _fields(v, fields | {"input_kw", "loss_fraction_to_water"})
      _require(
        _number(v, "input_kw") > 0 and 0 <= _number(v, "loss_fraction_to_water") <= 1,
        f"{key}: pump input or loss split",
      )
    else:
      _require(v.get("kind") == "pipe", f"{key}: kind")
      _fields(v, fields, {"heat_kw", "cooler_out_c", "capacity_kw"})
      if "cooler_out_c" in v:
        _require("heat_kw" not in v and _number(v, "cooler_out_c") > -273.15, f"{key}: conflicting thermal boundary")
        if "capacity_kw" in v:
          _require(_number(v, "capacity_kw") > 0, f"{key}: capacity")
      else:
        _require("capacity_kw" not in v and ("heat_kw" not in v or _number(v, "heat_kw") >= 0), f"{key}: heat load")
    a, b = v["from"], v["to"]
    _require(a in potential and b in potential and a != b, f"{key}: endpoints")
    q = _number(v, "flow_lpm") * rho / 60000
    if q < 0:
      a, b = b, a
    dp = (potential[b] - potential[a]) * (1 if v["kind"] == "pump" else -1)
    # The hydraulic export rounds each nodal pressure to 0.001 kPa.
    _require(_number(v, "dp_kpa") >= 0 and abs(dp - v["dp_kpa"]) <= 0.0016, f"{key}: pressure drop or direction")
    _require(v["kind"] != "pump" or q > 0, f"{key}: reversed or inactive pump")
    if q == 0:
      _require(not v.get("heat_kw", 0) and "cooler_out_c" not in v, f"{key}: heat on stagnant branch")
    edges.append((key, a, b, abs(q)))
  return nodes, edges, rho, cp


def _conserve(nodes, edges):
  # Published pump rates have 4 decimal places in L/min. Only reconcile
  # roundoff after checking the raw imbalance. A stagnant leg must stay dry.
  active = [e for e in edges if e[3]]
  index = {tag: i for i, tag in enumerate(nodes)}
  matrix = np.zeros((len(nodes), len(active)))
  for j, (_, a, b, _) in enumerate(active):
    matrix[index[b], j] = 1
    matrix[index[a], j] = -1
  initial = np.asarray([v[3] for v in active])
  residual = matrix @ initial
  peak = float(np.max(np.abs(residual)))
  _require(peak <= 5e-6, "nonconservative mass flows")
  delta = np.linalg.lstsq(matrix, residual, rcond=None)[0]
  rates = initial - delta
  _require(
    len(active) > 0 and np.all(rates > 0) and np.max(np.abs(delta)) <= 5e-6 and np.max(np.abs(matrix @ rates)) <= 1e-9,
    "mass reconciliation",
  )
  return {e[0]: float(q) for e, q in zip(active, rates, strict=True)}, peak


def evaluate_balance(data):
  nodes, edges, rho, cp = _read(data)
  rates, peak = _conserve(nodes, edges)
  index = {tag: i for i, tag in enumerate(nodes)}
  lhs = np.zeros((len(nodes), len(nodes)))
  rhs = np.zeros(len(nodes))
  result = {}
  work = lost = 0.0
  for key, a, b, initial in edges:
    leg = data["legs"][key]
    if not initial:
      result[key] = dict(status="stagnant", mass_kg_s=0.0, inlet_c=None, outlet_c=None)
      continue
    mass = rates[key]
    capacity = mass * cp
    # Use the reported loss on this leg, not a rounded pressure difference.
    # The independent mechanical balance below detects accumulated error.
    hydraulic = leg["dp_kpa"] * mass / rho
    fixed = leg.get("cooler_out_c")
    if leg["kind"] == "pump":
      waste = leg["input_kw"] - hydraulic
      _require(waste >= -1e-6, f"{key}: pump below hydraulic power")
      to_water = max(0, waste) * leg["loss_fraction_to_water"]
      work += hydraulic
    else:
      lost += hydraulic
      to_water = hydraulic
    load = leg.get("heat_kw", 0.0)
    result[key] = {
      "status": "active",
      "inlet": a,
      "outlet": b,
      "mass_kg_s": mass,
      "mass_correction_kg_s": mass - initial,
      "mechanical_kw": hydraulic if leg["kind"] == "pump" else -hydraulic,
      "dissipation_to_water_kw": to_water,
      "external_kw": load,
      "to_ambient_kw": max(0, waste) - to_water if leg["kind"] == "pump" else 0.0,
    }
    i = index[b]
    lhs[i, i] += capacity
    if fixed is None:
      lhs[i, index[a]] -= capacity
      rhs[i] += to_water + load
    else:
      rhs[i] += capacity * fixed
  _require(abs(work - lost) <= max(1e-6, 0.00165 * sum(rates.values()) / rho), "mechanical energy mismatch")
  _require(
    np.isfinite(lhs).all() and np.isfinite(rhs).all() and np.linalg.cond(lhs) < 1e10,
    "unanchored or ill-conditioned mixing circuit",
  )
  values = np.linalg.solve(lhs, rhs)
  _require(np.isfinite(values).all() and np.all(values > -273.15), "invalid mixed temperatures")
  temps = {k: float(values[i]) for k, i in index.items()}
  heat_load = dissipated = removed = 0.0
  exceeded = []
  for key, row in result.items():
    if key not in rates:
      continue
    v = data["legs"][key]
    incoming = temps[row["inlet"]]
    power = rates[key] * cp
    diss = row["dissipation_to_water_kw"]
    dissipated += diss
    if "cooler_out_c" in v:
      leaving = v["cooler_out_c"]
      duty = power * (incoming - leaving) + diss
      _require(duty >= -1e-8, f"{key}: cooler needs heating")
      row["external_kw"] = -duty
      removed += duty
      row["capacity_margin_kw"] = None
      if "capacity_kw" in v:
        row["capacity_margin_kw"] = v["capacity_kw"] - duty
        if row["capacity_margin_kw"] < -1e-8:
          exceeded.append(key)
    else:
      heat_load += row["external_kw"]
      leaving = incoming + (row["external_kw"] + diss) / power
    row.update(inlet_c=incoming, outlet_c=leaving)
  error = heat_load + dissipated - removed
  _require(abs(error) < 1e-8 * max(1.0, removed), "thermal energy mismatch")
  return dict(
    schema_version=1,
    kind="closed-water-balance",
    input_digest=canonical_json_digest(data),
    engineering_acceptance="indeterminate",
    capacity_exceeded=exceeded,
    node_c=temps,
    legs=result,
    load_kw=heat_load,
    removed_kw=removed,
    water_losses_kw=dissipated,
    pump_hydraulic_kw=work,
    friction_kw=lost,
    mechanical_residual_kw=work - lost,
    thermal_residual_kw=error,
    peak_raw_mass_residual_kg_s=peak,
  )


def build_balance(context):
  source = context.root / inputs(context)[0]
  output = Path(context.output or "datacenter/water-balance.json")
  if output.name != "water-balance.json":
    raise ValueError("expected water-balance.json output")
  try:
    result = evaluate_balance(_load_json(source.read_text(encoding="utf-8")))
    if result["capacity_exceeded"]:
      raise ValueError(f"cooler capacity exceeded: {result['capacity_exceeded']}")
  except (TypeError, KeyError, ValueError, AttributeError, IndexError, np.linalg.LinAlgError) as e:
    raise ValueError(f"{source}:1 closed-water: {e}") from e
  path = context.build_path / output
  path.parent.mkdir(exist_ok=True, parents=True)
  write_json(path, result)
  return TargetResult(
    artifacts=(Artifact("water-balance", path.relative_to(context.root).as_posix()),),
    details={"engineering_acceptance": "indeterminate", "legs": len(result["legs"])},
  )
