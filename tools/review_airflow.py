"""在热域参考工程上改变迭代上限和松弛策略，核对原始场、守恒量及结论的数值敏感性。"""

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.locked_assets import locked_package_roots
from texsys.package_runtime import load_project_packages
from texsys.status import status_exit_code

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples/aidc-thermal-cooling"


def review(directory):
  source = PROJECT / "src/thermal.study.json"
  roots = locked_package_roots(PROJECT)
  load_project_packages(PROJECT)
  from texsys_hvac import airflow_cfd_openfoam as cfd
  from texsys_hvac.thermal_domain import evaluate_thermal_project

  study = json.loads(source.read_text())
  basis = evaluate_thermal_project(PROJECT, run_l3_fem=False, run_l3_cfd=False)
  if basis["source_digests"]["study"] != canonical_digest(study):
    raise ValueError("thermal study changed")
  chain = basis["checks"]["thermal_chain_air_transient"]
  results = []
  for profile in ("original", "damped"):
    current = deepcopy(study)
    cfg = current["l3_airflow_cfd"]
    cfg.update(iterations=3500, relaxation=profile)
    run_dir = directory / profile
    result = cfd.run_qualified_airflow_cfd(current, chain, output_dir=run_dir)
    grids = result.get("mesh_study", [])
    for grid in grids:
      if not grid.get("case_digest"):
        continue
      case, = run_dir.glob(f"openfoam-grid{grid['mesh_refinement']}-*")
      if any(file_digest(case / f) != dg for f, dg in grid["case_files"].items()):
        raise ValueError("OpenFOAM input drift")
      for key in ("vtk_files",):
        grid[key] = [Path(p).relative_to(directory).as_posix() for p in grid[key]]
      # Independent enthalpy check using the boundary integral rather than a point probe.
      ideal_k = grid["heat_in_w"] / (1.18 * 1005 * grid["flow_in_m3_s"])
      actual_k = grid["outlet_flux_weighted_k"] - (cfg["supply_temp_c"] + 273.15)
      discrepancy = abs(grid["flow_out_m3_s"] * actual_k / (grid["flow_in_m3_s"] * ideal_k) - 1)
      if not math.isclose(discrepancy, grid["heat_relative_error"], abs_tol=1e-12):
        raise ValueError("inconsistent enthalpy integral")
      grid.update(ideal_mixed_rise_k=ideal_k, outlet_mixed_rise_k=actual_k)
    if "vtk_files" in result:
      result["vtk_files"] = grids[-1]["vtk_files"]
    results.append({"config": cfg, "input_digest": canonical_digest(current), "result": result})
  if (roots != locked_package_roots(PROJECT) or canonical_digest(json.loads(source.read_text())) != canonical_digest(study)
      or file_digest(PROJECT / "texsys.lock") != basis["source_digests"]["texsys.lock"]):
    raise ValueError("project changed during refinement study")
  status = "indeterminate"
  if any(r["result"]["status"] == "error" for r in results):
    status = "error"
  elif all(r["result"]["status"] == "pass" for r in results):
    delta = max(abs(results[0]["result"][key] - results[1]["result"][key])
                for key in ("max_rack_inlet_c", "rack_exhaust_c", "crah_return_c"))
    if delta < 0.5:
      status = "pass"
  elif all(r["result"]["status"] == "fail" for r in results):
    status = "fail"
  return {"status": status, "source": basis["source_digests"], "solver": file_digest(Path(cfd.__file__)),
          "driver": file_digest(Path(__file__)), "runs": results, "row_signoff": False,
          "files": {p.relative_to(directory).as_posix(): file_digest(p) for p in sorted(directory.rglob("*")) if p.is_file()}}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  dest = parser.parse_args().output.resolve()
  dest.mkdir(parents=True)
  try:
    report = review(dest)
  except Exception as exc:
    report = {"status": "error", "reason": str(exc)}
  write_json(dest / "review.json", report)
  print(json.dumps({"status": report["status"], "reason": report.get("reason"), "digest": canonical_digest(report)}))
  raise SystemExit(status_exit_code(report["status"]))
