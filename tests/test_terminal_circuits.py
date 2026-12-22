"""Independent head, heat and perturbation checks on real generated reference inputs."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/audit_terminal_circuits.py"


@pytest.mark.integration
@pytest.mark.harbor
def test_terminal_resistance_cannot_manufacture_flow_or_ignore_geometry():
  check = runpy.run_path(str(TOOL))
  run = subprocess.run([sys.executable, "-B", str(TOOL), "--task", check["TASKS"][0]], cwd=ROOT, capture_output=True,
                       text=True, timeout=240)
  assert run.returncode == 0, run.stderr
  result = json.loads(run.stdout)
  cases = result["runs"]
  base = cases["normal"]["reference"]
  assert len(base["racks"]) == 24 and cases["normal"] == cases["restored"]
  assert cases["blocked"]["status"] == "fail"
  assert cases["missing"]["status"] == cases["shared"]["status"] == "indeterminate"
  assert all(cases["growth"]["reference"]["racks"][rid]["flow_lpm"] == row["flow_lpm"]
             and cases["growth"]["reference"]["racks"][rid]["rise_k"] == pytest.approx(row["rise_k"] * 1.2)
             for rid, row in base["racks"].items())
  assert base["pump_rise_pa"] == pytest.approx(160000, abs=0.1)
  assert base["dissipation_w"] == pytest.approx(base["pump_hydraulic_w"], abs=0.02)
  data = result["design"]
  network = data["hydraulic_network"]
  assert len(network["pipes"]) == 26
  drop = network["pipes"][2]
  q = base["racks"][drop["terminal_rack_id"]]["flow_lpm"]
  dp = check["pressure_loss"](drop, q, network["fluid"])
  assert check["pressure_loss"]({**drop, "diameter_mm": drop["diameter_mm"] / 2}, q, network["fluid"]) > 16 * dp
  with pytest.raises(ValueError, match="turbulent"):
    check["pressure_loss"](drop, 0.01, network["fluid"])
