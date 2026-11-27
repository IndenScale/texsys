"""Tests for 5D AIDC valuation trends, zero-code enterprise overlays, and IFC4/DXF/tabular importers."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import ezdxf
import ifcopenshell
import pytest

ROOT = Path(__file__).resolve().parents[1]
DOMAIN_RC_SRC = ROOT / "packages" / "domain-rc" / "src"

from texsys.overlays import OverlayError, load_overlay_bundle  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolate_domain_modules():
  before_mods = set(sys.modules)
  added_path = False
  if str(DOMAIN_RC_SRC) not in sys.path:
    sys.path.insert(0, str(DOMAIN_RC_SRC))
    added_path = True
  yield
  if added_path and str(DOMAIN_RC_SRC) in sys.path:
    sys.path.remove(str(DOMAIN_RC_SRC))
  for name in list(sys.modules):
    if name not in before_mods and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def test_5d_valuation_monotonic_physical_and_climate_behavior():
  from texsys_datacenter.valuation_aidc import evaluate_aidc_5d_valuation
  base = {
    "it_power_kw": 4000.0,
    "liquid_cooling_fraction": 0.90,
    "total_racks": 40,
    "liquid_racks": 36,
    "air_racks": 4,
    "tcs_supply_c": 32.0,
    "fws_supply_c": 22.0,
    "tcs_dp_kpa": 95.0,
    "busway_vdrop_pct": 1.1,
    "floor_load_kpa": 11.5,
    "copper_links": 1000,
    "optical_links": 0,
    "max_single_fault_blast_racks": 4,
  }
  good_cold = evaluate_aidc_5d_valuation(base, hard_gate=True, climate_profile="cold-dry")
  hot_humid = evaluate_aidc_5d_valuation(base, hard_gate=True, climate_profile="hot-humid")
  assert good_cold["dimensions"]["annual_energy_water"]["raw_metrics"]["free_cooling_hours"] > hot_humid["dimensions"]["annual_energy_water"]["raw_metrics"]["free_cooling_hours"]
  assert good_cold["dimensions"]["annual_energy_water"]["raw_metrics"]["annual_pue"] < hot_humid["dimensions"]["annual_energy_water"]["raw_metrics"]["annual_pue"]

  # Copper -> optical cliff penalizes ai_goodput
  optical_heavy = evaluate_aidc_5d_valuation({**base, "copper_links": 100, "optical_links": 900}, hard_gate=True)
  assert optical_heavy["dimensions"]["ai_goodput"]["score_100"] < good_cold["dimensions"]["ai_goodput"]["score_100"]

  # High blast radius penalizes reliability_blast_radius
  huge_blast = evaluate_aidc_5d_valuation({**base, "max_single_fault_blast_racks": 36}, hard_gate=True)
  assert huge_blast["dimensions"]["reliability_blast_radius"]["score_100"] < good_cold["dimensions"]["reliability_blast_radius"]["score_100"]

  # Brittle edge design (tcs_dp_kpa=178.5 vs 180 limit) fails perturbation robustness
  brittle = evaluate_aidc_5d_valuation({**base, "tcs_dp_kpa": 178.5}, hard_gate=True)
  assert brittle["dimensions"]["robustness_upgradeability"]["raw_metrics"]["robust_pass_rate"] < good_cold["dimensions"]["robustness_upgradeability"]["raw_metrics"]["robust_pass_rate"]

  # Lexicographic hard gate forces total_score_100 == 0.0 on failure while preserving diagnostic_score_100
  failed = evaluate_aidc_5d_valuation(base, hard_gate=False)
  assert failed["total_score_100"] == 0.0
  assert failed["diagnostic_score_100"] > 50.0


def test_zero_code_enterprise_overlays_and_weight_switching(tmp_path: Path):
  from texsys_datacenter.valuation_aidc import AIDC_WEIGHT_PROFILES, DEFAULT_AIDC_COST_QUOTA
  # Write custom rule profile (tightening max_tcs_supply_c from 40 -> 36 C)
  rp_path = tmp_path / "enterprise_rules.json"
  rp_path.write_text(json.dumps({
    "schema_version": 1,
    "thresholds": {"max_tcs_supply_c": 36.0},
    "waivers": [{"rule_id": "AIDC-PUE-TARGET", "approver": "ChiefEngineer", "reason": "Phase-1 test waiver"}],
  }), encoding="utf-8")

  # Write custom cost quota in USD
  cq_path = tmp_path / "enterprise_cost.json"
  cq_path.write_text(json.dumps({
    "schema_version": 1,
    "currency": "USD",
    "electricity_price_per_kwh": 0.11,
    "unit_prices": {"liquid_rack_base": 65000.0},
  }), encoding="utf-8")

  base_rules = {"max_tcs_supply_c": {"value": 40.0, "direction": "max", "severity": "MANDATORY", "clause": "GB 50174"}}
  bundle = load_overlay_bundle(
    base_rules=base_rules,
    base_cost_quota=DEFAULT_AIDC_COST_QUOTA,
    preset_weight_profiles=AIDC_WEIGHT_PROFILES,
    rule_profile_path=rp_path,
    cost_quota_path=cq_path,
    weights_spec="time-to-token-first",
  )
  assert bundle.rule_thresholds["max_tcs_supply_c"]["value"] == 36.0
  assert bundle.cost_quota["currency"] == "USD"
  assert bundle.cost_quota["unit_prices"]["liquid_rack_base"] == 65000.0
  assert bundle.weight_profile_name == "time-to-token-first"

  # Reject invalid waiver missing approver
  bad_rp = tmp_path / "bad_rules.json"
  bad_rp.write_text(json.dumps({
    "schema_version": 1,
    "waivers": [{"rule_id": "X", "approver": "", "reason": "none"}],
  }), encoding="utf-8")
  with pytest.raises(OverlayError):
    load_overlay_bundle(base_rules=base_rules, rule_profile_path=bad_rp)


def test_declarative_ifc4_dxf_and_tabular_importers(tmp_path: Path):
  from texsys_datacenter.ingest import (
    ingest_dxf_to_design_ir,
    ingest_ifc_to_design_ir,
    ingest_tabular_inventory,
  )
  # 1. Synthetic IFC4 model via ifcopenshell
  ifc_path = tmp_path / "synthetic_hall.ifc"
  ifc = ifcopenshell.file(schema="IFC4")
  origin = ifc.createIfcCartesianPoint((0.0, 0.0, 0.0))
  z_dir = ifc.createIfcDirection((0.0, 0.0, 1.0))
  x_dir = ifc.createIfcDirection((1.0, 0.0, 0.0))
  ctx = ifc.createIfcGeometricRepresentationContext(
    None, "Model", 3, 1e-5, ifc.createIfcAxis2Placement3D(origin, z_dir, x_dir), None
  )
  col_pt = ifc.createIfcCartesianPoint((6.0, 4.0, 0.0))
  col_pl = ifc.createIfcLocalPlacement(None, ifc.createIfcAxis2Placement3D(col_pt, z_dir, x_dir))
  rect = ifc.createIfcRectangleProfileDef("AREA", None, ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint((0.0, 0.0)), None), 0.6, 0.6)
  solid = ifc.createIfcExtrudedAreaSolid(rect, ifc.createIfcAxis2Placement3D(origin, z_dir, x_dir), z_dir, 4.5)
  rep = ifc.createIfcProductDefinitionShape(None, None, [ifc.createIfcShapeRepresentation(ctx, "Body", "SweptSolid", [solid])])
  ifc.createIfcColumn(ifcopenshell.guid.new(), None, "COL-IFC-1", None, None, col_pl, rep, None)

  rk_pt = ifc.createIfcCartesianPoint((2.0, 1.5, 0.0))
  rk_pl = ifc.createIfcLocalPlacement(None, ifc.createIfcAxis2Placement3D(rk_pt, z_dir, x_dir))
  ifc.createIfcElectricDistributionBoard(ifcopenshell.guid.new(), None, "RACK-IFC-01", None, None, rk_pl, None, None)

  pipe_pt = ifc.createIfcCartesianPoint((3.0, 2.0, 0.0))
  pipe_pl = ifc.createIfcLocalPlacement(None, ifc.createIfcAxis2Placement3D(pipe_pt, z_dir, x_dir))
  ifc.createIfcPipeSegment(ifcopenshell.guid.new(), None, "PIPE-IFC-01", None, None, pipe_pl, None, None)
  ifc.write(str(ifc_path))

  ir_ifc = ingest_ifc_to_design_ir(ifc_path)
  assert len(ir_ifc["obstacles"]) == 1 and ir_ifc["obstacles"][0]["ifc_global_id"]
  assert len(ir_ifc["placements"]) == 1 and ir_ifc["placements"][0]["category"] == "rack"
  assert len(ir_ifc["pipe_segments_3d"]) == 1

  # 2. Synthetic DXF drawing via ezdxf
  dxf_path = tmp_path / "synthetic_hall.dxf"
  doc = ezdxf.new("R2010")
  msp = doc.modelspace()
  doc.layers.add("COLUMNS")
  doc.layers.add("RACKS")
  doc.layers.add("TCS_PIPING")
  msp.add_lwpolyline([(6.0, 4.0), (6.6, 4.0), (6.6, 4.6), (6.0, 4.6)], close=True, dxfattribs={"layer": "COLUMNS"})
  msp.add_lwpolyline([(2.0, 1.5), (2.6, 1.5), (2.6, 2.7), (2.0, 2.7)], close=True, dxfattribs={"layer": "RACKS"})
  msp.add_line((2.0, 2.0, 3.2), (10.0, 2.0, 3.2), dxfattribs={"layer": "TCS_PIPING"})
  doc.saveas(dxf_path)

  ir_dxf = ingest_dxf_to_design_ir(dxf_path)
  assert len(ir_dxf["obstacles"]) == 1 and ir_dxf["obstacles"][0]["dxf_handle"]
  assert len(ir_dxf["placements"]) == 1 and ir_dxf["placements"][0]["dxf_handle"]
  assert len(ir_dxf["pipe_segments_3d"]) == 1

  # 3. Synthetic CSV inventory
  csv_path = tmp_path / "racks.csv"
  csv_path.write_text("rack_name,kw,liq_ratio\nRK-01,120,0.9\nRK-02,135,0.92\n", encoding="utf-8")
  ir_tab = ingest_tabular_inventory(csv_path, {"columns": {"id": "rack_name", "power_kw": "kw", "liquid_cooling_fraction": "liq_ratio"}})
  assert len(ir_tab["racks"]) == 2
  assert ir_tab["total_it_kw"] == 255.0
