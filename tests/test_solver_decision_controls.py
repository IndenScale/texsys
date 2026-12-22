"""证据对照只检验准入逻辑。正例以各自项目的实际求解为准。"""

import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from texsys.evidence import file_digest, invalid_mesh_field

ROOT = Path(__file__).resolve().parents[1]


def audit(tmp_path, name, *args):
  output = tmp_path / "audit.json"
  result = subprocess.run(
    [sys.executable, "-B", str(ROOT / "tools" / name), *args, "--output", str(output)],
    capture_output=True,
    text=True,
    timeout=420,
    check=False,
  )
  assert result.returncode == 0, (result.stdout, result.stderr)
  data = json.loads(output.read_text())
  assert data["driver"] == file_digest(ROOT / "tools" / name)
  assert data["status"] == "pass" and data["engineering_release"] is False
  assert all(v["matches"] for v in data["cases"].values())
  return data


@pytest.mark.integration
def test_steady_airflow_does_not_use_maximum_and_net_flux_alone(tmp_path):
  result = audit(tmp_path, "audit_airflow_decisions.py")
  cases = result["cases"]
  assert result["heat_w"] == 40000 and result["scope"] == "synthetic-observations-only"
  assert cases["consistent"]["actual"] == "pass"
  assert cases["hot-inlet"]["actual"] == "fail" and cases["hot-inlet"]["rules"] == ["THM-L3-CFD-HOTSPOT-001"]
  assert cases["relocated-peak"]["max_delta_k"] == 2
  assert cases["mixed-direction"]["reason"] == "airflow-return-backflow-without-inflow-temperature"
  assert all(cases[k]["actual"] == "indeterminate" for k in cases if k not in {"consistent", "hot-inlet"})
  for case, reason in [
    ("missing-phi", "missing-phi"),
    ("wrong-face-count", "wrong-field-count"),
    ("different-mean", "signed-face-temperature-mismatch"),
    ("changed-source", "changed-solver-deck"),
    ("shifted-channel", "missing-or-shifted-probe-locations"),
  ]:
    assert cases[case]["diagnostic"] == reason
  assert all(v["observed_grids"] == 3 for v in cases.values())


@pytest.mark.parametrize(("part", "count"), [("plate", 14), ("busbar", 30)])
@pytest.mark.integration
def test_real_fem_and_individual_evidence_defects(tmp_path, part, count):
  result = audit(tmp_path, "audit_fem_decisions.py", part)
  cases = result["cases"]
  assert len(cases) == count and cases["unaltered"]["status"] == "pass"
  assert all(v["status"] == "indeterminate" for k, v in cases.items() if k != "unaltered")
  positive = result["positive"]
  assert positive["status"] == "pass" and positive["mesh_converged"]
  assert positive["input_digest"] == result["input_digest"] and positive["solver_version"]
  assert result["lock"] == file_digest(ROOT / "examples" / result["project"] / "texsys.lock")
  assert len(positive["mesh_study"]) == 3
  if part == "busbar":
    assert cases["picard-gap"]["reason"] == "invalid-power-mesh-evidence"
    for trial in positive["transformer_mesh_study"]:
      assert math.isclose(trial["heat_in_w"], trial["heat_out_w"], rel_tol=1e-7)
  else:
    assert cases["heat-drift"]["reason"] == "invalid-coldplate-mesh-evidence"


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), -1e-10, False, "0", None])
def test_scalar_or_residual_cannot_be_hidden_by_other_equations(bad):
  record = {"mesh_elements": 8, "relative_residuals": {"first": 1e-9, "last": bad}, "heat": 20}
  assert invalid_mesh_field(record, residuals=("first", "last"), quantities=("heat",)) == "relative_residuals.last"
  record["relative_residuals"]["last"] = 0.0
  assert invalid_mesh_field(record, residuals=("first", "last"), quantities=("heat",)) is None
  record["heat"] = float("nan")
  assert invalid_mesh_field(record, residuals=("first", "last"), quantities=("heat",)) == "heat"
