"""Tests for public vendor-datasheet calibrated AIDC PDK families (full 10-cell MV-to-GPU & Chiller-to-Rack chain)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from texsys.formal import check_project
from texsys.pdk import PdkError, load_pdk_module


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "packages" / "aidc-vendor-pdk"
MODULES_ROOT = PACKAGE_ROOT / "src" / "library" / "modules"


def _list_vendor_modules() -> tuple[str, ...]:
  return tuple(
    sorted(
      entry.name
      for entry in MODULES_ROOT.iterdir()
      if entry.is_dir() and (entry / "module.toml").is_file()
    )
  )


def _load_vendor_module(slug: str):
  return load_pdk_module(MODULES_ROOT / slug)


def test_vendor_pdk_catalog_loads_all_26_multi_view_modules():
  slugs = _list_vendor_modules()
  assert slugs == (
    "bac-fxv-1218-cooling-tower",
    "carrier-30xv-500t-air-chiller",
    "cat-3516e-3000kw-genset",
    "cummins-c2750d5-genset",
    "grundfos-nk150-250-pump",
    "nvidia-gb200-nvl72-rack",
    "nvidia-gb300-dual-su-pod",
    "nvidia-gb300-nvl72-rack",
    "nvidia-quantum-x800-q3450-switch",
    "nvidia-sn2201-oob-switch",
    "nvidia-sn5600-switch",
    "nvidia-sn5610-switch",
    "nvidia-sn6800-cpo-switch",
    "nvidia-vera-rubin-nvl72-rack",
    "schneider-canalis-ktc1600-busway",
    "schneider-galaxy-vl-500kw-ups",
    "schneider-trihal-2500kva-transformer",
    "solar-smt130-mobile-turbine",
    "supermicro-48u-dlc2-rack",
    "supermicro-4u-hgx-b200-dlc",
    "supermicro-4u-hgx-h100-dlc",
    "supermicro-4u-hgx-h200-dlc",
    "tesla-megapack-2xl-bess",
    "vertiv-liebert-cw-300kw-crah",
    "vertiv-liebert-xdu1350-cdu",
    "york-yz-600rt-chiller",
  )

  for slug in slugs:
    mod = _load_vendor_module(slug)
    assert mod.views["lef"] is True
    assert mod.views["symbol"] is True
    assert mod.views["liberty"] is True
    assert mod.views["behavior"] is True
    assert mod.liberty is not None
    assert mod.liberty.state == "calibrated-reference"
    assert mod.specification is not None
    assert mod.specification["state"] == "calibrated-reference"


def test_nvidia_gb300_nvl72_liberty_points_and_out_of_envelope_rejection():
  rack = _load_vendor_module("nvidia-gb300-nvl72-rack")
  assert rack.liberty is not None

  ev_35 = rack.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 35.0})
  assert ev_35.status == "calibrated-reference"
  assert math.isclose(ev_35.value("required_flow_lpm"), 89.0, rel_tol=1e-6)
  assert math.isclose(ev_35.value("rack_dp_kpa"), 33.78, rel_tol=1e-6)
  assert math.isclose(ev_35.value("total_power_kw"), 142.0, rel_tol=1e-6)
  assert math.isclose(ev_35.value("liquid_heat_kw"), 127.8, rel_tol=1e-6)
  assert math.isclose(ev_35.value("air_heat_kw"), 14.2, rel_tol=1e-6)

  ev_45 = rack.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 45.0})
  assert math.isclose(ev_45.value("required_flow_lpm"), 177.0, rel_tol=1e-6)
  assert math.isclose(ev_45.value("rack_dp_kpa"), 126.86, rel_tol=1e-6)

  for bad_temp in (20.0, 48.0):
    oor = rack.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": bad_temp})
    assert oor.status == "indeterminate"
    assert "tcs_supply_c" in oor.out_of_range_axes
    with pytest.raises(PdkError):
      oor.value("required_flow_lpm")


def test_nvidia_switches_and_vertiv_xdu1350_liberty_curves():
  sn5610 = _load_vendor_module("nvidia-sn5610-switch")
  assert sn5610.liberty is not None
  passive = sn5610.liberty.evaluate({"active_port_fraction": 1.0, "optical_transceiver_ratio": 0.0})
  optical = sn5610.liberty.evaluate({"active_port_fraction": 1.0, "optical_transceiver_ratio": 1.0})
  assert math.isclose(passive.value("chassis_power_kw"), 0.92, rel_tol=1e-6)
  assert math.isclose(optical.value("chassis_power_kw"), 1.944, rel_tol=1e-6)
  assert optical.value("chassis_power_kw") > passive.value("chassis_power_kw") + 1.0

  sn2201 = _load_vendor_module("nvidia-sn2201-oob-switch")
  assert sn2201.liberty is not None
  oob = sn2201.liberty.evaluate({"active_port_fraction": 0.75})
  assert 0.090 <= oob.value("chassis_power_kw") <= 0.100

  cdu = _load_vendor_module("vertiv-liebert-xdu1350-cdu")
  assert cdu.liberty is not None
  nom = cdu.liberty.evaluate({"load_fraction": 1.0, "fws_supply_c": 26.0})
  assert nom.status == "calibrated-reference"
  assert math.isclose(nom.value("max_cooling_kw"), 1368.0, rel_tol=1e-6)
  assert math.isclose(nom.value("approach_k"), 4.0, rel_tol=1e-6)
  assert math.isclose(nom.value("pump_power_kw"), 13.7, rel_tol=1e-6)
  assert math.isclose(nom.value("max_ext_dp_kpa"), 244.0, rel_tol=1e-6)
  assert cdu.liberty.evaluate({"load_fraction": 1.0, "fws_supply_c": 40.0}).status == "indeterminate"


def test_infrastructure_chain_chiller_ups_transformer_busway_genset_liberties():
  # 1. YORK YZ 600 RT Magnetic Bearing Chiller
  chiller = _load_vendor_module("york-yz-600rt-chiller")
  assert chiller.liberty is not None
  ch_part = chiller.liberty.evaluate({"load_fraction": 0.5, "wet_bulb_c": 20.0, "chw_supply_c": 14.0})
  assert ch_part.status == "calibrated-reference"
  assert math.isclose(ch_part.value("cop"), 9.8, rel_tol=1e-6)
  assert chiller.liberty.evaluate({"load_fraction": 0.1, "wet_bulb_c": 20.0, "chw_supply_c": 14.0}).status == "indeterminate"

  # 2. Schneider Electric Galaxy VL 500 kW Modular UPS (ENERGY STAR certified)
  ups = _load_vendor_module("schneider-galaxy-vl-500kw-ups")
  assert ups.liberty is not None
  ups_75 = ups.liberty.evaluate({"load_fraction": 0.75})
  assert math.isclose(ups_75.value("efficiency"), 0.972, rel_tol=1e-6)
  assert math.isclose(ups_75.value("econversion_efficiency"), 0.994, rel_tol=1e-6)

  # 3. Schneider Electric Trihal 2500 kVA Tier 2 Transformer (exact IEC 60076-11 P0=2.79 kW, Pk=19.0 kW)
  tx = _load_vendor_module("schneider-trihal-2500kva-transformer")
  assert tx.liberty is not None
  tx_100 = tx.liberty.evaluate({"load_fraction": 1.0, "power_factor": 0.95})
  assert math.isclose(tx_100.value("total_loss_kw"), 21.79, rel_tol=1e-6)
  assert math.isclose(tx_100.value("efficiency"), 0.99091, rel_tol=1e-4)
  assert tx.liberty.evaluate({"load_fraction": 1.0, "power_factor": 0.70}).status == "indeterminate"

  # 4. Schneider Electric Canalis KTC 1600A Copper Busway (R1=0.029, X1=0.015 mOhm/m)
  bus = _load_vendor_module("schneider-canalis-ktc1600-busway")
  assert bus.liberty is not None
  bus_1600 = bus.liberty.evaluate({"current_a": 1600.0, "power_factor": 0.95})
  assert math.isclose(bus_1600.value("power_loss_w_per_m"), 222.72, rel_tol=1e-5)
  assert math.isclose(bus_1600.value("voltage_drop_v_per_m"), 0.08933, rel_tol=1e-4)
  assert bus.liberty.evaluate({"current_a": 2000.0, "power_factor": 0.95}).status == "indeterminate"

  # 5. Cummins C2750 D5 Standby Genset (2200 kW, 163/284/404/524 L/h)
  gen = _load_vendor_module("cummins-c2750d5-genset")
  assert gen.liberty is not None
  gen_100 = gen.liberty.evaluate({"load_fraction": 1.0})
  assert math.isclose(gen_100.value("fuel_rate_lph"), 524.0, rel_tol=1e-6)
  assert math.isclose(gen_100.value("electric_output_kw"), 2200.0, rel_tol=1e-6)
  # Wet-stacking guard below 25% load
  assert gen.liberty.evaluate({"load_fraction": 0.15}).status == "indeterminate"

  # 6. BAC FXV-1218 Closed-Circuit Cooling Tower (cube affinity law & 1400 kW @ 26 C WB)
  tower = _load_vendor_module("bac-fxv-1218-cooling-tower")
  assert tower.liberty is not None
  tw_nom = tower.liberty.evaluate({"fan_speed_fraction": 1.0, "wet_bulb_c": 26.0})
  assert math.isclose(tw_nom.value("heat_rejection_kw"), 1400.0, rel_tol=1e-6)
  assert math.isclose(tw_nom.value("fan_power_kw"), 22.4, rel_tol=1e-6)
  tw_half = tower.liberty.evaluate({"fan_speed_fraction": 0.5, "wet_bulb_c": 26.0})
  assert math.isclose(tw_half.value("fan_power_kw"), 2.8, rel_tol=1e-6)
  assert tower.liberty.evaluate({"fan_speed_fraction": 0.1, "wet_bulb_c": 26.0}).status == "indeterminate"

  # 7. Grundfos NK 150-250/242 VFD Centrifugal Pump (350 m3/h @ 15.0 m BEP, 82.5%)
  pump = _load_vendor_module("grundfos-nk150-250-pump")
  assert pump.liberty is not None
  p_bep = pump.liberty.evaluate({"flow_m3_h": 350.0, "speed_fraction": 1.0})
  assert math.isclose(p_bep.value("head_m"), 15.0, rel_tol=1e-6)
  assert math.isclose(p_bep.value("hydraulic_efficiency"), 0.825, rel_tol=1e-6)
  assert pump.liberty.evaluate({"flow_m3_h": 500.0, "speed_fraction": 1.0}).status == "indeterminate"


def test_vendor_pdk_package_and_gb300_factory_example_pass_formal_check():
  pkg_check = check_project(PACKAGE_ROOT)
  assert pkg_check.status == "pass", [d.message for d in pkg_check.diagnostics]

  # Run locked example check in a fresh process per ADR-0025 locked-source isolation.
  example_root = ROOT / "examples" / "nvidia-gb300-ai-factory"
  proc = subprocess.run(
    [sys.executable, "-m", "texsys", "check", "-p", str(example_root)],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0, proc.stdout + proc.stderr
  assert "Status: pass" in proc.stdout


def test_dual_loop_synthesis_consumes_all_4_vendor_pdk_roles_and_enforces_envelope(tmp_path: Path):
  intent_path = ROOT / "examples" / "nvidia-gb300-ai-factory" / "src" / "aidc.intent.json"
  out_dir = tmp_path / "sysda-pass"
  proc = subprocess.run(
    [
      sys.executable, "-m", "texsys", "sysda", "synthesize",
      str(intent_path), "--output", str(out_dir), "--top-k", "6",
    ],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert proc.returncode == 0, proc.stdout + proc.stderr
  report = json.loads((out_dir / "dual-loop-report.json").read_text(encoding="utf-8"))
  assert report["status"] == "pass"
  assert report["pdk_models"]["rack"]["model"] == "nvidia-gb300-nvl72-142kw-rack"
  assert report["pdk_models"]["cdu"]["model"] == "vertiv-liebert-xdu1350-n-plus-1"
  assert report["pdk_models"]["chiller"]["model"] == "york-yz-600rt-r1233zd-maglev"
  assert report["pdk_models"]["ups"]["model"] == "schneider-galaxy-vl-500kw"
  assert report["slow_loop"]["rejected_by_slow_loop_count"] >= 1
  assert report["recommended"] is not None
  assert report["recommended"]["ppa"]["pue"] <= 1.24
  assert (out_dir / "recommended-routing.json").is_file()
  usda_text = (out_dir / "recommended-layout.usda").read_text(encoding="utf-8")
  assert "StructuralObstacles" in usda_text
  assert "RoutedNetworks" in usda_text
  routing_payload = json.loads((out_dir / "recommended-routing.json").read_text(encoding="utf-8"))
  assert len(routing_payload["routes"]) >= 6

  # Pushing TCS supply setpoint above NVIDIA GB300's 45 degC envelope must yield indeterminate (exit 3)
  raw = json.loads(intent_path.read_text(encoding="utf-8"))
  raw["thermal"]["tcs_supply_setpoint_c"] = 48.0
  raw["thermal"]["max_tcs_supply_c"] = 52.0
  from texsys.dependencies import lock_project
  manifest = (intent_path.parent.parent / "texsys.toml").read_text()
  (tmp_path / "texsys.toml").write_text(manifest.replace("../../packages/", f"{ROOT}/packages/"))
  lock_project(tmp_path)
  bad_intent = tmp_path / "bad.intent.json"
  bad_intent.write_text(json.dumps(raw), encoding="utf-8")
  bad_out = tmp_path / "sysda-oor"
  bad_proc = subprocess.run(
    [
      sys.executable, "-m", "texsys", "sysda", "synthesize",
      str(bad_intent), "--output", str(bad_out), "--top-k", "2",
    ],
    cwd=ROOT,
    capture_output=True,
    text=True,
    check=False,
  )
  assert bad_proc.returncode == 3, bad_proc.stdout + bad_proc.stderr
  bad_report = json.loads((bad_out / "dual-loop-report.json").read_text(encoding="utf-8"))
  assert bad_report["status"] == "indeterminate"
  assert bad_report["fast_loop"]["indeterminate_count"] == bad_report["fast_loop"]["evaluated_count"]


def test_nextgen_vera_rubin_sn6800_cpo_and_quantum_x800_modules():
  import xml.etree.ElementTree as ET

  for svg in (ROOT / "packages/aidc-vendor-pdk/src/library/modules").glob("*/assets/symbol.svg"):
    ET.fromstring(svg.read_text(encoding="utf-8"))

  vr = _load_vendor_module("nvidia-vera-rubin-nvl72-rack")
  assert vr.specification is not None
  assert vr.specification["model_number"] == "DGX-VR200-NVL72"
  assert vr.specification["architecture_revision"] == "vera-rubin-nvl72-2026"
  assert vr.specification["properties"]["internal_dc_bus_v"] == 54.0
  assert vr.specification["ocp_compliance_profile"] == "OCP-ORv3-HPR-54V"
  assert {"ac_in_a", "ac_in_b"} <= set(vr.specification["interfaces"])
  ev = vr.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 45.0})
  assert ev.status == "calibrated-reference"
  assert math.isclose(ev.value("total_power_kw"), 220.0, rel_tol=1e-6)
  assert vr.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 48.0}).status == "indeterminate"

  sn6800 = _load_vendor_module("nvidia-sn6800-cpo-switch")
  assert sn6800.specification["model_number"] == "SN6800-LD"
  assert sn6800.specification["properties"]["ports_800g"] == 512
  assert sn6800.specification["properties"]["optical_connector_type"] == "MMC-16"
  assert sn6800.specification["properties"]["els_modules"] == 64
  assert sn6800.liberty.evaluate({"active_port_fraction": 1.0, "tcs_supply_c": 35.0}).value("chassis_power_kw") > 6.0

  qx = _load_vendor_module("nvidia-quantum-x800-q3450-switch")
  assert qx.specification["model_number"] == "Q3450-LD"
  assert qx.specification["properties"]["protocol_family"] == "infiniband-xdr"
  assert qx.specification["properties"]["ports_800g"] == 144
  assert qx.specification["envelope_m"] == [0.438, 0.84, 0.175]
  assert qx.specification["mass_kg"] == 57.2


def test_colossus_equipment_pdk_liberties_and_zero_clash_geometry():
  from texsys.studio.scene import ScenePreview

  preview = ScenePreview(PACKAGE_ROOT, "build")
  colossus_slugs = (
    "solar-smt130-mobile-turbine",
    "cat-3516e-3000kw-genset",
    "tesla-megapack-2xl-bess",
    "supermicro-4u-hgx-h100-dlc",
    "supermicro-4u-hgx-h200-dlc",
    "supermicro-4u-hgx-b200-dlc",
    "supermicro-48u-dlc2-rack",
    "nvidia-gb200-nvl72-rack",
    "nvidia-sn5600-switch",
    "carrier-30xv-500t-air-chiller",
    "vertiv-liebert-cw-300kw-crah",
  )
  for slug in colossus_slugs:
    payload = preview.read_file(f"src/library/modules/{slug}/assets/geometry.usda", geometry_only=True)
    assert len(payload.get("objects") or []) >= 10, slug

  smt = _load_vendor_module("solar-smt130-mobile-turbine")
  assert math.isclose(smt.liberty.evaluate({"load_fraction": 1.0}).value("electric_output_kw"), 16500.0, rel_tol=1e-6)
  assert smt.liberty.evaluate({"load_fraction": 0.2}).status == "indeterminate"

  cat = _load_vendor_module("cat-3516e-3000kw-genset")
  assert math.isclose(cat.liberty.evaluate({"load_fraction": 1.0}).value("electric_output_kw"), 3000.0, rel_tol=1e-6)
  assert math.isclose(cat.liberty.evaluate({"load_fraction": 1.0}).value("fuel_rate_lph"), 785.0, rel_tol=1e-6)

  bess = _load_vendor_module("tesla-megapack-2xl-bess")
  ev_bess = bess.liberty.evaluate({"c_rate": 0.5, "ambient_c": 25.0})
  assert math.isclose(ev_bess.value("discharge_power_kw"), 1927.0, rel_tol=1e-6)
  assert math.isclose(ev_bess.value("round_trip_eff"), 0.92, rel_tol=1e-6)
  assert bess.liberty.evaluate({"c_rate": 0.5, "ambient_c": 52.0}).status == "indeterminate"

  sm_b200 = _load_vendor_module("supermicro-4u-hgx-b200-dlc")
  assert sm_b200.specification["envelope_m"] == [0.449, 0.895, 0.174]
  assert math.isclose(sm_b200.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 45.0}).value("total_power_kw"), 14.2, rel_tol=1e-6)
  assert _load_vendor_module("supermicro-4u-hgx-h100-dlc").liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 45.0}).status == "indeterminate"
  assert _load_vendor_module("supermicro-4u-hgx-h200-dlc").liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 45.0}).status == "calibrated-reference"

  sm_rack = _load_vendor_module("supermicro-48u-dlc2-rack")
  assert sm_rack.specification["properties"]["nodes_4u"] == 8
  assert math.isclose(sm_rack.liberty.evaluate({"load_fraction": 1.0, "fws_supply_c": 25.0}).value("total_power_kw"), 125.0, rel_tol=1e-6)

  gb200 = _load_vendor_module("nvidia-gb200-nvl72-rack")
  assert math.isclose(gb200.liberty.evaluate({"load_fraction": 1.0, "tcs_supply_c": 25.0}).value("total_power_kw"), 120.0, rel_tol=1e-6)

  sn5600 = _load_vendor_module("nvidia-sn5600-switch")
  assert math.isclose(sn5600.liberty.evaluate({"active_port_fraction": 1.0, "optical_transceiver_ratio": 0.0}).value("chassis_power_kw"), 0.94, rel_tol=1e-6)

  c30xv = _load_vendor_module("carrier-30xv-500t-air-chiller")
  assert math.isclose(c30xv.liberty.evaluate({"load_fraction": 1.0, "ambient_dry_bulb_c": 35.0}).value("cooling_capacity_kw"), 1760.0, rel_tol=1e-6)
  assert c30xv.liberty.evaluate({"load_fraction": 1.0, "ambient_dry_bulb_c": 50.0}).status == "indeterminate"

  crah = _load_vendor_module("vertiv-liebert-cw-300kw-crah")
  assert math.isclose(crah.liberty.evaluate({"load_fraction": 1.0, "chw_supply_c": 14.0}).value("sensible_cooling_kw"), 300.0, rel_tol=1e-6)
  assert crah.liberty.evaluate({"load_fraction": 1.0, "chw_supply_c": 22.0}).status == "indeterminate"
