"""Two explicit design interventions. Neither is used in the paper-to-SDL round trip."""

from collections import defaultdict
from copy import deepcopy

from views import is_chamber


def summary(result):
  out = []
  for s in result["summary"]:
    key = s["net"]
    points = [r for r in result["results"] if r["net"] == key]
    out.append(
      {
        **s,
        "spans": len(points),
        "min_end_a": min(r["fault_end_a"] for r in points),
        "source_a": max(r["amps"] for r in points),
        "sections": sorted({b["mm2"] for b in result["bom"] if b["net"] == key}),
      }
    )
  return {s["net"]: s for s in out}


def variants(doc, result, schedules, drawing):
  from texsys_electrical.radial import import_radial, project_radial

  panels = {r["net"]: r for r in schedules}
  baseline = summary(result)
  # Intervene on C11 only. Changing the conductor may change ampacity and reactance.
  # Use the C12 data of the same cabinet. No stated reactance there, so it stays unknown.
  proxy = next(s for s in result["spans"] if s["net"] == "C12" and s["line"] == "1")
  section = panels["C11"]["drawing_mm2"]
  if section != proxy["mm2"] or proxy["xu_mohm_m"] is not None:
    raise ValueError("C12 cable is no longer a valid proxy")
  other = deepcopy(doc)
  root = other["components"][other["root"]]
  for link in root["connections"]:
    if link["id"] not in root["nets"]["C11"]["connections"] or "parameters" not in link:
      continue
    quantities = link["parameters"]
    for key in ("mm2", "ampacity_a", "xu_mohm_m"):
      q = quantities[key]
      q["source"] = "hypothesis:C11/borrow-C12-L1"
      if proxy[key] is None:
        q.pop("value", None)
        q["state"] = "unknown"
      else:
        q["value"] = proxy[key]
  alternative = project_radial(other)
  changed = summary(alternative)
  # Reconstruct each circuit exclusively from the decoded drawing endpoints.
  # The stable line numbers below index results only, they are not source callouts.
  lines = []
  ids = defaultdict(int)
  for s in drawing:
    k = s["net"]
    p = panels[k]
    if p["drawing_mm2"] != proxy["mm2"]:
      raise ValueError("Missing matching conductor data")
    ids[k] += 1
    lines.append(
      {
        **proxy,
        "net": k,
        "line": str(ids[k]),
        "start": s["start"],
        "end": s["end"],
        "length_m": s["length_m"],
        "tube_mm": p["tube_mm"],
        "cores": p["drawing_cores"],
        "load_w": 0 if is_chamber(s["end"]) else p["nominal_w"] * p["multiplier"],
      }
    )
  circuits = []
  for c in result["circuits"]:
    p = panels[c["net"]]
    circuits.append(
      {
        **c,
        "page": next(r["sheet"] for r in drawing if r["net"] == c["net"]),
        "breaking_ka": p["drawing_breaking_ka"],
        "u_ll": p["drawing_u_ll"],
        "u_ln": p["drawing_u_ln"],
        "pf": p["drawing_pf"],
        "curves": p["drawing_curves"],
        "breaker_a": p["drawing_a"],
        "rcd_a": p["rcd_a"],
        "rcd_ma": p["rcd_ma"],
      }
    )
  design = import_radial(
    circuits, lines, document="hypothesis:drawing-with-annex-supply-and-C12-cable", behavior="assets/radial.json"
  )
  hypothetical = project_radial(design)
  drawn = summary(hypothetical)
  for key, s in drawn.items():
    p = panels[key]
    s["panel_delta_w"] = round(s["design_w"] / p["multiplier"] - p["panel_w"], 6)
    s["bill_delta_lamps"] = s["lamps"] - p["bill_units"]
    s["bill_delta_m"] = s["metres"] - p["bill_m"]
  return {
    "cable_substitution": {
      "basis": "C11 topology and tube unchanged. Use the C12/L1 conductor section, ampacity and unknown X.",
      "input_digest": alternative["input_digest"],
      "changed": [k for k in changed if changed[k] != baseline[k]],
      "annex": baseline["C11"],
      "alternative": changed["C11"],
    },
    "drawing": {
      "basis": "Route geometry, legend load, panel RCD and tube. Route voltages, curve sets and power factor. Annex short-circuit level. C12/L1 conductor data with unknown X. No protection approval.",
      "assessment": hypothetical["assessment"],
      "input_digest": hypothetical["input_digest"],
      "by_circuit": drawn,
    },
  }
