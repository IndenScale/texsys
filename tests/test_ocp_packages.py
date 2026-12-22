"""End-to-end tests for OCP PDK (ocp-pdk), OCP Standards (ocp-standards), and OCP-rebuilt libraries."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from texsys.dependencies import lock_project
from texsys.pdk import PdkError
from texsys.registry import package_details, publish_package


ROOT = Path(__file__).resolve().parents[1]
OCP_PDK_ROOT = ROOT / "packages" / "ocp-pdk"
OCP_STD_ROOT = ROOT / "packages" / "ocp-standards"


@pytest.fixture(scope="module", autouse=True)
def _isolate_ambient_domain_modules():
  before = set(sys.modules)
  yield
  for name in list(sys.modules):
    if name not in before and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def test_ocp_pdk_loads_all_12_multi_view_modules_and_rejects_out_of_range():
  from texsys_ocp_pdk import list_ocp_modules, load_ocp_module

  slugs = list_ocp_modules()
  assert slugs == (
    "ocp-busway-tap-ac",
    "ocp-cdu-inrow-1mw",
    "ocp-compute-tray-1ou-lc",
    "ocp-dcf-modular-it-pod",
    "ocp-mt-diablo-power-rack-800vdc",
    "ocp-orv3-liquid-rack-assembly",
    "ocp-uqd-bmqc-coupler",
    "ocp-uqd04-v2-coupler",
    "orv3-bbu-shelf-15kw",
    "orv3-bmqc-blind-mate-coupler",
    "orv3-busbar-48v-hpr",
    "orv3-frame-48ou",
    "orv3-hpr-frame-48ou",
    "orv3-hpr-v2-power-shelf-72kw",
    "orv3-power-shelf-33kw",
    "orv3-rack-manifold-bmqc",
  )

  for slug in slugs:
    mod = load_ocp_module(slug)
    assert mod.views["lef"] is True
    assert mod.views["symbol"] is True
    assert mod.views["liberty"] is True
    assert mod.views["behavior"] is True
    assert mod.liberty is not None
    assert mod.liberty.state == "calibrated-reference"
    assert mod.specification is not None
    assert mod.specification["state"] == "calibrated-reference"
    svg_path = OCP_PDK_ROOT / "src" / "library" / "modules" / slug / "assets" / "symbol.svg"
    ET.fromstring(svg_path.read_text(encoding="utf-8"))

  hpr_v2 = load_ocp_module("orv3-hpr-v2-power-shelf-72kw")
  assert hpr_v2.specification is not None
  assert hpr_v2.specification["envelope_m"][2] == pytest.approx(0.048)
  assert hpr_v2.specification["properties"]["installed_dc_kw"] == 72.0
  assert hpr_v2.specification["properties"]["n_plus_1_dc_kw"] == 60.0
  assert "measured_ripple_mvpp" not in hpr_v2.specification["properties"]

  rack = load_ocp_module("ocp-orv3-liquid-rack-assembly")
  ev_35 = rack.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 35.0})
  assert ev_35.status == "calibrated-reference"
  assert math.isclose(ev_35.value("total_power_kw"), 96.0, rel_tol=1e-6)
  assert math.isclose(ev_35.value("liquid_heat_kw"), 86.4, rel_tol=1e-6)
  assert math.isclose(ev_35.value("air_heat_kw"), 9.6, rel_tol=1e-6)

  oor = rack.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 52.0})
  assert oor.status == "indeterminate"
  with pytest.raises(PdkError):
    oor.value("required_flow_lpm")


def test_rebuilt_libraries_preserve_ocp_port_compatibility():
  from texsys_ocp_pdk import check_port_compatibility

  checks = [
    ("ocp-orv3-liquid-rack-assembly", ROOT / "packages/aidc-vendor-pdk/src/library/modules/nvidia-gb300-nvl72-rack", None),
    (
      "ocp-cdu-inrow-1mw",
      ROOT / "packages/aidc-vendor-pdk/src/library/modules/vertiv-liebert-xdu1350-cdu",
      {"fws_supply": "fws_supply", "fws_return": "fws_return", "tcs_supply": "tcs_supply", "tcs_return": "tcs_return", "power_a": "power_a", "power_b": "power_b"},
    ),
    (
      "ocp-busway-tap-ac",
      ROOT / "packages/aidc-vendor-pdk/src/library/modules/schneider-canalis-ktc1600-busway",
      {"in": "bus_in", "out": "bus_out", "tap_1": "tap_off_1", "tap_2": "tap_off_2"},
    ),
    (
      "ocp-cdu-inrow-1mw",
      ROOT / "packages/hvac-equipment/src/library/modules/coolant-distribution-unit",
      {"fws_supply": "facility_in", "fws_return": "facility_out", "tcs_supply": "tcs_supply", "tcs_return": "tcs_return", "power_a": "power"},
    ),
    (
      "ocp-busway-tap-ac",
      ROOT / "packages/datacenter-reference/src/library/modules/busway",
      {"in": "in", "tap_1": "tap_1", "tap_2": "tap_2", "tap_3": "tap_3", "tap_4": "tap_4"},
    ),
    (
      "orv3-power-shelf-33kw",
      ROOT / "packages/datacenter-reference/src/library/modules/rack-pdu",
      {"ac_in_a": "in"},
    ),
  ]
  for base_slug, target_dir, port_map in checks:
    res = check_port_compatibility(base_slug, target_dir, port_map=port_map)
    assert res["compatible"] is True, res


@pytest.mark.parametrize(
  "rel_path",
  [
    "packages/ocp-pdk",
    "packages/ocp-standards",
    "packages/electrical",
    "packages/hvac-equipment",
    "packages/aidc-vendor-pdk",
    "packages/datacenter-reference",
    "examples/tray-hotswap-multiphysics",
    "examples/nvidia-gb300-ai-factory",
  ],
)
def test_formal_check_passes_for_ocp_and_rebuilt_projects(rel_path: str):
  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "check", "-p", str(ROOT / rel_path)],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0, proc.stdout + proc.stderr
  assert "Status: pass" in proc.stdout


def test_ocp_standards_positive_negative_indeterminate_and_perturbation(tmp_path: Path):
  from texsys_ocp_standards import evaluate_project_ocp_compliance, load_ruleset

  rules, digest = load_ruleset()
  assert len(rules) == 26 and digest.startswith("sha256:")

  # 1. Positive: build compliance report on copied nvidia-gb300-ai-factory
  pos_proj = tmp_path / "gb300-pos"
  shutil.copytree(ROOT / "examples/nvidia-gb300-ai-factory", pos_proj, ignore=shutil.ignore_patterns("build"))
  manifest = pos_proj / "texsys.toml"
  manifest.write_text(
    manifest.read_text(encoding="utf-8").replace("../../packages/", f"{ROOT}/packages/"),
    encoding="utf-8",
  )
  lock_project(pos_proj)
  build_proc = subprocess.run(
    [sys.executable, "-m", "texsys", "build", "--target", "ocp:compliance-report", "-p", str(pos_proj)],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert build_proc.returncode == 0, build_proc.stdout + build_proc.stderr
  rep_json = pos_proj / "build/ocp/compliance-report.json"
  rep_md = pos_proj / "build/ocp/compliance-report.md"
  assert rep_json.is_file() and rep_md.is_file()
  report = json.loads(rep_json.read_text(encoding="utf-8"))
  assert report["status"] == "pass"
  assert report["counts"]["fail"] == 0
  assert report["counts"]["indeterminate"] == 0

  # 2. Negative: perturb rack width, TCS temperature, and TCS pressure drop
  intent_path = pos_proj / "src/aidc.intent.json"
  bad_intent = json.loads(intent_path.read_text(encoding="utf-8"))
  bad_intent["rack"]["width_m"] = 0.8
  bad_intent["thermal"]["max_tcs_supply_c"] = 50.0
  bad_intent["limits"]["max_tcs_dp_kpa"] = 320.0
  intent_path.write_text(json.dumps(bad_intent, indent=2), encoding="utf-8")

  neg_check = subprocess.run(
    [sys.executable, "-m", "texsys", "check", "--json", "-p", str(pos_proj)],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert neg_check.returncode != 0
  neg_diags = json.loads(neg_check.stdout)["diagnostics"]
  neg_rules = {d["rule"] for d in neg_diags}
  assert {"OCP-ORV3-MECH-001", "OCP-LC-THM-001", "OCP-LC-HYD-001"} <= neg_rules

  # 3. Indeterminate: missing thermal.tcs_supply_setpoint_c yields exit code 3
  ind_proj = tmp_path / "ocp-indeterminate"
  (ind_proj / "src").mkdir(parents=True)
  (ind_proj / "assets").mkdir()
  (ind_proj / "texsys.toml").write_text(
    (
      'schema_version = 1\n'
      '[project]\nname = "ocp-ind"\nversion = "0.1.0"\n'
      '[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n'
      '[dependencies.ocp-standards]\n'
      f'path = "{OCP_STD_ROOT}"\nversion = "0.1.0"\n'
    ),
    encoding="utf-8",
  )
  (ind_proj / "src/ocp-basis.json").write_text(
    json.dumps({
      "schema_version": 1,
      "rack": {"width_m": 0.6, "depth_m": 1.2, "mass_kg": 1500.0},
      "site": {"max_floor_load_kpa": 18.0},
      "limits": {"max_pue": 1.2, "max_tcs_dp_kpa": 180.0},
      "thermal": {"max_tcs_supply_c": 42.0},
    }),
    encoding="utf-8",
  )
  lock_project(ind_proj)
  ind_proc = subprocess.run(
    [sys.executable, "-m", "texsys", "check", "-p", str(ind_proj)],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert ind_proc.returncode == 3, ind_proc.stdout + ind_proc.stderr
  assert "Status: indeterminate" in ind_proc.stdout

  # 4. Perturbation recompute: supplying missing field turns indeterminate -> pass
  basis = json.loads((ind_proj / "src/ocp-basis.json").read_text(encoding="utf-8"))
  basis["thermal"]["tcs_supply_setpoint_c"] = 35.0
  (ind_proj / "src/ocp-basis.json").write_text(json.dumps(basis), encoding="utf-8")
  recomputed = evaluate_project_ocp_compliance(ind_proj)
  assert recomputed["status"] == "pass"


def test_ocp_packages_publish_to_static_registry(tmp_path: Path):
  registry_dir = tmp_path / "registry"
  publish_package(OCP_PDK_ROOT, registry_dir)
  publish_package(OCP_STD_ROOT, registry_dir)

  pdk_meta = package_details(registry_dir, "ocp-pdk", "0.1.0")
  std_meta = package_details(registry_dir, "ocp-standards", "0.1.0")
  assert pdk_meta["kind"] == "component"
  assert std_meta["kind"] == "capability"
  assert (registry_dir / "packages/ocp-pdk/0.1.0/artifact.texpkg").is_file()
  assert (registry_dir / "packages/ocp-standards/0.1.0/artifact.texpkg").is_file()


def test_six_domain_compliance_covers_declared_profiles():
  from texsys_ocp_standards import evaluate_project_ocp_compliance

  six_rep = evaluate_project_ocp_compliance(ROOT / "examples/aidc-6domain-signoff")
  assert six_rep["status"] == "pass", six_rep
  assert {
    "nvidia-vera-rubin-nvl72-rack",
    "orv3-hpr-v2-power-shelf-72kw",
    "ocp-mt-diablo-power-rack-800vdc",
  } <= set(six_rep["evaluated_modules"])
  covered = {f["rule_id"] for f in six_rep["findings"] if f["status"] == "pass"}
  assert {
    "OCP-HPRV2-PWR-001",
    "OCP-MTDIABLO-001",
    "OCP-MTDIABLO-002",
    "OCP-NV-EDPP-001",
    "OCP-LC-COUPLER-001",
    "OCP-LC-CHEM-001",
    "OCP-LC-FLUSH-001",
    "OCP-LC-TWOPHASE-001",
    "OCP-DCF-004",
  } <= covered
