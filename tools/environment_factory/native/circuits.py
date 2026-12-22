"""Bind a declared two-terminal fixture to KiCad and IPC-2581 records. No firmware or physical pin inference."""

from __future__ import annotations

from collections import Counter, defaultdict
import re

from texsys.environments.contracts import require


def pair(footprint, exported):
  ref = footprint["ref"]
  api = {(k, n) for k, n in footprint["pads"] if n}
  require(all(k for k, n in api), "unnumbered_terminal")
  require(len(api) == 2 and len({k for k, n in api}) == len({n for k, n in api}) == 2, "not_two_terminals")
  require(api == set(map(tuple, exported["edges"].get(ref, []))), "ipc_terminal_disagreement")
  return {n for k, n in api}


def observable(doc):
  """Every selected switch must be accounted for, including outliers and assembly alternatives."""
  m = doc["matrix"]
  keys = m["switches"]
  require(len(keys) >= 3, "no_supported_switch_block")
  require(len(set(keys)) == len(keys), "duplicate_switch")
  expected = Counter(part["ref"] for part in doc["placement"] if re.match(r"^(?:K|KEY|KS|S|SW|MX)[0-9]", part["ref"]))
  require(Counter(keys) == expected, "omitted_or_repeated_key")
  require(not m["direct"], "direct_or_common_return")
  require(m["ok"] and not m["invalid"], "unresolved_key_endpoints")
  require(set(keys) == set(m["by_ref"]), "incomplete_device_index")
  require(all(len(m["by_ref"][s]) == 1 for s in keys), "series_device_required")
  diodes = [m["by_ref"][s][0] for s in keys]
  require(all(re.match(r"^D[0-9]", d) for d in diodes), "wrong_series_role")
  require(len(set(diodes)) == len(keys) and not set(keys) & set(diodes), "shared_series_device")
  require(doc["export"]["code"] == 0 and doc.get("ipc", {}).get("revision") == "C", "no_exchange_witness")
  exchange = doc["ipc"]
  seen = Counter(p["ref"] for p in doc["placement"])
  placed = Counter(map(tuple, exchange["components"]))
  exported_refs = Counter(p[0] for p in exchange["components"])
  parts = {p["ref"]: p for p in doc["placement"]}
  for ref in keys + diodes:
    require(
      seen[ref] == 1 and exported_refs[ref] == 1 and placed[(ref, parts[ref]["side"])] == 1, "ambiguous_placement"
    )
  incidence = defaultdict(set)
  for i, part in enumerate(doc["placement"]):
    for pin, net in part["pads"]:
      if net:
        incidence[net].add(i)
  refs = defaultdict(set)
  for net, values in m["lines"].items():
    require(net and values and set(values) <= set(keys) and len(values) == len(set(values)), "unexpected_endpoint")
    for k in values:
      refs[k].add(net)
  a = set()
  b = set()
  contacts = []
  for ref, diode in zip(keys, diodes, strict=True):
    left = pair(parts[ref], exchange)
    right = pair(parts[diode], exchange)
    shared = left & right
    require(len(shared) == 1 and len(incidence[next(iter(shared))]) == 2, "shared_or_missing_junction")
    (x,) = left - right
    (y,) = right - left
    require(len(incidence[x]) > 1 and len(incidence[y]) > 1, "floating_terminal")
    require(refs[ref] == {x, y}, "kbplacer_disagreement")
    a.add(x)
    b.add(y)
    contacts.append(
      dict(
        switch=ref,
        series=diode,
        ends=[x, y],
        junction=next(iter(shared)),
        switch_um=[parts[ref]["x_um"], parts[ref]["y_um"]],
      )
    )
  require(not a & b, "endpoint_banks_overlap")
  require(len(set(tuple(c["ends"]) for c in contacts)) == len(contacts), "alternative_footprint_or_parallel_contact")
  left, right = sorted(a), sorted(b)
  sites = [[left.index(c["ends"][0]), right.index(c["ends"][1])] for c in contacts]
  # Turn coherent terminal names into two logical tester banks, without inferring electrical orientation.
  matrix = dict(
    rows=len(left),
    columns=len(right),
    sites=sites,
    layout="declared-series-contact",
    variant="all-selected",
    scan="pcb-net-pairs",
    scope="Declared two-terminal switch/series-device pairs only. Axes are tester banks, not controller pins.",
  )
  return {"matrix": matrix}, dict(
    contacts=contacts, banks=[left, right], source=doc["source"], interfaces=["KiCad pcbnew", "kbplacer", "IPC-2581 C"]
  )


def drc_gate(d):
  if d.get("check", {}).get("code") != 0 or "drc" not in d:
    return "error"
  v = d["drc"]
  if v["unconnected"] or v["severity"].get("error", 0):
    return "fail"
  if set(v["severity"]) - {"warning", "error"}:
    return "indeterminate"
  return "pass"
