"""逐面、逐点独立复算直管核验原始场。只对合成规则对照负责。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest
from texsys.package_runtime import load_project_packages
from texsys.project import ProjectError

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples/aidc-thermal-cooling"
RULE = "THM-L3-CFD-HOTSPOT-001"
PROBES = ((0.23, 0.31, 0.61), (0.61, 0.49, 0.61), (1.13, 0.91, 0.61), (0.73, 0.52, 3.21), (0.65, 0.48, 3.47))


def require(predicate, where):
  if not predicate:
    raise ValueError(where)


def close(a, b, reason, tol=1e-7):
  require(type(a) in (int, float) and type(b) in (int, float)
          and math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tol, reason)


def values(raw, cast=float):
  match = re.search(r"(?m)^\s*(\d+)\s*\n\(\s*([^()]+)\)", raw)
  require(match, "missing field")
  seq = list(map(cast, match[2].split()))
  require(len(seq) == int(match[1]) and all(math.isfinite(x) for x in seq), "invalid field")
  return seq


def block(raw, name):
  m = re.search(r"\b" + name + r"\s*\{([^{}]*)\}", raw)
  require(m, name)
  return m[1]


def _verify_deck(case, grid, cfg, r, heat):
  """Reconstruct only inputs with the locked writer. Read solved quantities independently."""
  from texsys_hvac import airflow_cfd_openfoam as air
  from texsys_hvac import airflow_reference

  with TemporaryDirectory() as tmp:
    folder = Path(tmp)
    speed = float(cfg["supply_velocity_m_s"])
    air._write_case_files(
      folder, supply_temp_c=float(cfg["supply_temp_c"]), supply_velocity_m_s=speed, rack_air_heat_w=heat,
      end_time=cfg["iterations"], refinement=r, relaxation=cfg.get("relaxation", "original"),
    )
    airflow_reference.apply_geometry(folder, r, speed, heat, air._PROBE_LOCATIONS)
    expected = {p.relative_to(folder).as_posix(): file_digest(p) for p in folder.rglob("*") if p.is_file()}
    require(expected == grid["case_files"] and canonical_digest(expected) == grid["case_digest"], "input deck")
    actual = {
      p.relative_to(case).as_posix()
      for name in ("0", "constant", "system")
      for p in (case / name).rglob("*")
      if p.is_file() and not p.is_relative_to(case / "constant/polyMesh")
    }
    require(actual == set(expected), "input inventory")
    require(all(file_digest(case / p) == dg for p, dg in expected.items()), "input file")
  require(grid["image"] == air.OPENFOAM_IMAGE and air.OPENFOAM_DIGEST == cfg["image_digest"], "solver image")
  require(grid["mesh_refinement"] == r and grid["iterations"] == cfg["iterations"]
          and grid["relaxation"] == cfg.get("relaxation", "original"), "grid identity")
  close(grid["supply_temp_c"], cfg["supply_temp_c"], "supply temperature")
  close(grid["heat_in_w"], heat, "input heat")
  step = grid["iterations_completed"]
  required = {
    f"{step}/T", f"{step}/phi", "constant/polyMesh/boundary", "constant/polyMesh/owner",
    "log.solver", "log.topoSet", "postProcessing/probes/0/T",
    "postProcessing/outletFlow/0/surfaceFieldValue.dat", "postProcessing/outletTemperature/0/surfaceFieldValue.dat",
  }
  evidence = grid["boundary_flux"]["field_digests"]
  require(set(evidence) == required and all(file_digest(case / rel) == dg for rel, dg in evidence.items()),
          "observation set")


def _mesh_rows(raw, prefix):
  # Accept only the counted ASCII layout written by this single-block benchmark.
  match = re.search(r"(?m)^\s*(\d+)\s*\n\(\s*\n([\s\S]+?)\n\)\s*$", raw)
  require(match, "mesh layout")
  rows = match[2].splitlines()
  require(len(rows) == int(match[1]), "mesh length")
  for row in rows:
    require(row.startswith(prefix + "(") and row.endswith(")"), "mesh record")
    yield row[len(prefix) + 1 : -1].split()


def _structured_balance(mesh, raw_phi, nx, ny, nz, boundary, owners, incoming, leaving):
  """Check coordinates, outward winding and incidence before summing signed phi for each cell."""
  width, depth, height = 1.4, 1.2, 3.6
  dx, dy, dz = 1, nx + 1, (nx + 1) * (ny + 1)
  n = nx * ny * nz
  count = 0
  for point, row in enumerate(_mesh_rows((mesh / "points").read_text(), "")):
    k, t = divmod(point, dz)
    j, i = divmod(t, dy)
    for v, expected in zip(row, (i * width / nx, j * depth / ny, k * height / nz), strict=True):
      close(float(v), expected, "mesh coordinates", 1e-10)
    count += 1
  require(count == dz * (nz + 1), "vertex count")
  neighbours = values((mesh / "neighbour").read_text(), int)
  internal = values(raw_phi.partition("internalField")[2].partition("boundaryField")[0])
  sides = 2 * (nx + ny) * nz
  plane = nx * ny
  first = 3 * n - plane - sides // 2
  require(len(internal) == len(neighbours) == first, "internal face count")
  for name, start, number in (("cold_supply", first, plane), ("hot_return", first + plane, plane),
                               ("walls", first + 2 * plane, sides)):
    patch = block(boundary, name)
    require(re.findall(r"startFace\s+(\d+);", patch) == [str(start)]
            and re.findall(r"nFaces\s+(\d+);", patch) == [str(number)], "patch numbering")
  flows = [*internal, *incoming, *leaving, *([0.0] * sides)]
  require(len(flows) == len(owners), "face count")
  # Each internal face is oriented from the lower indexed cell toward its neighbour.
  # The wall and end faces point out of the volume.
  pending = {}
  for cell in range(n):
    k, rem = divmod(cell, plane)
    j, i = divmod(rem, nx)
    vertex = i + j * dy + k * dz
    for q, limit, step, hop, u, v, low, high in (
      (i, nx, dx, 1, dy, dz, "walls", "walls"),
      (j, ny, dy, nx, dz, dx, "walls", "walls"),
      (k, nz, dz, plane, dx, dy, "cold_supply", "hot_return"),
    ):
      p = vertex + step
      pending[(p, p + u, p + u + v, p + v)] = (cell, cell + hop if q + 1 < limit else high)
      if q == 0:
        p = vertex
        pending[(p, p + v, p + v + u, p + u)] = (cell, low)
  divergence = [0.0] * n
  faces = _mesh_rows((mesh / "faces").read_text(), "4")
  for f, (row, owner, flow) in enumerate(zip(faces, owners, flows, strict=True)):
    face = tuple(map(int, row))
    require(len(face) == 4, "quadrilateral")
    start = face.index(min(face))
    oriented = face[start:] + face[:start]
    if f < first:
      other = neighbours[f]
    elif f < first + plane:
      other = "cold_supply"
    elif f < first + 2 * plane:
      other = "hot_return"
    else:
      other = "walls"
    require(pending.pop(oriented, None) == (owner, other), "face incidence")
    divergence[owner] += flow
    if f < first:
      divergence[other] -= flow
  require(not pending, "unaccounted faces")
  # In this deck deltaT is one second. Integral continuity residuals are normalized by the duct volume.
  volume = width * depth * height
  local = math.fsum(map(abs, divergence)) / volume
  net = math.fsum(divergence) / volume
  require(local <= 1e-4 and abs(net) <= 1e-4, "cell flux continuity")
  return local, net


def _last_measurements(path, step, columns):
  rows = [s for s in path.read_text().splitlines() if s.strip() and not s.lstrip().startswith("#")]
  require(rows and len(rows) == step, "observation timeline")
  for i, line in enumerate(rows, 1):
    data = list(map(float, line.split()))
    require(len(data) == columns + 1 and data[0] == i and all(math.isfinite(v) for v in data), "observation step")
  return data[1:]


def _solved_field(raw, name, step):
  """Require a dimensional field at the reported step, not just a numeric array."""
  kinds = {"T": ("volScalarField", "0 0 0 1 0 0 0"), "phi": ("surfaceScalarField", "0 3 -1 0 0 0 0")}
  kind, dims = kinds[name]
  header = block(raw, "FoamFile")
  for key, expected in (("class", kind), ("format", "ascii"), ("object", name), ("location", f'"{step}"')):
    require(re.findall(r"\b" + key + r"\s+([^;]+);", header) == [expected], "field identity")
  require(re.findall(r"\bdimensions\s+\[([^\]]+)\]\s*;", raw) == [dims], "field dimensions")
  require(len(re.findall(r"\binternalField\b", raw)) == len(re.findall(r"\bboundaryField\b", raw)) == 1,
          "field sections")
  if name == "phi":
    require(re.findall(r"\boriented\s+(\w+);", raw) == ["oriented"], "oriented flux")


def verify_grid(case, grid, r, supply):
  mesh = case / "constant/polyMesh"
  last = grid["iterations_completed"]
  log = (case / "log.solver").read_text()
  require(type(last) is int and 0 < last <= grid["iterations"], "iterations")
  require(re.findall(r"^Time = (\d+)$", log, re.M) == list(map(str, range(1, last + 1))), "solver timeline")
  end = log.split("\nTime = ")[-1]
  require(end.splitlines()[0] == str(last) and "\nEnd" in end and grid["converged"] is True, "solver step")
  residuals = re.findall(r"Solving for (\w+), Initial residual = ([^,]+), Final residual = ([^,]+),", end)
  require(len(residuals) == 5 and {x[0] for x in residuals} == {"Ux", "Uy", "Uz", "T", "p_rgh"}, "unknown equation set")
  for k, a, b in residuals:
    for key, v in (("initial", float(a)), ("final", float(b))):
      require(0 <= v <= 1e-4, k)
      close(grid["residuals"][key][k], v, k, 1e-15)
  cont = re.search(r"sum local = ([^,]+), global = ([^,]+),", end)
  require(cont and all(abs(float(x)) <= 1e-4 for x in cont.groups()), "continuity")
  require(grid["residuals"]["converged"] is True, "residual summary")
  close(grid["residuals"]["continuity_local"], float(cont[1]), "reported local residual", 1e-15)
  close(grid["residuals"]["continuity_global"], float(cont[2]), "reported global residual", 1e-15)
  nx, ny, nz = 7 * r, 4 * r, 18 * r
  plane = nx * ny
  raw_t = (case / str(last) / "T").read_text()
  _solved_field(raw_t, "T", last)
  t = values(raw_t.partition("internalField")[2].partition("boundaryField")[0])
  close(float(re.search(r"value\s+uniform\s+([^;]+);", block(raw_t, "cold_supply"))[1]),
        supply + 273.15, "solved inlet temperature")
  for patch in ("hot_return", "walls"):
    require(re.search(r"type\s+zeroGradient;", block(raw_t, patch)), "thermal boundary")
  require(len(t) == grid["mesh_cells"] == plane * nz and min(t) > 0, "cell count")
  owners = values((mesh / "owner").read_text(), int)
  b = (mesh / "boundary").read_text()
  raw_phi = (case / str(last) / "phi").read_text()
  _solved_field(raw_phi, "phi", last)
  phi = raw_phi.split("boundaryField")[1]
  incoming, leaving = [], []
  for name, rates in (("cold_supply", incoming), ("hot_return", leaving)):
    data = block(b, name)
    require(int(re.search(r"nFaces\s+(\d+);", data)[1]) == plane, name)
    start = int(re.search(r"startFace\s+(\d+);", data)[1])
    rates.extend(values(block(phi, name)))
    require(len(rates) == plane, "patch length")
    if name == "hot_return":
      ids = owners[start : start + plane]
      require(set(ids) == set(range(len(t) - plane, len(t))), "outlet owners")
      out = math.fsum(t[i] * q for i, q in zip(ids, rates, strict=True)) / math.fsum(rates)
  require(
    max(incoming) < 0 < min(leaving) and re.search(r"value\s+uniform\s+0;", block(phi, "walls")), "flow direction"
  )
  local, net = _structured_balance(mesh, raw_phi, nx, ny, nz, b, owners, incoming, leaving)
  close(local, float(cont[1]), "local field residual", 1e-9)
  close(net, float(cont[2]), "global field residual", 1e-9)
  for flow in incoming:
    close(-flow, 2.1 / plane, "nonuniform inlet", 1e-10)
  close(-math.fsum(incoming), 2.1, "supply flow")
  close(grid["flow_in_m3_s"], 2.1, "reported supply flow")
  close(grid["flow_out_m3_s"], math.fsum(leaving), "reported return flow", 1e-9)
  pp = case / "postProcessing"
  for key, value in [("outletFlow", math.fsum(leaving)), ("outletTemperature", out)]:
    observed, = _last_measurements(pp / key / "0/surfaceFieldValue.dat", last, 1)
    close(observed, value, key, 1e-9 if key == "outletFlow" else 1e-6)
  close(out, grid["outlet_flux_weighted_k"], "weighted temperature", 1e-6)
  selected = values((mesh / "sets/rackCells").read_text(), int)
  heated = [i for i in range(len(t)) if r <= i // plane < 2 * r or 4 * r <= i // plane < 15 * r]
  require(sorted(selected) == heated and len(heated) == 336 * r**3, "source mask")
  require(sorted(values((mesh / "sets/rackZone").read_text(), int)) == heated, "rack zone set")
  zone = block((mesh / "cellZones").read_text(), "rackZone")
  require(sorted(values(zone, int)) == heated, "heated cell zone")
  options = (case / "constant/fvOptions").read_text()
  source = float(re.search(r"\bT\s+\((\S+)\s+0\);", options)[1])
  heat = 1.18 * 1005 * source * len(heated) * 1.4 * 1.2 * 3.6 / len(t)
  close(heat, 40000, "heat source")
  heat_out = math.fsum(leaving) * (out - 273.15 - supply) * 1.18 * 1005
  close(grid["heat_out_w"], heat_out, "heat balance", 1e-3)
  require(abs(math.fsum(leaving) / 2.1 - 1) < 0.001 and abs(heat_out / heat - 1) < 0.01, "conservation")
  close(abs(heat_out / heat - 1), grid["heat_relative_error"], "reported heat error", 1e-8)
  close(abs(math.fsum(leaving) / 2.1 - 1), grid["mass_relative_error"], "reported mass error", 1e-10)
  path = pp / "probes/0/T"
  header = re.findall(r"^#\s*Probe\s+(\d+)\s+\(([^()]+)\)\s*$", path.read_text(), re.M)
  require([(int(i), tuple(map(float, xyz.split()))) for i, xyz in header] == list(enumerate(PROBES)), "probe coordinates")
  measured = _last_measurements(path, last, 5)
  channels = [*grid["rack_inlet_probes_c"], grid["rack_exhaust_c"], grid["crah_return_c"]]
  for index, ((x, y, z), logged, tag) in enumerate(zip(PROBES, measured, channels, strict=True)):
    loc = int(x * nx / 1.4) + nx * int(y * ny / 1.2) + plane * int(z * nz / 3.6)
    require(grid["boundary_flux"]["matching_probe_cells"][index] == [loc], "probe address")
    close(t[loc], logged, "probe-cell")
    close(logged - 273.15, tag, "probe-report")
  shi = (math.fsum(channels[:3]) / 3 - supply) / (channels[-1] - supply)
  close(shi, grid["shi"], "SHI")
  close(1 - shi, grid["rhi"], "RHI")
  close(max(channels[:3]), grid["max_rack_inlet_c"], "peak")
  ref = 40000 / (2.1 * 1.18 * 1005)
  deviation = max(abs(v - supply - ref / 12) for v in channels[:3])
  require(deviation < 0.5 and 0 <= shi < 0.1, "preheat or index")
  return {
    "cell_continuity_local": local,
    "cell_continuity_global": net,
    "cells": len(t),
    "steps": last,
    "channel_c": channels,
    "shi": shi,
    "heat_out_w": heat_out,
    "preheat_deviation_k": deviation,
    "mixed_deviation_k": out - 273.15 - supply - ref,
  }


def _verify_grid_summary(grid, case, name, readback, supply, r):
  fault = name == "fault"
  expect = [(RULE, "verification_duct")] if fault else []
  require(grid["status"] == ("fail" if fault else "pass"), "grid status")
  require([(v["rule"], v["target"]) for v in grid["violations"]] == expect
          and grid["observed_exceedances"] == grid["violations"], "grid violations")
  require((max(readback["channel_c"][:3]) > 27) == fault, "threshold direction")
  require(grid["solver"] == "OpenFOAM-v2606", "solver identity")
  flux = grid["boundary_flux"]
  require(flux["unbound_backflow"] is False and flux["backflow_faces"] == 0
          and flux["return_backflow_m3_s"] == 0 and flux["outlet_face_count"] == 28 * r**2
          and flux["heated_cells"] == 336 * r**3 and len(flux["matching_probe_cells"]) == 5,
          "boundary summary")
  for key, expected in (("in_m3_s", 2.1), ("net_out_m3_s", grid["flow_out_m3_s"]),
                        ("gross_out_m3_s", grid["flow_out_m3_s"]), ("face_weighted_k", grid["outlet_flux_weighted_k"])):
    close(flux[key], expected, "boundary summary")
  bulk = grid["bulk_reference"]
  ref = 40000 / (2.1 * 1.18 * 1005)
  close(bulk["rise_k"], ref, "bulk rise")
  close(bulk["preheat_k"], ref / 12, "bulk preheat")
  close(bulk["mixed_difference_k"], readback["mixed_deviation_k"], "bulk difference")
  for value, err in zip(readback["channel_c"][:3], bulk["probe_differences_k"], strict=True):
    close(err, value - supply - ref/12, "local difference")
  root = case.parent.parent
  for path in grid["vtk_files"]:
    candidate = (root / path).resolve()
    require(candidate.is_relative_to(case / "VTK") and candidate.is_file(), "foreign VTK")


def _verify_summary(res, grids):
  fine = res["mesh_study"][-1]
  require(res["probe_locations_m"] == [list(p) for p in PROBES], "reported probe positions")
  for name, value in fine.items():
    if name != "bulk_reference":
      require(canonical_digest(res[name]) == canonical_digest(value), "fine summary " + name)
  deltas = [abs(a-b) for a,b in zip(grids[1]["channel_c"], grids[2]["channel_c"], strict=True)]
  for delta, recorded in zip(deltas, res["last_probe_deltas_k"], strict=True):
    close(delta, recorded, "individual channel delta")
  index_delta = abs(grids[2]["shi"] - grids[1]["shi"])
  close(res["last_delta_shi"], index_delta, "index delta")
  close(res["shi_margin"], .1 - grids[2]["shi"], "SHI margin")
  close(res["inlet_margin_k"], 27 - max(grids[2]["channel_c"][:3]), "inlet margin")
  require(res["shi_margin"] > index_delta, "index uncertainty")


def _manifest(directory):
  require(directory.is_dir() and not directory.is_symlink(), "missing or linked evidence directory")
  paths = list(directory.rglob("*"))
  require(not any(p.is_symlink() for p in paths), "symbolic link")
  return {p.relative_to(directory).as_posix(): file_digest(p) for p in paths if p.is_file()}


def verify(report, directory):
  require(report["digest"] == canonical_digest({k:v for k,v in report.items() if k != "digest"}), "report changed")
  require(report["air_evidence_scope"] == "synthetic-vertical-duct-only" and report["status"] == "indeterminate",
          "regression scope")
  require(not directory.is_symlink(), "symbolic link")
  directory = directory.resolve()
  require(
    report["registry"] == file_digest(ROOT / "spec/standards/invariants-registry.json")
    and report["driver"] == file_digest(ROOT / "tools/audit_invariants.py"),
    "registry or driver changed",
  )
  load_project_packages(PROJECT)
  (project,) = [s for s in report["projects"] if s["project"] == PROJECT.name]
  require(set(project["sources"]) == {"texsys.lock", "texsys.toml", "src/thermal.study.json"}
          and project["evidence_class"] == "synthetic-regression", "project scope")
  for path, dg in project["sources"].items():
    require((PROJECT / path).resolve().is_relative_to(PROJECT) and file_digest(PROJECT / path) == dg, path)
  require(_manifest(directory) == project["raw_fields"], "raw field manifest")
  require({p.name for p in directory.iterdir()} == {"normal", "fault", "missing"}, "case inventory")
  (probe,) = project["probes"]
  require(
    probe["rule"] == RULE and probe["target"] == "verification_duct"
    and probe["module"] == "texsys_hvac.airflow_cfd_openfoam" and probe["function"] == "run_hotspot_verification"
    and probe["path"] == "l3_airflow_cfd/supply_temp_c" and probe["value"] == 26 and probe["matches"] is True
    and set(probe["runs"]) == {"normal", "fault", "missing"}
    and probe["solver_digest"] == file_digest(ROOT / "packages/hvac/src/texsys_hvac/airflow_cfd_openfoam.py"),
    "rule identity",
  )
  study = json.loads((PROJECT / "src/thermal.study.json").read_text())
  base = probe["normal_input"]
  require(base == {k: study[k] for k in ("it_load", "l3_airflow_cfd")}, "input identity")
  it = base["it_load"]
  heat = 2000 * it["total_it_kw"] * (1 - it["liquid_cooling_fraction"]) / it["rack_count"]
  close(heat, 40000, "two-rack heat")
  basis = base["l3_airflow_cfd"]
  require((basis["supply_temp_c"],basis["max_rack_inlet_c"],basis["max_shi"],basis["supply_velocity_m_s"])
          == (20,27,.25,1.25), "reference changed")
  result = {}
  for name, temp, status in (("normal", 20.0, "pass"), ("fault", 26.0, "fail"), ("missing", None, "indeterminate")):
    sample = deepcopy(base)
    cfg = sample["l3_airflow_cfd"]
    if temp is None:
      del cfg["supply_temp_c"]
    else:
      cfg["supply_temp_c"] = temp
    run = probe["runs"][name]
    res = run["result"]
    require(
      run["input_digest"] == canonical_digest(sample)
      and res["status"] == status and run["matches"] is True
      and res["criteria"] == "project-and-INV-THM-005"
      and res["scope"] == "synthetic-vertical-duct"
      and res["engineering_release"] is False,
      name,
    )
    require(res["index_limits"] == {"project_max_shi": 0.25, "min_rhi": 0.9, "effective_max_shi": 0.1}, "limits")
    if temp is None:
      require(
        res["reason"] == "unbound-or-invalid-cfd-boundary"
        and not res.get("mesh_study") and not res.get("violations")
        and res["unresolved"] == [{"target": "verification_duct", "reason": "unbound-or-invalid-cfd-boundary"}]
        and not any((directory / name).iterdir()),
        "missing run",
      )
      continue
    require(len(res["mesh_study"]) == len(list((directory / name).iterdir())) == 3, "three grids required")
    grids = []
    for r, grid in enumerate(res["mesh_study"], 1):
      (case,) = (directory / name).glob(f"openfoam-grid{r}-*")
      _verify_deck(case, grid, cfg, r, round(heat, 1))
      readback = verify_grid(case, grid, r, temp)
      _verify_grid_summary(grid, case, name, readback, temp, r)
      grids.append(readback)
    delta = max(abs(a - b) for a, b in zip(grids[1]["channel_c"], grids[2]["channel_c"], strict=True))
    peak = max(grids[2]["channel_c"][:3])
    close(delta, res["last_delta_k"], "probe delta")
    require(
      delta < 0.5
      and temp < 27
      and ((peak < 27 - delta and status == "pass") or (peak > 27 + delta and status == "fail")),
      "temperature decision",
    )
    require(
      [(v["rule"], v["target"]) for v in res["violations"]]
      == ([(RULE, "verification_duct")] if name == "fault" else []),
      "target",
    )
    _verify_summary(res, grids)
    result[name] = {"peak_c": peak, "delta_k": delta, "grids": grids}
  for a, b in zip(result["normal"]["grids"], result["fault"]["grids"], strict=True):
    for x, y in zip(a["channel_c"], b["channel_c"], strict=True):
      close(y - x, 6.0, "uniform boundary shift", 1e-4)
  require(_manifest(directory) == project["raw_fields"], "field drift during verification")
  require(all(file_digest(PROJECT / path) == dg for path, dg in project["sources"].items()), "project drift")
  load_project_packages(PROJECT)
  return {"checks": "matched", "scope": "synthetic-vertical-duct", "engineering_release": False, **result}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--report", type=Path, required=True)
  parser.add_argument("--air-evidence", type=Path, required=True)
  opts = parser.parse_args()
  try:
    print(json.dumps(verify(json.loads(opts.report.read_text()), opts.air_evidence), allow_nan=False))
  except (OSError, KeyError, TypeError, ValueError, RuntimeError, IndexError, AttributeError, ArithmeticError, ProjectError) as exc:
    print(json.dumps({"checks": "error", "reason": str(exc), "engineering_release": False}))
    sys.exit(2)
