"""用受控读数审查稳态气流判定器。只测试证据判定，禁止用于物理验证或 FMEA 覆盖率。"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.package_runtime import load_project_packages

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples/aidc-thermal-cooling"
PROBES = ((1.3, 0.6, 0.5), (1.3, 0.6, 1.2), (1.3, 0.6, 1.9), (2.8, 0.6, 1.2), (3.6, 0.6, 3.4))
CONTROLS = {
  "consistent": ("pass", None),
  "relocated-peak": ("indeterminate", "airflow-mesh-or-residual-not-converged"),
  "mixed-direction": ("indeterminate", "airflow-return-backflow-without-inflow-temperature"),
  "shifted-channel": ("indeterminate", "missing-or-invalid-flow-observations"),
  "missing-phi": ("indeterminate", "missing-or-invalid-flow-observations"),
  "different-mean": ("indeterminate", "missing-or-invalid-flow-observations"),
  "wrong-face-count": ("indeterminate", "missing-or-invalid-flow-observations"),
  "changed-source": ("indeterminate", "missing-or-invalid-flow-observations"),
  "hot-inlet": ("fail", None),
}


def values(data):
  return "\n" + str(len(data)) + "\n(\n" + "\n".join(map(str, data)) + "\n)\n"


def fixture(case, grid, control):
  # The synthetic backend fixes a 40 kW air balance to isolate admissions. No Navier-Stokes claim.
  step = 1

  def save(name, text):
    path = case / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(text)

  cells = 1584 * grid**3
  nq, nt = 28 * grid**2, 36 * grid**2
  first = 3 * cells - 556 * grid**2
  walls = 1048 * grid**2
  qw = 2.1
  ts = 293.15
  out = ts + 40000 / (1.18 * 1005 * qw)
  q = [qw / nt] * nt
  loc = list(PROBES)
  inlet = [21, 22, 23]
  if control == "hot-inlet":
    inlet = [21, 22, 28]
  option = control if grid == 3 else ""
  if option == "relocated-peak":
    inlet.reverse()
  if option == "mixed-direction":
    q[1] += q[0] + 0.1
    q[0] = -0.1
  if option == "shifted-channel":
    loc[0], loc[2] = loc[2], loc[0]
  if option == "changed-source":
    p = case / "constant/fvOptions"
    source = p.read_text()
    changed = source.replace("volumeMode      specific", "volumeMode      absolute")
    if source == changed:
      raise ValueError("missing heat-source basis")
    p.write_text(changed)
  save(
    "log.solver",
    "Time = 1\n"
    + "".join(
      f"Solving for {k}, Initial residual = 1e-6, Final residual = 1e-9, No Iterations 3\n"
      for k in ("Ux", "Uy", "Uz", "T", "p_rgh")
    )
    + "time step continuity errors : sum local = 2e-6, global = -1e-6, cumulative = 0\nEnd\n",
  )
  save("log.topoSet", f"cellZoneSet rackZone now size {240 * grid**3}\n")
  save(
    "postProcessing/probes/0/T",
    "".join(f"# Probe {i} ({x} {y} {z})\n" for i, (x, y, z) in enumerate(loc))
    + f"{step} "
    + " ".join(str(t + 273.15) for t in inlet + [35, 37])
    + "\n",
  )
  save("postProcessing/outletTemperature/0/surfaceFieldValue.dat", f"{step} {out}\n")
  save("postProcessing/outletFlow/0/surfaceFieldValue.dat", f"{step} {qw}\n")
  save(
    "constant/polyMesh/boundary",
    f"""cold_supply {{ nFaces {nq}; startFace {first}; }}
hot_return {{ nFaces {nt}; startFace {first + nq}; }}
walls {{ nFaces {walls}; startFace {first + nq + nt}; }}
""",
  )
  save("constant/polyMesh/owner", values([i % cells for i in range(first + nq + nt + walls)]))
  save(
    "1/T",
    "internalField nonuniform List<scalar>"
    + values([out + (0.1 if option == "different-mean" else 0)] * cells)
    + ";\nboundaryField { hot_return { type zeroGradient; } }\n",
  )
  if option != "missing-phi":
    if option == "wrong-face-count":
      q = q[:-1]
    save(
      "1/phi",
      "boundaryField {\n"
      + "cold_supply { type calculated; value nonuniform List<scalar>"
      + values([-qw / nq] * nq)
      + "; }\n"
      + "hot_return { type calculated; value nonuniform List<scalar>"
      + values(q)
      + "; }\n"
      + "walls { type calculated; value uniform 0; }\n}\n",
    )
  return SimpleNamespace(returncode=0)


def audit():
  load_project_packages(PROJECT)
  from texsys_hvac import airflow_cfd_openfoam as solver

  study_path = PROJECT / "src/thermal.study.json"
  study = json.loads(study_path.read_text())
  study["l3_airflow_cfd"]["iterations"] = 1
  load = study["it_load"]
  heat = round(2000 * load["total_it_kw"] * (1 - load["liquid_cooling_fraction"]) / load["rack_count"], 1)
  results = {}
  for name, (status, reason) in CONTROLS.items():
    count = 0

    def emit(command, **kwargs):
      nonlocal count
      count += 1
      directory = Path(command[command.index("-v") + 1].removesuffix(":/case"))
      return fixture(directory, count, name)

    with (
      TemporaryDirectory() as tmp,
      patch.object(solver, "openfoam_available", return_value=True),
      patch.object(solver, "subprocess", SimpleNamespace(run=emit)),
    ):
      result = solver.run_l3_airflow_cfd(study, {"bay_air_heat_w": heat}, output_dir=Path(tmp))
    hits = [v["rule"] for v in result.get("violations", [])]
    valid = (
      result["status"] == status
      and result.get("reason") == reason
      and hits == (["THM-L3-CFD-HOTSPOT-001"] if status == "fail" else [])
    )
    results[name] = {
      "actual": result["status"],
      "reason": result.get("reason"),
      "expected": status,
      "matches": valid,
      "observed_grids": count,
      "max_delta_k": result.get("last_delta_k"),
      "diagnostic": result.get("message"),
      "rules": hits,
    }
  return {
    "schema_version": 1,
    "kind": "texsys.steady-airflow-decision-controls",
    "scope": "synthetic-observations-only",
    "engineering_release": False,
    "decision_source": file_digest(Path(solver.__file__)),
    "driver": file_digest(Path(__file__)),
    "project_lock": file_digest(PROJECT / "texsys.lock"),
    "study": canonical_digest(study),
    "heat_w": heat,
    "cases": results,
    "status": "pass" if all(v["matches"] for v in results.values()) else "fail",
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  if args.output.exists():
    parser.error("output exists")
  result = audit()
  write_json(args.output, result)
  print(json.dumps({k: v["actual"] for k, v in result["cases"].items()}))
  sys.exit(0 if result["status"] == "pass" else 1)
