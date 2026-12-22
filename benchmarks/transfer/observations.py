"""Compute an expected evidence ledger from the assigned brief and a shape-valid schedule.

This reviewer does not import the verifier. It uses physical allocation tables, signal
signatures and explicit end-to-end mappings. Only completed numeric assessments are eligible.
"""

from collections import Counter, defaultdict
from itertools import chain


def rows(recipe, design):
  f, o = recipe["observed"], recipe["study"]
  family, plan = recipe["family"], design["plan"]
  if family == "fixture":
    by_frame = defaultdict(list)
    for step, terminals in zip(plan, f["sites"], strict=True):
      by_frame[step].append(terminals)
    for frame, group in by_frame.items():
      for label, ids in zip(["row", "column"], zip(*group, strict=True), strict=True):
        for pin, n in Counter(ids).items():
          yield "one_per_" + label, f"{label} {pin}", f"frame {frame}", n, 1, "contact"
    yield "all_contacts", "matrix", "cycle", len(f["sites"]) - sum(map(len, by_frame.values())), 0, "missing"
  elif family == "fabric":
    total = 0
    for i, (copies, nodes, leaves, spines) in enumerate(plan):
      target = f"pod {i}"
      total += nodes * copies
      ports = f["packages_per_node"] * o["links_per_package"]
      # Count a cyclic assignment by position within one period, in O(leaves).
      down = [len(range(a, nodes * ports, leaves)) for a in range(leaves)]
      yield "package_separation", target, "normal", ports, leaves, "ports"
      yield "no_empty_leaf", target, "normal", leaves, sum(down), "links"
      yield "leaf_ports", target, "normal", max(down) + spines, o["ports"], "ports"
      yield "spine_ports", target, "normal", leaves, o["ports"], "ports"
      yield "surviving_cut", target, "spine out", max(down), spines - 1, "links"
    yield "node_balance", "all pods", "normal", abs(f["nodes"] - total), 0, "nodes"
  elif family == "transfer":
    paths = range(f["active"] + 1)
    paired = Counter()
    kw = (r["kw"] for r in f["distribution"] for _ in range(r["count"]))
    for (a, b), load in zip(plan, kw, strict=True):
      paired[a, b] += load
    steady = [sum(paired[i, j] for j in paths) for i in paths]
    for outage in chain([None], paths):
      state = "normal" if outage is None else f"loss {outage}"
      allocation = [0 if i == outage else steady[i] + paired[outage, i] for i in paths]
      yield "power_balance", "plant", state, abs(sum(allocation) - f["it_kw"]), 0, "kW"
      for i, load in enumerate(allocation):
        yield "train_capacity", f"train {i}", state, load, 0 if i == outage else f["ups_kw"], "kW"
  elif family == "thermal":
    for name, qty in zip(["liquid", "air"], plan, strict=True):
      capacities = [v for n, v in zip(qty, o[name + "_kw"], strict=True) for _ in range(n)]
      yield "bay_count", name, "normal", len(capacities), o["max_units_per_bank"], "modules"
      watts = f["it_kw"] * 1000 * f[name + "_pct"] // 100
      for loss in [0, *sorted(set(capacities))]:
        residual = capacities.copy()
        if loss:
          residual.remove(loss)
        yield "heat_duty", name, f"loss {loss} kW" if loss else "normal", watts, sum(residual) * 1000, "W"
  elif family == "diagnose":
    signals = [set() for _ in o["endpoints"]]
    for idx in plan:
      for vertex in o["probes"][idx]:
        signals[vertex].add(idx)
    names = {frozenset(): "healthy"}
    for label, signature in zip(o["endpoints"], signals, strict=True):
      frozen = frozenset(signature)
      yield "detect_loss", label, "against healthy", int(not signature), 0, "missed"
      case = "same as " + names[frozen] if frozen in names else "other endpoint faults"
      yield "isolate_loss", label, case, int(bool(signature) and frozen in names), 0, "ambiguous"
      names.setdefault(frozen, label)
  else:
    raise ValueError("unknown study")


def reconcile(recipe, design, report):
  """Reject omitted checks, aliases, stale margins, duplicate or inconsistent state rows."""
  expected = Counter(rows(recipe, design))
  fields = ("rule", "target", "case", "value", "limit", "unit")
  observed = Counter()
  for row in report["checks"]:
    if set(row) != {*fields, "margin", "status", "op"}:
      raise ValueError("observation fields changed")
    if any(type(row[k]) is not int for k in ("value", "limit", "margin")):
      raise ValueError("noninteger observation")
    if any(not isinstance(row[k], str) for k in ("rule", "target", "case", "unit")):
      raise ValueError("untyped observation key")
    margin = row["limit"] - row["value"]
    if row["op"] != "<=" or row["margin"] != margin or row["status"] != ("pass" if margin >= 0 else "fail"):
      raise ValueError("invalid margin or local verdict")
    observed[tuple(row[k] for k in fields)] += 1
  if expected != observed or not expected:
    raise ValueError(
      f"evidence mismatch missing={next(iter(expected - observed), None)} extra={next(iter(observed - expected), None)}"
    )
  valid = all(v <= limit for _, _, _, v, limit, _ in expected)
  if (
    report["status"] != ("pass" if valid else "fail")
    or type(report["reward"]) is not int
    or report["reward"] != int(valid)
  ):
    raise ValueError("invalid aggregate verdict")
  if report["product_release"] is not False or report["issue"] is not None:
    raise ValueError("scope or completeness changed")
  return len(report["checks"])
