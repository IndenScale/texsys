"""Typed exchange for balanced, buried, radial LV circuits. No project-specific lookup tables."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re

from texsys.formal import _check_schema, _check_semantics


CIRCUIT_UNITS = {
  "u_ll": "V",
  "u_ln": "V",
  "pf": "1",
  "limit_pct": "%",
  "temp_c": "degC",
  "breaker_a": "A",
  "rcd_a": "A",
  "rcd_ma": "mA",
  "fault_ka": "kA",
  "breaking_ka": "kA",
}
LINE_UNITS = {
  "length_m": "m",
  "cores": "1",
  "mm2": "mm2",
  "xu_mohm_m": "mOhm/m",
  "ampacity_a": "A",
  "factor": "1",
  "tube_mm": "mm",
}
OPTIONAL = {"rcd_a", "rcd_ma", "xu_mohm_m"}
KIND = "ac-power"


def _quantity(value, unit, source):
  if value is None or value == "":
    return {"unit": unit, "state": "unknown", "source": source}
  if type(value) is bool or not math.isfinite(float(value)):
    raise ValueError(f"Non-finite quantity at {source}")
  return {"value": float(value), "unit": unit, "state": "known", "source": source}


def _values(owner, units, key):
  data = owner.get("parameters", {})
  if data.keys() != units.keys():
    raise ValueError(f"{key}: unexpected or missing quantities {sorted(data.keys() ^ units.keys())}")
  values = {}
  for name, unit in units.items():
    binding = data[name]
    if binding["unit"] != unit:
      raise ValueError(f"{key}: {name} requires {unit}")
    if binding["state"] == "unknown" and name in OPTIONAL:
      values[name] = None
      continue
    if binding["state"] != "known":
      raise ValueError(f"{key}: unresolved {name}")
    v = binding["value"]
    if not math.isfinite(v) or (name != "temp_c" and (v < 0 or (v == 0 and name not in {"load_w", "xu_mohm_m"}))):
      raise ValueError(f"{key}: invalid {name}")
    values[name] = v
  return values


def _tag(key, node):
  if node == "CM":
    return key + "_head"
  if not re.fullmatch(r"[A-Za-z0-9.-]+", node):
    raise ValueError(f"{key}: unsupported terminal {node}")
  return key + "_N" + node.replace(".", "_")


def _terminal(key, instance):
  if instance == key + "_head":
    return "CM"
  if not instance.startswith(key + "_N"):
    raise ValueError(f"{key}: foreign endpoint {instance}")
  label = instance[len(key) + 2 :].replace("_", ".")
  if _tag(key, label) != instance:
    raise ValueError(f"{key}: ambiguous label")
  return label


def import_radial(circuits, spans, *, document, behavior):
  """Tables -> SDL. No reported currents, voltage drops, fault results or totals enter the design."""
  port = {"kind": KIND, "direction": "inout", "max_connections": 256}
  load = {
    "reference": behavior,
    "state": "known",
    "source": document,
    "parameters": {"load_w": _quantity(None, "W", document)},
  }
  design = {"instances": {}, "connections": [], "nets": {}}
  parts = {
    "Distribution": design,
    "Board": {"ports": {"bus": port}},
    "LoadTap": {"ports": {"p": port}, "behavior": load},
    "Junction": {"ports": {"p": port}, "behavior": load},
    "CuRVK": {},
    "BuriedTube": {},
  }
  instances = design["instances"]
  links = design["connections"]
  nets = design["nets"]
  instances.update({"WireSpec": {"component": "CuRVK"}, "Installation": {"component": "BuriedTube"}})
  for row in circuits:
    key = row["net"]
    board = row["board"]
    if key in nets or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", key):
      raise ValueError(f"Duplicate or invalid net {key}")
    src = f"{document}#page={row['page']}"
    curve = row["curves"].replace(",", "") or "Unspecified"
    if curve not in {"B", "C", "D", "BC", "BCD", "Unspecified"}:
      raise ValueError(f"{key}: unsupported curve set {curve}")
    breaker = "Breaker" + curve
    parts[breaker] = {"ports": {"line": {"kind": KIND, "direction": "in"}, "out": {"kind": KIND, "direction": "out"}}}
    if board in instances and instances[board]["component"] != "Board":
      raise ValueError(f"Board identity collision {board}")
    instances[board] = {"component": "Board"}
    head = _tag(key, "CM")
    if head in instances:
      raise ValueError(f"Duplicate head {head}")
    instances[head] = {"component": breaker}
    links.append({"id": key + "_supply", "from": board + ".bus", "to": head + ".line"})
    nets[key] = {
      "kind": KIND,
      "connections": [key + "_supply"],
      "parameters": {n: _quantity(row[n], u, src) for n, u in CIRCUIT_UNITS.items()},
    }
  for row in spans:
    key = row["net"]
    if key not in nets or row["metal"] != "Cu" or row["cable"] != "RV-K":
      raise ValueError(f"Unknown circuit or unsupported cable for {key}")
    line = str(row["line"])
    if not re.fullmatch("[1-9][0-9]*", line):
      raise ValueError(f"Invalid span number {line}")
    ident = key + "_L" + line
    start, end = _tag(key, row["start"]), _tag(key, row["end"])
    if end in instances:
      raise ValueError(f"{ident}: duplicate receiving node {end}")
    ref = nets[key]["parameters"]["u_ll"]["source"] + "/" + ident
    watts = _quantity(row["load_w"], "W", ref)
    instances[end] = {"component": "LoadTap" if watts.get("value") else "Junction", "parameters": {"load_w": watts}}
    links.append(
      {
        "id": ident,
        "from": start + (".out" if row["start"] == "CM" else ".p"),
        "to": end + ".p",
        "bindings": {"conductor": "WireSpec", "installation": "Installation"},
        "parameters": {n: _quantity(row[n], u, ref) for n, u in LINE_UNITS.items()},
      }
    )
    nets[key]["connections"].append(ident)
  doc = {"schema_version": 2, "root": "Distribution", "components": parts}
  export_radial(doc)
  return doc


def _ordered(group):
  children = defaultdict(list)
  for item in group:
    children[item["start"]].append(item)
  queue = ["CM"]
  seen = set(queue)
  ordered = []
  for node in queue:
    for row in sorted(children[node], key=lambda s: int(s["line"])):
      if row["end"] in seen:
        raise ValueError(f"Cycle or duplicate parent at {row['end']}")
      seen.add(row["end"])
      queue.append(row["end"])
      ordered.append(row)
  if not ordered or len(ordered) != len(group) or len(children["CM"]) != 1:
    raise ValueError("Expected a connected, single-ended radial circuit")
  return ordered


def export_radial(doc):
  """SDL alone -> terminal and cable schedules. Refuse unknown roles, units and incomplete partitions."""
  errors = _check_schema(doc, "system.sdl.json") or _check_semantics(doc, "system.sdl.json")
  if errors:
    raise ValueError(f"{errors[0].rule} {errors[0].object} {errors[0].message}")
  root = doc["components"][doc["root"]]
  instances = root["instances"]
  if not all("id" in link for link in root.get("connections", [])):
    raise ValueError("Unnamed span")
  links = {c["id"]: c for c in root["connections"]}
  used = set()
  nets, spans = [], []
  if not root.get("nets"):
    raise ValueError("No circuits")
  for key, net in sorted(root["nets"].items()):
    if net["kind"] != KIND or net.get("bindings"):
      raise ValueError(f"{key}: unexpected net kind or bindings")
    params = _values(net, CIRCUIT_UNITS, key)
    if params["pf"] > 1 or params["limit_pct"] >= 100 or params["temp_c"] != 20:
      raise ValueError(f"{key}: outside balanced 20 degC study")
    if (params["rcd_a"] is None) != (params["rcd_ma"] is None):
      raise ValueError(f"{key}: incomplete RCD pair")
    owned = set(net["connections"])
    supply = key + "_supply"
    if supply not in owned:
      raise ValueError(f"{key}: missing supply")
    branch = links[supply]
    board = branch["from"].split(".")[0]
    head = _tag(key, "CM")
    if (
      instances[board]["component"] != "Board"
      or branch["from"] != board + ".bus"
      or branch["to"] != head + ".line"
      or set(branch) != {"id", "from", "to"}
    ):
      raise ValueError(f"{key}: invalid supply endpoints or facts")
    breaker = instances[head]["component"]
    if breaker not in {"Breaker" + s for s in ("B", "C", "D", "BC", "BCD", "Unspecified")}:
      raise ValueError(f"{key}: unsupported protective device")
    curve = breaker.removeprefix("Breaker")
    nets.append({"net": key, "board": board, **params, "curves": "" if curve == "Unspecified" else ",".join(curve)})
    used.update((board, head))
    group = []
    for ident in sorted(owned - {supply}):
      br = links[ident]
      prefix = key + "_L"
      if not ident.startswith(prefix) or not re.fullmatch("[1-9][0-9]*", ident[len(prefix) :]):
        raise ValueError(f"{key}: invalid line id {ident}")
      roles = br.get("bindings", {})
      if {r: instances[v]["component"] for r, v in roles.items()} != {
        "conductor": "CuRVK",
        "installation": "BuriedTube",
      }:
        raise ValueError(f"{ident}: invalid conductor or installation reference")
      used.update(roles.values())
      start, frm = br["from"].split(".")
      end, to = br["to"].split(".")
      if to != "p" or frm != ("out" if start == head else "p"):
        raise ValueError(f"{ident}: invalid terminals")
      watts = _values(instances[end], {"load_w": "W"}, end)["load_w"]
      if instances[end]["component"] != ("LoadTap" if watts else "Junction"):
        raise ValueError(f"{ident}: inconsistent receiving node")
      fields = _values(br, LINE_UNITS, ident)
      if fields["cores"] != 4 or fields["factor"] > 1:
        raise ValueError(f"{ident}: requires four cores and 0 < derating <= 1")
      used.add(end)
      group.append(
        {
          "net": key,
          "line": ident[len(prefix) :],
          "start": _terminal(key, start),
          "end": _terminal(key, end),
          "metal": "Cu",
          "cable": "RV-K",
          **fields,
          "load_w": watts,
        }
      )
    _ordered(group)
    spans.extend(sorted(group, key=lambda row: int(row["line"])))
  if used != instances.keys() or len(links) != len(spans) + len(nets):
    raise ValueError("Unassigned devices, conductors or connections")
  return nets, spans


@dataclass(frozen=True)
class Basis:
  rho: float = 0.018
  source_angle: float = 0.0
  source_factor: float = 1.0
  origin: str = "declared resistivity, nominal source, resistive source angle assumed"

  def __post_init__(self):
    if not (0 < self.rho < 1 and 0 <= self.source_angle <= math.pi / 2 and 0 < self.source_factor <= 2 and self.origin):
      raise ValueError("Invalid study basis")


def project_radial(doc, *, basis=Basis()):
  """Project a single source into schedules, takeoff, unique supply paths and calculation evidence."""
  from texsys.evidence import canonical_digest

  circuits, spans = export_radial(doc)
  results, summaries, violations, missing = [], [], [], []
  takeoff = defaultdict(float)
  for c in circuits:
    key = c["net"]
    lines = _ordered([row for row in spans if row["net"] == key])
    power = defaultdict(float)
    for s in reversed(lines):
      power[s["end"]] += s["load_w"]
      power[s["start"]] += power[s["end"]]
    u = c["u_ll"]
    pf = c["pf"]
    tangent = math.tan(math.acos(pf))
    # Zs at the cabinet is inferred from the declared prospective 3-phase current.
    source_z = basis.source_factor * u / (math.sqrt(3) * c["fault_ka"] * 1000)
    state = {"CM": (0.0, source_z * complex(math.cos(basis.source_angle), math.sin(basis.source_angle)), [])}
    if not c["curves"]:
      missing.append({"net": key, "fact": "breaker curves"})
    if c["rcd_a"] is None:
      missing.append({"net": key, "fact": "RCD rating and sensitivity"})
    if c["rcd_a"] is not None and c["rcd_a"] < c["breaker_a"]:
      violations.append({"net": key, "rule": "rcd_rating"})
    if c["fault_ka"] > c["breaking_ka"]:
      violations.append({"net": key, "rule": "breaking_capacity"})
    for s in lines:
      dest = s["end"]
      drop, upstream, path = state[s["start"]]
      demand = power[dest]
      amps = demand / (math.sqrt(3) * u * pf)
      length = s["length_m"]
      if s["xu_mohm_m"] is None:
        missing.append({"net": key, "line": s["line"], "fact": "reactance"})
      x = length * (s["xu_mohm_m"] or 0) / 1000
      r = basis.rho * length / s["mm2"]
      drop += demand * (r + x * tangent) / u
      z = upstream + complex(1.5 * r, x)
      path = [*path, s["line"]]
      state[dest] = (drop, z, path)
      end_a = 0.8 * c["u_ln"] / (2 * abs(z))
      safe_a = s["ampacity_a"] * s["factor"]
      drop_pct = 100 * drop / u
      for rule, ok in (("voltage_drop", drop_pct <= c["limit_pct"]), ("overload", amps <= c["breaker_a"] <= safe_a)):
        if not ok:
          violations.append({"net": key, "line": s["line"], "rule": rule})
      takeoff[key, s["metal"], s["cable"], s["cores"], s["mm2"]] += length
      results.append(
        {
          "net": key,
          "line": s["line"],
          "end": dest,
          "path": path,
          "downstream_w": demand,
          "amps": amps,
          "volts": u - drop,
          "drop_pct": drop_pct,
          "fault_start_ka": basis.source_factor * u / (math.sqrt(3) * abs(upstream)) / 1000,
          "fault_end_a": end_a,
          "thermal_s": (143 * s["mm2"] / end_a) ** 2,
          "pickup_screen": [curve for curve, n in (("B", 5), ("C", 10), ("D", 20)) if end_a >= n * c["breaker_a"]],
        }
      )
    summaries.append(
      {
        "net": key,
        "board": c["board"],
        "design_w": power["CM"],
        "lamps": sum(s["load_w"] > 0 for s in lines),
        "metres": sum(s["length_m"] for s in lines),
        "max_drop_pct": max(100 * d / u for d, _, _ in state.values()),
      }
    )
  return {
    "schema_version": 1,
    "kind": "radial-schedule",
    "model_digest": canonical_digest(doc),
    "input_digest": canonical_digest({"model": doc, "basis": vars(basis)}),
    "circuits": circuits,
    "spans": spans,
    "results": results,
    "summary": summaries,
    "bom": [
      {"net": k, "metal": m, "cable": c, "cores": n, "mm2": a, "metres": length}
      for (k, m, c, n, a), length in sorted(takeoff.items())
    ],
    "violations": violations,
    "unresolved": missing,
    "assumptions": {
      "balanced": True,
      "rho_ohm_mm2_m": basis.rho,
      "blank_xu_mohm_m": 0,
      "fault_source_angle_deg": math.degrees(basis.source_angle),
      "source_voltage_factor": basis.source_factor,
      "origin": basis.origin,
      "fault_voltage_factor": 0.8,
      "fault_resistance_factor": 1.5,
      "thermal_k": 143,
      "scope": "sensitivity only, no trip or protection signoff",
    },
    "assessment": "fail" if violations else "indeterminate" if missing else "screened",
  }
