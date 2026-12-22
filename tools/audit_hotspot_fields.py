"""对已有直管三态原始场作单变量扰动，逐项更新内容摘要并核对拒绝原因。"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import runpy
import shutil
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.project import ProjectError

ROOT = Path(__file__).resolve().parents[1]
VERIFIER = ROOT / "tools/verify_hotspot_fields.py"
CASES = {
  "missing-return": "raw field manifest",
  "supply-deck": "input deck",
  "empty-deck": "input deck",
  "extra-deck": "input inventory",
  "flux-units": "field dimensions",
  "stale-temperature": "field identity",
  "missing-study": "project scope",
  "substitute-image": "solver image",
  "node-position": "mesh coordinates",
  "reverse-face": "face incidence",
  "interior-flux": "cell flux continuity",
  "zone-membership": "heated cell zone",
  "probe-label": "probe coordinates",
  "probe-cell": "probe-cell",
  "stale-outlet": "outletTemperature",
  "solver-residual": "T",
  "wrong-object": "target",
  "lost-threshold": "limits",
  "reported-peak": "fine summary max_rack_inlet_c",
  "missing-grid": "three grids required",
  "fake-margin": "inlet margin",
  "missing-as-pass": "missing",
  "absent-solution": "observation set",
}


def mutate_text(kind, raw):
  if kind == "supply-deck":
    return re.sub(r"(value\s+uniform )299\.15;", r"\g<1>298.15;", raw, count=1)
  if kind == "flux-units":
    return raw.replace("[0 3 -1 0 0 0 0]", "[1 0 -1 0 0 0 0]", 1)
  if kind == "stale-temperature":
    return re.sub(r'location\s+"\d+";', 'location "0";', raw, count=1)
  if kind == "node-position":
    return raw.replace("(0 0 0)", "(0 0 0.01)", 1)
  if kind == "reverse-face":
    return raw.replace("4(1 9 49 41)", "4(1 41 49 9)", 1)
  if kind == "zone-membership":
    return raw.replace("\n28\n29\n", "\n0\n29\n", 1)
  if kind == "probe-label":
    return raw.replace("Probe 0 (0.23", "Probe 0 (0.27", 1)
  if kind == "stale-outlet":
    parts = raw.rstrip().splitlines()
    parts[-1] = parts[-1].split()[0] + "\t310.0"
    return "\n".join(parts) + "\n"
  if kind == "solver-residual":
    a, b = raw.rsplit("\nTime = ", 1)
    return a + "\nTime = " + re.sub(r"Solving for T, Initial residual = [^,]+,", "Solving for T, Initial residual = 0.03,", b)
  if kind in {"interior-flux", "probe-cell"}:
    prefix, payload = raw.split("internalField", 1)
    decl, data = payload.split("(\n", 1)
    lines = data.splitlines(keepends=True)
    # The first inlet probe is in cell (1, 1, 3) of the first mesh.
    i, offset = (0, 0.01) if kind == "interior-flux" else (3 * 28 + 7 + 1, -2.)
    lines[i] = f"{float(lines[i]) + offset}\n"
    return prefix + "internalField" + decl + "(\n" + "".join(lines)
  raise ValueError("unrecognized mutation")


def change(doc, directory, kind):
  project, = [p for p in doc["projects"] if p["project"] == "aidc-thermal-cooling"]
  tests = project["probes"][0]["runs"]
  fault = tests["fault"]["result"]
  grid = fault["mesh_study"][0]
  case, = (directory / "fault").glob("openfoam-grid1-*")
  step = grid["iterations_completed"]
  if kind == "missing-return":
    (case / str(step) / "phi").unlink()
  elif kind == "extra-deck":
    path = case / "system/fvOptions"
    with path.open("x") as stream:
      stream.write((case / "constant/fvOptions").read_text())
    project["raw_fields"][path.relative_to(directory).as_posix()] = file_digest(path)
  elif kind == "empty-deck":
    grid["case_files"] = {}
    grid["case_digest"] = canonical_digest({})
  elif kind == "missing-study":
    project["sources"].pop("src/thermal.study.json")
  elif kind == "substitute-image":
    grid["image"] = "invalid.example/foreign@" + grid["image"].split("@")[1]
  elif kind == "wrong-object":
    fault["violations"][0]["target"] = "data_hall_3d_cfd"
  elif kind == "lost-threshold":
    fault["index_limits"]["effective_max_shi"] = .25
  elif kind == "reported-peak":
    fault["max_rack_inlet_c"] = 25.
  elif kind == "missing-grid":
    fault["mesh_study"].pop()
  elif kind == "fake-margin":
    fault["inlet_margin_k"] = 1.
  elif kind == "missing-as-pass":
    tests["missing"]["result"]["status"] = "pass"
  elif kind == "absent-solution":
    grid["boundary_flux"]["field_digests"].pop(f"{step}/phi")
  else:
    rel = {
      "flux-units": f"{step}/phi", "stale-temperature": f"{step}/T",
      "supply-deck": "0/T", "node-position": "constant/polyMesh/points", "reverse-face": "constant/polyMesh/faces",
      "interior-flux": f"{step}/phi", "probe-cell": f"{step}/T", "zone-membership": "constant/polyMesh/cellZones",
      "probe-label": "postProcessing/probes/0/T", "stale-outlet": "postProcessing/outletTemperature/0/surfaceFieldValue.dat",
      "solver-residual": "log.solver",
    }[kind]
    path = case / rel
    raw = path.read_text()
    edited = mutate_text(kind, raw)
    if edited == raw:
      raise ValueError(f"ineffective mutation {kind}")
    path.write_text(edited)
    dg = file_digest(path)
    project["raw_fields"][path.relative_to(directory).as_posix()] = dg
    if rel in grid["case_files"]:
      grid["case_files"][rel] = dg
      grid["case_digest"] = canonical_digest(grid["case_files"])
    if rel in grid["boundary_flux"]["field_digests"]:
      grid["boundary_flux"]["field_digests"][rel] = dg
  doc.pop("digest")
  doc["digest"] = canonical_digest(doc)


def audit(report, directory):
  original = json.loads(report.read_text())
  verifier = file_digest(VERIFIER)
  verify = runpy.run_path(str(VERIFIER))["verify"]
  before = verify(original, directory)
  results = {}
  for kind, reason in CASES.items():
    with TemporaryDirectory() as tmp:
      copy = Path(tmp) / "duct"
      shutil.copytree(directory, copy, symlinks=True)
      sample = deepcopy(original)
      change(sample, copy, kind)
      if sample["digest"] == original["digest"] and kind != "missing-return":
        raise ValueError("unchanged case " + kind)
      try:
        verify(sample, copy)
      except ValueError as exc:
        actual = str(exc)
      else:
        actual = "accepted"
      results[kind] = {"expected":reason, "actual":actual, "matches":actual==reason, "report_digest":sample["digest"]}
  after = json.loads(report.read_text())
  if file_digest(VERIFIER) != verifier or after != original or verify(after, directory) != before:
    raise ValueError("control drift")
  return {
    "kind": "texsys.duct-evidence-audit", "scope": "synthetic-vertical-duct", "engineering_release": False,
    "source_digest": original["digest"], "verifier_digest": verifier, "driver_digest":file_digest(Path(__file__)),
    "control": before, "cases": results, "status": "pass" if all(x["matches"] for x in results.values()) else "fail",
  }


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--air-evidence", type=Path, required=True)
  parser.add_argument("--report", type=Path, required=True)
  parser.add_argument("--output", type=Path, required=True)
  opts = parser.parse_args()
  if opts.output.exists() or opts.output.resolve().is_relative_to(opts.air_evidence.resolve()):
    parser.error("choose a new output outside the evidence directory")
  try:
    result = audit(opts.report, opts.air_evidence)
  except (OSError, LookupError, TypeError, ValueError, ProjectError, RuntimeError, ArithmeticError, AttributeError) as exc:
    result = {"status":"error","reason":str(exc),"engineering_release":False}
  result["digest"] = canonical_digest(result)
  write_json(opts.output, result)
  print(json.dumps({k:v for k,v in result.items() if k not in ("control","cases")}, ensure_ascii=False))
  return {"pass":0, "fail":1, "error":2}[result["status"]]


if __name__ == "__main__":
  raise SystemExit(main())
