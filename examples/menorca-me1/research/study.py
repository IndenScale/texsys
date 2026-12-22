"""Run at the repository root. The exporter and calculator have no access to the reference tables."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
import statistics
import math

from texsys.evidence import canonical_digest
from texsys.formal import _load_json
from texsys.packages import project_packages
from texsys.sdl_text import json_to_sdl_text, parse_sdl_text

from extract import SOURCES
from variants import variants
from views import drawing_rows, round_trip
from probe import HERE, probe, rows

PROJECT = HERE.parent
SYSTEM = PROJECT / "src/system.sdl.json"
OUT = PROJECT / "build"
SOURCE = "https://www.cime.es/documents/documents/860docpub.pdf"


def design_tables():
  # Exclude even the cabinet load total from design inputs.
  circuits = [{k: v for k, v in c.items() if k != "source_w"} | {"board": "CM" + c["net"][1]} for c in rows("circuits")]
  return circuits, rows("spans")


def import_design():
  from texsys_electrical.radial import import_radial

  return import_radial(*design_tables(), document=SOURCE, behavior="assets/radial.json")


def compare(expected, actual, keys):
  def index(records):
    d = {tuple(row[k] for k in keys): row for row in records}
    if len(d) != len(records):
      raise ValueError(f"Repeated identity for {keys}")
    return d

  a, b = index(expected), index(actual)
  loss = []
  for k in sorted(set(a) | set(b)):
    if k not in a or k not in b:
      loss.append([k, "row", a.get(k), b.get(k)])
      continue
    for f in sorted((a[k].keys() | b[k].keys()) - {"page"}):
      x, y = a[k].get(f), b[k].get(f)
      if x == "" and y is None and f in b[k]:
        continue
      if isinstance(y, (float, int)) and x not in ("", None):
        x = float(x)
      if x != y or f not in a[k] or f not in b[k]:
        loss.append([k, f, x, y])
  return {
    "rows": len(a),
    "fields": sum(len(r.keys() - {"page"}) for r in expected),
    "blanks": sum(v == "" for r in expected for v in r.values()),
    "differences": loss,
  }


def confront(result, schedule_rows, drawn):
  schedule = {s["net"]: s for s in schedule_rows}
  panels = {c["net"]: c for c in result["circuits"]}
  if panels.keys() != schedule.keys() or panels.keys() != drawn.keys():
    raise ValueError("Unmatched circuit identities")
  checks = []
  for total in result["summary"]:
    k = total["net"]
    s = schedule[k]
    group = [b for b in result["spans"] if b["net"] == k]
    actual = Counter((b["start"], b["end"], b["length_m"]) for b in group)
    other = Counter(x[:3] for x in drawn[k])
    duplicates = [n for n, v in Counter(x[3] for x in drawn[k]).items() if v > 1]
    c = panels[k]
    comparisons = {
      "panel_w": [round(total["design_w"] / float(s["multiplier"]), 4), int(s["panel_w"])],
      "breaker_a": [c["breaker_a"], int(s["breaker_a"])],
      "drawing_breaking_ka": [c["breaking_ka"], int(s["drawing_breaking_ka"])],
      "drawing_mm2": [sorted({b["mm2"] for b in group}), [int(s["drawing_mm2"])]],
      "breaking_ka": [c["breaking_ka"], int(s["breaking_ka"])],
      "rcd_a": [c["rcd_a"], int(s["rcd_a"])],
      "rcd_ma": [c["rcd_ma"], int(s["rcd_ma"])],
      "section_mm2": [sorted({b["mm2"] for b in group}), [int(s["panel_mm2"])]],
      "tube_mm": [sorted({b["tube_mm"] for b in group}), [int(s["tube_mm"])]],
      "bill_lamps": [total["lamps"], int(s["bill_units"])],
      "bill_m": [total["metres"], int(s["bill_m"])],
      "cable_type": [sorted({b["cable"] for b in group}), [s["bill_cable"]]],
      "bill_section": [sorted({b["mm2"] for b in group}), [s["bill_mm2"]]],
      "bill_cores": [sorted({b["cores"] for b in group}), [s["bill_cores"]]],
      "bill_rating": [s["nominal_w"], s["bill_w"]],
      "drawing_last_line": [max(int(x[3]) for x in drawn[k]), s["drawing_limit"]],
      "drawing_cores": [sorted({b["cores"] for b in group}), [s["drawing_cores"]]],
      "drawing_curves": [c["curves"] or None, s["drawing_curves"] or None],
      "panel_curves": [c["curves"] or None, s["panel_curves"]],
      "drawing_a": [c["breaker_a"], s["drawing_a"]],
      **{"drawing_" + attr: [c[attr], s["drawing_" + attr]] for attr in ("u_ll", "u_ln", "pf")},
      "unit_load_w": [
        sorted({b["load_w"] for b in group if b["load_w"]}),
        [round(float(s["nominal_w"]) * float(s["multiplier"]), 4)],
      ],
    }
    checks.append(
      {
        **total,
        "drawn": len(drawn[k]),
        "matched": (actual & other).total(),
        "only_drawing": list((other - actual).elements()),
        "only_annex": list((actual - other).elements()),
        "duplicate_drawing_lines": duplicates,
        "pairs": comparisons,
        "mismatch": [f for f, (x, y) in comparisons.items() if x is not None and y is not None and x != y],
        "missing": [f for f, (x, y) in comparisons.items() if x is None or y is None],
      }
    )
  return checks


def calibration():
  """Estimate the slope and intercept of (|Z|^2-|Z0|^2)/length using only CM2 first spans."""
  from texsys_electrical.radial import Basis

  cabinets, spans = design_tables()
  currents = {
    r["net"]: float(r["fault_end_a"]) for r in rows("observed") if r["net"] in {"C21", "C22"} and r["line"] == "1"
  }
  points = []
  for c in cabinets:
    if c["net"] not in currents:
      continue
    s = next(s for s in spans if s["net"] == c["net"] and s["line"] == "1")
    length = float(s["length_m"])
    z0 = 0.8 * float(c["u_ll"]) / (math.sqrt(3) * 1000 * float(c["fault_ka"]))
    z = 0.8 * float(c["u_ln"]) / (2 * currents[c["net"]])
    points.append((length, (z * z - z0 * z0) / length, z0, float(s["mm2"])))
  (a, ya, z0, section), (b, yb, z1, other) = points
  if z0 != z1 or section != other or b == a:
    raise ValueError("Need two reference lengths with common source and cable section")
  slope = math.sqrt((yb - ya) / (b - a))
  real = (ya - slope * slope * a) / (2 * slope)
  return Basis(slope * section / 1.5, math.acos(real / z0), 0.8, "inferred using annex 13 CM2 C21/L1 and C22/L1 only")


def errors(result, exclude_board=None):
  observed = {(r["net"], r["line"]): r for r in rows("observed")}
  if set(observed) != {(r["net"], r["line"]) for r in result["results"]} or len(observed) != len(result["results"]):
    raise ValueError("Observation identities changed")
  stats = {}
  for field in ("amps", "volts", "drop_pct", "fault_start_ka", "fault_end_a", "thermal_s"):
    values = []
    for r in result["results"]:
      if exclude_board and r["net"] in {c["net"] for c in result["circuits"] if c["board"] == exclude_board}:
        continue
      key = r["net"], r["line"]
      ref = observed[key][field]
      if ref != "":
        values.append((abs(r[field] - float(ref)), key, float(ref)))
    mx, key, orig = max(values)
    stats[field] = {
      "n": len(values),
      "mae": statistics.mean(v[0] for v in values),
      "max_abs": mx,
      "worst": key,
      "worst_reference": orig,
      "max_relative_pct": max(100 * v / ref for v, _, ref in values if ref != 0),
    }
  return stats


def study(doc):
  from texsys_electrical.radial import project_radial

  restored = parse_sdl_text(json_to_sdl_text(doc))
  if restored != doc:
    raise ValueError("SDL text round trip changed facts")
  result = project_radial(restored)
  circuits, spans = design_tables()
  comparisons = {
    "nets": compare(circuits, result["circuits"], ["net"]),
    "spans": compare(spans, result["spans"], ["net", "line"]),
  }
  pages = {r["net"]: r["page"] for r in circuits}
  provenance = []
  grid = doc["components"][doc["root"]]
  for key, net in grid["nets"].items():
    ref = f"{SOURCE}#page={pages[key]}"
    if any(v["source"] != ref for v in net["parameters"].values()):
      provenance.append(key)
    for br in grid["connections"]:
      if br["id"] in net["connections"] and "parameters" in br:
        tap = grid["instances"][br["to"].split(".")[0]]
        if any(v["source"] != ref + "/" + br["id"] for v in [*br["parameters"].values(), *tap["parameters"].values()]):
          provenance.append(br["id"])
  totals = {c["net"]: float(c["source_w"]) for c in rows("circuits")}
  residual = max(abs(r["design_w"] - totals[r["net"]]) for r in result["summary"])
  calibrated = project_radial(restored, basis=calibration())
  record, (panels, drawing, drawn) = round_trip()
  comparisons["drawing"] = compare(drawing_rows(), drawing, ["net", "start", "end"])
  comparisons["schedules"] = compare(rows("schedules"), panels, ["net"])
  checks = confront(result, panels, drawn)
  issues = Counter(k for c in checks for k in c["mismatch"])
  unresolved = Counter(k for c in checks for k in c["missing"])
  receipt = {
    "schema_version": 1,
    "model_digest": canonical_digest(doc),
    "input_digest": result["input_digest"],
    "tool_sha256": {
      p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in [*sorted(HERE.glob("*.py")), PROJECT / "texsys.lock"]
    },
    "variants": variants(restored, result, panels, drawing),
    "record_digest": canonical_digest(record),
    "sources": {
      name: {"url": f"https://www.cime.es/documents/documents/{num}docpub.pdf", "sha256": digest}
      for name, (num, digest) in SOURCES.items()
    },
    "evidence_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(HERE.glob("*.csv"))},
    "calibration": {
      "excluded_board": "CM2",
      "assumptions": calibrated["assumptions"],
      "residuals": errors(calibrated, "CM2"),
      "input_digest": calibrated["input_digest"],
    },
    "baseline": json.loads((HERE / "baseline.json").read_text()),
    "probe": probe(),
    "transport": comparisons,
    "changed_provenance": provenance,
    "max_imbalance_w": residual,
    "residuals": errors(result),
    "assumptions": result["assumptions"],
    "assessment": result["assessment"],
    "unknown": dict(unresolved),
    "different": dict(issues),
    "by_circuit": checks,
    "release": "blocked"
    if (
      issues
      or unresolved
      or residual > 1e-6
      or provenance
      or result["assessment"] != "screened"
      or any(v["differences"] for v in comparisons.values())
      or any(c["only_drawing"] or c["only_annex"] or c["duplicate_drawing_lines"] for c in checks)
    )
    else "review",
  }
  return receipt, result | {
    "calibrated": calibrated["results"],
    "record": record,
    "drawing": drawing,
    "schedules": panels,
  }


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument(
    "--import-design", action="store_true", help="Explicitly regenerate the project from the original schedules"
  )
  parser.add_argument("--gate", action="store_true", help="Return nonzero for an unresolved engineering assessment")
  args = parser.parse_args()
  project_packages(PROJECT)
  if args.import_design:
    doc = import_design()
    SYSTEM.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
  doc = _load_json(SYSTEM.read_text())
  report, result = study(doc)
  OUT.mkdir(exist_ok=True)
  (OUT / "evidence.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
  (OUT / "drawing.sdl.json").write_text(json.dumps(result["record"], ensure_ascii=False, indent=2) + "\n")
  for key in ("spans", "circuits", "results", "bom", "summary", "calibrated", "drawing", "schedules"):
    with (OUT / f"{key}.csv").open("w", newline="", encoding="utf-8") as fh:
      writer = csv.DictWriter(fh, fieldnames=result[key][0], lineterminator="\n")
      writer.writeheader()
      for row in result[key]:
        writer.writerow({k: json.dumps(v) if isinstance(v, list) else v for k, v in row.items()})
  print(
    json.dumps(
      {k: report[k] for k in ("transport", "residuals", "max_imbalance_w", "unknown", "different", "release")}, indent=2
    )
  )
  if report["changed_provenance"] or any(v["differences"] for v in report["transport"].values()):
    raise SystemExit(1)
  if args.gate and report["release"] != "review":
    raise SystemExit(3)


if __name__ == "__main__":
  main()
