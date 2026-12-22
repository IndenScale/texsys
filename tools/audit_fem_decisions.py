"""同一项目内先实际求解，再逐项删除或破坏一条有限元证据。每次只加载一个项目。"""

import argparse
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import sys
from unittest.mock import patch

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.package_runtime import load_project_packages

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = {"plate": "aidc-thermal-cooling", "busbar": "aidc-power-substation"}


def audit(part):
  project = ROOT / "examples" / PROJECTS[part]
  load_project_packages(project)
  if part == "plate":
    from texsys_hvac import coldplate_fem_ngsolve as solver
    from texsys_hvac.thermal_domain import evaluate_thermal_project

    study = json.loads((project / "src/thermal.study.json").read_text())
    report = evaluate_thermal_project(project, run_l3_cfd=False)
    names = {"mesh_study": "_solve_mesh"}
    run = solver.run_l3_coldplate_fem
    state_name = "thermal_chain_air_transient"
    key = "l3_coldplate_fem"
  else:
    from texsys_electrical import em_fem_ngsolve as solver
    from texsys_electrical.power_domain import evaluate_power_project
    from texsys_electrical.power_projection import load_study

    study = load_study(project, "src/power.study.json")
    report = evaluate_power_project(project)
    names = {
      "mesh_study": "_solve_busbar_coupled_em_thermal",
      "transformer_mesh_study": "_solve_transformer_axisymmetric_thermal",
    }
    run = solver.run_l3_em_thermal_fem
    state_name = "network_pandapower"
    key = "l3_em_thermal_fem"
  real = report["checks"][key]
  state = report["checks"][state_name]
  if (
    real["status"] != "pass"
    or not real["mesh_converged"]
    or canonical_digest(study) != report["source_digests"]["study"]
  ):
    raise ValueError("No independent positive baseline for this decision audit")

  def replay(change):
    rows = {k: deepcopy(real[k]) for k in names}
    change(rows)
    with ExitStack() as stack:
      for name, fn in names.items():
        stack.enter_context(patch.object(solver, fn, side_effect=rows[name]))
      return run(study, deepcopy(state))

  cases = {}

  def record(case, change, expected):
    try:
      value = replay(change)
    except (IndexError, KeyError, ValueError, TypeError) as error:
      value = {"status": "error", "reason": type(error).__name__}
    cases[case] = {
      "status": value["status"],
      "reason": value.get("reason"),
      "expected": expected,
      "matches": value["status"] == expected,
    }

  record("unaltered", lambda r: None, "pass")
  for name in names:
    for key0 in real[name][0]["relative_residuals"]:

      def drop(rows):
        rows[name][1]["relative_residuals"].pop(key0)

      record(f"{name}/{key0}/missing", drop, "indeterminate")
      for label, bad in (("negative", -1e-9), ("nonfinite", float("nan")), ("over-limit", 2e-7)):

        def set_error(rows):
          rows[name][1]["relative_residuals"][key0] = bad

        record(f"{name}/{key0}/{label}", set_error, "indeterminate")
  if part == "busbar":
    record("picard-gap", lambda rows: rows["mesh_study"][1]["picard_delta_history"].clear(), "indeterminate")
  else:
    record("heat-drift", lambda rows: rows["mesh_study"][1].update(heat_out_w=1100.0), "indeterminate")
  return {
    "schema_version": 1,
    "scope": "synthetic evidence defects after project-local three-grid solve",
    "engineering_release": False,
    "project": project.name,
    "input_digest": report["input_digest"],
    "lock": file_digest(project / "texsys.lock"),
    "driver": file_digest(Path(__file__)),
    "solver": file_digest(Path(solver.__file__)),
    "positive": real,
    "upstream_digest": canonical_digest(state),
    "cases": cases,
    "status": "pass" if all(v["matches"] for v in cases.values()) else "fail",
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("part", choices=PROJECTS)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  if args.output.exists():
    parser.error("output exists")
  result = audit(args.part)
  write_json(args.output, result)
  print(
    json.dumps(
      {
        "status": result["status"],
        "cases": len(result["cases"]),
        "false_passes": [k for k, v in result["cases"].items() if v["status"] == "pass" and not v["matches"]],
      }
    )
  )
  sys.exit(0 if result["status"] == "pass" else 1)
