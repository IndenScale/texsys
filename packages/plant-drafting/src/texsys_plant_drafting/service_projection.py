"""Bind the *same* routed series to an SDL object, a complete drawing run, and its printed numbers.

No fluid mechanics or load-flow solve takes place in the renderer. A stale upstream solution,
an omitted leg or a second copy of a terminal loss is a build error, never a display fallback.
"""

import csv
from io import StringIO
from itertools import pairwise
from math import dist, fsum, isclose, pi

from texsys.evidence import canonical_json_digest
from .catalog import CATALOG
from .graph import Network, finite, require, Invalid


def _check(ok, tag, reason):
  require(ok, "BOOK.SERVICE", tag, reason)


def _same(a, b):
  return finite(a) and finite(b) and isclose(a, b, abs_tol=1e-11, rel_tol=1e-8)


def _route(tag, source, r):
  points = r["points"]
  bends = len(points) - 2
  _check(r["link"] == source and r["bends"] == bends and type(r["bends"]) is int and bends >= 0, tag, "path identity")
  _check(
    all(len(p) == 3 and all(map(finite, p)) for p in points)
    and points[0] == source["start"]["point"]
    and points[-1] == source["end"]["point"],
    tag,
    "port changed",
  )
  axes = []
  for a, b in pairwise(points):
    axis = [i for i in range(3) if a[i] != b[i]]
    _check(len(axis) == 1 and (not axes or axes[-1] != axis[0]), tag, "not a compact orthogonal path")
    axes.extend(axis)
  total = fsum(dist(a, b) for a, b in pairwise(points))
  radius = source["bend_radius_m"]
  _check(
    finite(radius)
    and radius >= 0
    and _same(total, r["polyline_m"])
    and _same(total - bends * (2 - pi / 2) * radius, r["length_m"])
    and r["length_m"] > 0,
    tag,
    "arc length",
  )
  for i, (a, b) in enumerate(pairwise(points)):
    _check(dist(a, b) + 1e-10 >= radius * ((i > 0) + (i < bends)), tag, "overlapping bends")
  return dict(
    leg=source["net"],
    start=source["start"]["unit"],
    end=source["end"]["unit"],
    source_port=source["start"]["name"],
    target_port=source["end"]["name"],
    length_m=r["length_m"],
    bends=bends,
  )


def _assignment(book, branch, series):
  key = branch["id"]
  water = branch["kind"] == "water"
  matches = []
  for s in book["sheets"]:
    if s["profile"] != ("PFD" if water else "SLD"):
      continue
    for run in Network(book, s).runs:
      row = s["streams" if water else "feeders"][run[1]]
      target = row.get("equivalent", {}).get("tag") if water else row["id"]
      if key != target:
        continue
      _check(s.get("trace") and "route_data" not in row, key, "expected a unique source projection")
      physical = [series[0]["start"], *[r["end"] for r in series]]
      if water:
        _check(physical == run, key, "route does not traverse the full process branch in order")
      else:
        trace = [t for t in s["trace"] if key in t["source"] and run[1] in t["path"]]
        _check(len(trace) == 1 and trace[0]["source"] == [key], key, "ambiguous feeder ancestry")
        t = trace[0]
        _check(
          [physical[0], physical[-1]] == t["endpoints"]
          and [d for d in t["path"][1:-1] if d in physical] == physical[1:-1],
          key,
          "feeder equipment order",
        )
      matches.append((s, row))
  _check(len(matches) == 1, key, "missing or ambiguous drawing assignment")
  return matches[0]


def _trace_model(root, key, water, series, net, book, sheet):
  params = (
    root["instances"][key]["parameters"]
    if water
    else next(e for e in root["connections"] if e["id"] == key)["parameters"]
  )
  for k, v in net.items():
    p = params[k]
    unit = {"length_m": "m", "diameter_mm": "mm", "k_minor": "1", "r_ohm": "Ohm", "x_ohm": "Ohm"}[k]
    _check(p["unit"] == unit and p["state"] == "known" and _same(v, p["value"]), key, k + " disagrees with SDL")
  # Connections at collapsed hydraulic junctions are not cables or extra routing segments.
  lookup = {link.get("id", str(i)): link for i, link in enumerate(root["connections"])}
  for i, row in enumerate(series):
    a, b = row["start"] + "." + row["source_port"], row["end"] + "." + row["target_port"]
    if water:
      matches = [t for t in sheet["trace"] if t["path"] == [row["start"], row["end"]]]
      _check(len(matches) == 1, key, "water route not resolved on projected chain")
      chain = [lookup[j] for j in matches[0]["source"]]
      _check(
        chain
        and chain[0]["from"] == a
        and chain[-1]["to"] == b
        and all(x["to"].split(".")[0] == y["from"].split(".")[0] for x, y in pairwise(chain)),
        key,
        "unresolved hydraulic end: " + a + " / " + b,
      )
    else:
      ref = lookup[key]
      _check((i != 0 or a == ref["from"]) and (i != len(series) - 1 or b == ref["to"]), key, "phase end")
      for field, end, direction, skip in [
        ("start", "source_port", "out", i == 0),
        ("end", "target_port", "in", i == len(series) - 1),
      ]:
        if skip:
          continue
        port = CATALOG[book["objects"][row[field]]["kind"]]["ports"][row[end]]
        _check(port["kind"] == "ac" and port["direction"] == direction, key, "intermediate phase port")


def _parameters(row, declared, result, legs):
  key = declared["id"]
  actual = result["extracted"]
  net = result["network"]
  params = declared["parameters"]
  length = fsum(leg["length_m"] for leg in legs)
  bends = sum(leg["bends"] for leg in legs)
  _check(
    _same(actual["length_m"], length) and type(actual["bends"]) is int and actual["bends"] == bends,
    key,
    "series totals",
  )
  if result["kind"] == "water":
    eq = row["equivalent"]
    _check(
      set(net) == {"length_m", "diameter_mm", "k_minor"}
      and _same(eq["length_m"], length)
      and _same(net["length_m"], length)
      and _same(eq["inside_mm"], net["diameter_mm"])
      and _same(net["diameter_mm"], 1000 * actual["inside_m"])
      and _same(params["inside_m"], actual["inside_m"])
      and all(finite(params[k]) and params[k] >= 0 for k in ("k_elbow", "k_equipment"))
      and _same(actual["volume_m3"], pi * actual["inside_m"] ** 2 / 4 * length)
      and _same(actual["k_bends"], bends * params["k_elbow"])
      and _same(actual["k_equipment"], params["k_equipment"])
      and _same(actual["k_bends"] + actual["k_equipment"], net["k_minor"]),
      key,
      "diameter, length or fitting loss",
    )
  else:
    terminal = result.get("terminal", {})
    r = actual["terminal_r_ohm"]
    wire = (
      length
      * params["rho20_ohm_m"]
      * (1 + params["alpha_per_k"] * (params["metal_c"] - 20))
      * params["ac_multiplier"]
      / (1e-6 * params["area_mm2"])
    )
    _check(
      set(net) == {"r_ohm", "x_ohm"}
      and all(finite(v) and v >= 0 for v in (r, wire, net["x_ohm"]))
      and params["area_mm2"] > 0
      and params["rho20_ohm_m"] > 0
      and _same(r, terminal.get("terminal_ohm", params.get("terminal_r_ohm")))
      and _same(wire, actual["wire_r_ohm"])
      and _same(net["r_ohm"], wire + r)
      and _same(net["x_ohm"], actual["wire_x_ohm"])
      and _same(net["x_ohm"], params["x_ohm_m"] * length)
      and all(_same(v, row[k]) for k, v in net.items()),
      key,
      "conductor or terminal counted incorrectly",
    )
    _check(
      ("terminal" in declared.get("operating", {})) == bool(terminal)
      and (not terminal or "terminal_r_ohm" not in params),
      key,
      "missing or duplicate terminal",
    )
    if terminal:
      _check(
        _same(row["current"], terminal["current_a"])
        and _same(terminal["current_a"], declared["operating"]["terminal"]["current_a"]),
        key,
        "terminal solved at another current",
      )
  return {"key": key, "basis": "?", "legs": legs, **actual, **net}


def bind_services(book, model, declared, report):
  """Attach once, after SDL projection and before splitting sheets."""
  try:
    _check(
      type(report["schema_version"]) is type(declared["schema_version"]) is int
      and report["schema_version"] == declared["schema_version"] == 1
      and report["engineering_acceptance"] == "indeterminate"
      and report["input_digest"] == canonical_json_digest(declared),
      "services",
      "report not bound to this input",
    )
    legs = declared["geometry"]["links"]
    routes = report["routes"]
    branches = declared["branches"]
    members = [uid for b in branches for uid in b["legs"]]
    _check(
      len(legs) == len(members) == len(set(members))
      and set(members) == set(routes) == {r["net"] for r in legs}
      and branches
      and len(branches) == len(report["branches"])
      and {b["id"] for b in branches} == set(report["branches"]),
      "services",
      "unused, missing or duplicated service",
    )
    links = {r["net"]: _route(r["net"], r, routes[r["net"]]) for r in legs}
    root = model["components"][model["root"]]
    for b in branches:
      key = b["id"]
      match = report["branches"][key]
      _check(
        b["kind"] == match["kind"] and b["kind"] in {"water", "phase"} and b["legs"] == match["legs"] and b["legs"],
        key,
        "branch kind or leg order",
      )
      seq = [links[n] for n in b["legs"]]
      _check(all(a["end"] == z["start"] for a, z in pairwise(seq)), key, "series discontinuity")
      sheet, row = _assignment(book, b, seq)
      row["route_data"] = _parameters(row, b, match, seq)
      _trace_model(root, key, b["kind"] == "water", seq, match["network"], book, sheet)
    book["service_trace"] = {"input_digest": report["input_digest"], "result_digest": canonical_json_digest(report)}
  except Invalid:
    raise
  except (AttributeError, LookupError, TypeError, ValueError, ZeroDivisionError, StopIteration, OverflowError) as ex:
    raise Invalid("BOOK.SERVICE", "services", f"malformed series: {ex}") from ex


def route_csv(book):
  buffer = StringIO()
  w = csv.writer(buffer, lineterminator="\n")
  w.writerow(["图号", "流股或馈线", "等效对象", "段号", "起端", "终端", "含弧实长 m", "转弯数", "参数依据", "输入摘要"])
  for sheet in book["sheets"]:
    for group in ("streams", "feeders"):
      for _, entry in sorted(sheet.get(group, {}).items()):
        if "route_data" not in entry:
          continue
        row = entry["route_data"]
        for seg in row["legs"]:
          w.writerow(
            [
              sheet["id"],
              entry["id"],
              row["key"],
              seg["leg"],
              seg["start"] + "." + seg["source_port"],
              seg["end"] + "." + seg["target_port"],
              f"{seg['length_m']:.6f}",
              seg["bends"],
              row["basis"],
              book["service_trace"]["input_digest"],
            ]
          )
  return "\ufeff" + buffer.getvalue()
