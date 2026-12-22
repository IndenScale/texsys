"""预先给出预期状态的边界、工程反例、变形与故障注入。两个项目独立加载。"""

from __future__ import annotations

from collections import Counter
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from texsys.assessment import assess
from texsys.evidence import file_digest
from texsys.project import ProjectError
from texsys.strict_json import load

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = {"aidc": "aidc-service", "keyboard": "keyboard-matrix"}


def edit(obj, changes):
  result = copy.deepcopy(obj)
  for path, new in changes.items():
    cursor = result
    for key in path.split("/")[:-1]:
      cursor = cursor[int(key)] if isinstance(cursor, list) else cursor[key]
    key = path.split("/")[-1]
    if new is ...:
      del cursor[key]
    else:
      cursor[key] = new
  return result


def cases(domain, reference):
  yield "reference", "pass", {}, {}
  yield "unlisted_claim", "fail", {"approval": True}, {}
  yield "empty", "indeterminate", {}, {}, "{}"
  yield "duplicated_field", "error", {}, {}, '{"r":{},"r":{}}'
  yield "nan", "error", {}, {}, '{"measured":NaN}'
  yield "overflow", "error", {}, {}, '{"measured":3.22e498}'
  yield "unicode", "error", {}, {}, r'{"value":"\udd00"}'
  yield "no_file", "indeterminate", {}, {}, None
  yield "bytes_limit", "error", {}, {}, " " * (512 * 1024) + "{}"
  yield "bad_provenance", "error", {}, {"provenance": []}
  yield "unbound_basis", "error", {}, {"criteria/" + ("A-AMP" if domain == "aidc" else "K-SHEET") + "/basis": "xyz"}
  yield "mismatched_unit", "error", {}, {"criteria/" + ("A-AMP" if domain == "aidc" else "K-SHEET") + "/unit": "mA"}
  yield "inverted_gate", "error", {}, {"criteria/" + ("A-AMP" if domain == "aidc" else "K-SHEET") + "/op": ">="}
  if domain == "keyboard":
    yield "alternative_matrix", "pass", {
      **{"keys/" + key + "/diode": "row-col" for key in reference["keys"]}, "firmware/direction": "row-col"}, {}
    yield "alternative_plate", "pass", {"plate/material": "AL"}, {}
    yield "alternative_cap", "pass", {"keys/k1/cap": "thin"}, {}
    yield "single_diode_reversed", "fail", {"keys/k1/diode": "row-col"}, {}
    yield "phantom_only", "fail", {"keys/k0/diode": "wire"}, {}
    yield "open", "fail", {"keys/k2/diode": "open"}, {}
    yield "ghost_and_strike", "fail", {"keys/k0/diode": "wire", "keys/k3/cap": "accent"}, {}
    yield "stuck_key_pin", "fail", {"keys/k3/pins": ["GP2", "GP4"]}, {}
    yield "reserved_pad", "fail", {"firmware/rows": ["GP0", "GP3"]}, {}
    yield "missing_key", "indeterminate", {"keys/k2": ...}, {}
    yield "missing_cap", "indeterminate", {"keys/k2/cap": ...}, {}
    yield "missing_cap_model", "indeterminate", {"keys/k2/cap": "custom"}, {}
    yield "unsupported_response", "indeterminate", {}, {"requirements/caps/deep/mass_g": 5.33}
    yield "bool_as_address", "fail", {"firmware/map/k0": [False, 0]}, {}
    yield "map_collision", "fail", {"firmware/map/k2": [0, 0]}, {}
    yield "unknown_clearance", "indeterminate", {"keys/k3/cut_mm": None}, {}
    yield "too_fast", "fail", {"firmware/settle_us": 19}, {}
    yield "no_debounce", "fail", {"firmware/debounce_ms": 0}, {}
    yield "slow_usb", "fail", {"firmware/debounce_ms": 7}, {}
    yield "correct_debounce", "pass", {"firmware/settle_us": 20}, {}
    yield "bad_impact", "fail", {"keys/k5/cap": "standard"}, {}
    yield "partial_overlap", "fail", {"keys/k5/xy_mm": [48, 37]}, {}
    yield "float_as_integer", "fail", {"firmware/debounce_ms": 5.03}, {}
    yield "nominal_equal", "pass", {"keys/k0/xy_mm": [16.85, 18]}, {}
    yield "machining_exceeds_datum", "fail", {"keys/k0/xy_mm": [16.75, 18]}, {}
    for field, minimum, maximum in (("plate/thickness_mm", 1.45, 1.55), ("keys/k0/cut_mm", 13.95, 14.05)):
      for at, value in (("low", minimum), ("high", maximum)):
        for offset in (-1, 0, 1):
          x = round(value + offset * 1e-6, 6)
          expected = "pass" if minimum <= x <= maximum else "fail"
          yield f"{field}_{at}_{offset}", expected, {field: x}, {}
  else:
    key = "racks/SU1-RK01/feeds/UPS-B"
    yield "alternate_feeder", "pass", {key + "/parallel": 3, key + "/section": "C35"}, {}
    yield "tank_5000", "pass", {"tank": "T5"}, {}
    yield "alternative_pipes", "pass", {"racks/SU1-RK01/pipe": "P34"}, {}
    yield "overweight", "fail", {"tank": "T8"}, {}
    yield "underpowered", "fail", {"battery": "B1"}, {}
    yield "wrong_sink", "fail", {"sink": "S620"}, {}
    yield "thermal_peak", "fail", {"tank": "T2"}, {}
    yield "missing_rail", "fail", {key: ...}, {}
    yield "one_conductor", "fail", {key + "/parallel": 1}, {}
    yield "undersized_branch", "fail", {key + "/section": "C16"}, {}
    yield "narrow_header", "fail", {"header": "P42"}, {}
    yield "one_pair", "fail", {"racks/SU1-RK02/pairs": 1}, {}
    yield "bool_circuit", "fail", {key + "/parallel": True}, {}
    yield "unsupported_section", "indeterminate", {key + "/section": "new"}, {}
    yield "missing_rack", "indeterminate", {"racks/SU1-RK01": ...}, {}
    yield "missing_tank", "indeterminate", {"tank": None}, {}
    yield "extra_rack", "fail", {"racks/phantom": reference["racks"]["SU1-RK02"]}, {}
    yield "compound", "fail", {"tank": "T8", "battery": "B1", "header": "P27"}, {}
    yield "curve_outside", "indeterminate", {}, {"requirements/curve": [[750, 100], [950, 80]]}
    yield "mistyped_media", "error", {}, {"requirements/water/kind": "air"}
    yield "upward_curve", "error", {}, {"requirements/curve": [[50, 200], [550, 490]]}
    yield "invalid_share", "error", {}, {"requirements/cases/1/high_share": 0.25}
    yield "zero_density", "error", {}, {"requirements/water/density_kg_m3": 0}
    yield "duplicate_contingency", "error", {}, {"requirements/cases/1/id": "A1"}
    yield "unexercised_rail", "error", {}, {
      "requirements/cases/1/rail": "UPS-A", "requirements/cases/3/rail": "UPS-A"}
    yield "invalid_resistance", "error", {}, {"requirements/cables/C50/ohm_m": -0.00045}
    yield "no_water_guarantee", "indeterminate", {}, {"requirements/chart_uncertainty_kpa": 600}
    yield "loss_of_room_cooling", "fail", {}, {"requirements/room_kw": 1.5}


def one(domain):
  root = ROOT / "examples" / PROJECTS[domain]
  contract = load(root / "src/brief.json")
  reference = load(root / "src/design.json")
  results = []
  with TemporaryDirectory() as tmp:
    brief = Path(tmp) / "brief.json"
    candidate = Path(tmp) / "design.json"
    for name, expected, changes, alterations, *raw in cases(domain, reference):
      design = edit(reference, changes)
      brief.write_text(json.dumps(edit(contract, alterations), ensure_ascii=False))
      data = raw[0] if raw else json.dumps(design)
      if data is None:
        candidate.unlink(missing_ok=True)
      else:
        candidate.write_text(data)
      result = {"id": name, "expected": expected, "kind": "basis" if alterations else "candidate"}
      try:
        report = assess(root, candidate, contract_file=brief)
      except (ProjectError, ArithmeticError, TypeError, ValueError, KeyError) as exc:
        result.update(status="error", error=type(exc).__name__)
      else:
        failures = [r for r in report["checks"] if r["status"] == "fail"]
        result.update(status=report["status"], report=report["digest"], issue=report["issue"],
                      rules=sorted({r["rule"] for r in failures}))
        if failures:
          result["first_margin"] = failures[0]["margin"]
        if name == "loss_of_room_cooling":
          result["unjustified_traces"] = sum("transient" in s for s in report["facts"]["scenarios"].values())
      results.append(result)
    a = assess(root)
    # Two documents can encode the very same design. A digest must not depend on field order.
    def reverse(doc):
      if isinstance(doc, dict):
        return {k: reverse(v) for k, v in reversed(doc.items())}
      if isinstance(doc, list):
        return [reverse(x) for x in doc]
      return doc

    candidate.write_text(json.dumps(reverse(reference)))
    b = assess(root, candidate)
    assert a["input_digest"] == b["input_digest"]
    coverage = Counter(r["expected"] + "/" + r["status"] for r in results)
    return dict(domain=domain, basis=a["basis"], probe=file_digest(Path(__file__)),
                input_reordering_preserved=a["digest"] == b["digest"], matrix=dict(sorted(coverage.items())),
                cases=results)


def run(output):
  rows = []
  for domain in PROJECTS:
    raw = subprocess.check_output([sys.executable, "-B", __file__, "--domain", domain], text=True)
    data = json.loads(raw)
    print(domain, len(data["cases"]), data["matrix"], "order", data["input_reordering_preserved"])
    for r in data["cases"]:
      if r["expected"] != r["status"] or r.get("unjustified_traces"):
        print(r["id"], r["expected"], r["status"], r.get("unjustified_traces", ""))
    rows.append(data)
  with output.open("x") as stream:
    json.dump(rows, stream, ensure_ascii=False, sort_keys=True, indent=2)
    stream.write("\n")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  group = parser.add_mutually_exclusive_group(required=True)
  group.add_argument("--domain", choices=PROJECTS)
  group.add_argument("--output", type=Path)
  args = parser.parse_args()
  if args.domain:
    print(json.dumps(one(args.domain), ensure_ascii=False, allow_nan=False))
  else:
    run(args.output)
