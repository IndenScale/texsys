"""Constant-power DC distribution under a line opening or complete source-bus isolation."""

from __future__ import annotations

import math
from typing import Any

from .network_solvers import solve_electrical_network


def _positive(value: Any) -> bool:
  return type(value) in (float, int) and 0 < value < math.inf


def _check(net: dict) -> None:
  expected = {"volts", "min_volts", "sources_ohm", "loads_kw", "branches"}
  if not isinstance(net, dict) or set(net) - {"junctions"} != expected:
    raise ValueError(f"DC study requires {sorted(expected)} and accepts optional junctions")
  if not _positive(net["volts"]) or not _positive(net["min_volts"]) or not 1 <= net["min_volts"] <= net["volts"]:
    raise ValueError("Require 1 V <= min_volts <= volts.")
  src, loads = net["sources_ohm"], net["loads_kw"]
  for nodes in (src, loads):
    if (
      not isinstance(nodes, dict)
      or not nodes
      or not all(isinstance(k, str) and k.strip() and _positive(v) for k, v in nodes.items())
    ):
      raise ValueError("Expected named sources and loads with positive finite values.")
  if set(src) & set(loads) or min(src.values()) < 1e-7:
    raise ValueError("Separate source and load IDs, source impedance >= 1e-7 ohm required.")
  passive = net.get("junctions", [])
  if (not isinstance(passive, list) or any(not isinstance(k, str) or not k.strip() for k in passive)
      or len(set(passive)) != len(passive) or set(passive) & (src.keys() | loads.keys())):
    raise ValueError("Junction IDs must be unique and distinct from sources and loads.")
  if not isinstance(net["branches"], list):
    raise ValueError("Expected a list of branches.")
  ids = set()
  for edge in net["branches"]:
    if not isinstance(edge, dict) or set(edge) - {"open"} != {"id", "from_bus", "to_bus", "r_ohm", "ampacity_a"}:
      raise ValueError("Missing or unexpected DC branch fields.")
    if not isinstance(edge.get("open", False), bool):
      raise ValueError("Expected a Boolean open state.")
    key, u, v = edge["id"], edge["from_bus"], edge["to_bus"]
    if not all(isinstance(s, str) and s.strip() for s in (key, u, v)) or key in ids:
      raise ValueError("Expected named endpoints and unique branch IDs.")
    if u == v or not {u, v} <= (src.keys() | loads.keys() | set(passive)):
      raise ValueError("Branch endpoints must be known and distinct.")
    if not _positive(edge["r_ohm"]) or edge["r_ohm"] < 1e-7 or not _positive(edge["ampacity_a"]):
      raise ValueError("Invalid DC branch impedance or ampacity.")
    ids.add(key)


def _case(net: dict, mode: str, removed: str | None) -> dict:
  src = {k: v for k, v in net["sources_ohm"].items() if mode != "source" or k != removed}
  loads = net["loads_kw"]
  edges = [
    e
    for e in net["branches"]
    if not e.get("open", False) and not (mode == "line" and e["id"] == removed)
    and not (mode == "source" and removed in (e["from_bus"], e["to_bus"]))
  ]
  record = {"outage": mode, "removed": removed}
  adj = {node: set() for node in (*src, *loads, *net.get("junctions", []))}
  for e in edges:
    adj[e["from_bus"]].add(e["to_bus"])
    adj[e["to_bus"]].add(e["from_bus"])
  seen, stack = set(src), list(src)
  while stack:
    new = adj[stack.pop()] - seen
    stack.extend(new)
    seen.update(new)
  islands = sorted(loads.keys() - seen)
  if islands:
    return {**record, "status": "fail", "unserved": islands}

  # A disconnected passive stub has no driven potential and cannot
  # contribute to current balance. Keep it visible in the outage record.
  if net.get("junctions"):
    record["deenergized_junctions"] = sorted(set(net["junctions"]) - seen)
    edges = [edge for edge in edges if edge["from_bus"] in seen]
  volts = net["volts"]
  res = solve_electrical_network(
    [{"id": k, "kind": "dc", "base_kv": volts / 1000} for k in adj if k in seen],
    edges,
    [{"bus_id": k, "r_thevenin_ohm": r} for k, r in src.items()],
    [{"bus_id": k, "p_kw": kw} for k, kw in loads.items()],
    include_dc_state=True,
  )
  v = res["dc_bus_volts"]
  if not res["converged"] or min(v.values()) < 1.0:
    return {**record, "status": "indeterminate", "reason": "no positive converged DC operating point"}
  # Recompute current balance, including source resistance and actual P/V at every load.
  residual = {k: (volts - v[k]) / r for k, r in src.items()}
  residual.update({k: -kw * 1000 / v[k] for k, kw in loads.items()})
  residual.update({k: 0.0 for k in net.get("junctions", []) if k in seen})
  currents, loading = {}, {}
  for e in edges:
    u, w, key = e["from_bus"], e["to_bus"], e["id"]
    amps = (v[u] - v[w]) / e["r_ohm"]
    residual[u] -= amps
    residual[w] += amps
    currents[key] = amps
    loading[key] = abs(amps) / e["ampacity_a"]
  kcl = max(map(abs, residual.values()))
  if not math.isfinite(kcl) or kcl > 1e-4:
    return {**record, "status": "indeterminate", "reason": "KCL residual exceeds 0.0001 A"}
  undervoltage = sorted(k for k in loads if v[k] < net["min_volts"] - 1e-7)
  overload = sorted(k for k, q in loading.items() if q > 1.0 + 1e-9)
  return {
    **record,
    "status": "fail" if undervoltage or overload else "pass",
    "voltage_v": v,
    "current_a": currents,
    "loading": loading,
    "loss_kw": res["total_distribution_loss_kw"],
    "overload": overload,
    "undervoltage": undervoltage,
    "max_kcl_residual_a": kcl,
  }


def dc_contingency_study(network: dict) -> dict:
  """Check normal operation and every single line or source bus loss, without redispatch."""
  _check(network)
  cases = [_case(network, "normal", None)]
  cases.extend(_case(network, "source", node) for node in sorted(network["sources_ohm"]))
  cases.extend(_case(network, "line", key) for key in sorted(e["id"] for e in network["branches"] if not e.get("open")))
  pending = [
    {k: item[k] for k in ("outage", "removed", "reason")} for item in cases if item["status"] == "indeterminate"
  ]
  failed = sum(c["status"] == "fail" for c in cases)
  return {
    "kind": "dc-contingencies",
    "status": "fail" if failed else ("indeterminate" if pending else "pass"),
    "unresolved": pending,
    "failed_cases": failed,
    "cases": cases,
  }
