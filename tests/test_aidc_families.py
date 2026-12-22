"""锁定单排选型、路径、静力与单向观察模型。"""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import sys

from pxr import Gf, Usd, UsdGeom
import pytest

from texsys.locked_assets import locked_package_roots
from texsys.spatial_bvh import extract_usd_primitives

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.aidc_families import assess_assembly, inventory  # noqa: E402
from tools.row_visual import write_row_visual  # noqa: E402

PROJECT = ROOT / "examples/aidc-row-study"


@pytest.fixture(scope="module")
def roots():
  return locked_package_roots(PROJECT)


@pytest.fixture
def inputs():
  return tuple(json.loads((PROJECT / "src" / file).read_text()) for file in ("derived-design.json", "assembly.json"))


def _check(report, rule, target):
  (item,) = [c for c in report["checks"] if c["rule"] == rule and c["target"] == target]
  return item


def test_inventory_declared_only_and_failed_module_is_retained(tmp_path):
  catalog = inventory(ROOT / "packages")
  manifests = list((ROOT / "packages").glob("*/src/library/modules/*/module.toml"))
  assert len(catalog["modules"]) == len(manifests) > 0
  assert catalog["summary"]["errors"] == 0
  rack = next(row for row in catalog["modules"] if row["slug"] == "nvidia-gb300-nvl72-rack")
  assert rack["evidence"]["engineering_acceptance"] == "not-assessed"
  assert {"electrical", "thermal"} <= set(rack["disciplines"])
  assert rack["curve"]["state"] == "calibrated-reference"
  assert rack["visual"]["excludes_engineering"]
  assert rack["ports"]["power_a"]["kind"] == "ac-power"
  clone = tmp_path / rack["manifest"]
  shutil.copytree(ROOT / "packages" / Path(rack["manifest"]).parent, clone.parent)
  (clone.parent / "assets/liberty.json").unlink()
  damaged = inventory(tmp_path)
  assert damaged["summary"]["modules"] == damaged["summary"]["errors"] == 1
  assert "liberty" in damaged["modules"][0]["error"]


def test_scope_power_branch_and_lock(roots, inputs):
  design, assembly = inputs
  report = assess_assembly(design, roots, assembly)
  assert report["status"] == "fail"
  assert not any(c["rule"] == "ROW-INPUT" for c in report["checks"])
  assert report["balance"]["unallocated_kw"] == 3240
  assert report["balance"]["air_kw"] == 36
  assert report["balance"]["liquid_kw"] == 324
  assert report["paths"]["dc"] == ["SST-1", "HVDC-SRC", "DC-BUS-1", "HVDC-POD1", "POD1-DC"]
  assert _check(report, "ROW-CONVERSION", "POD1-DC")["status"] == "indeterminate"
  assert report["paths"]["internal"]["complete_pairs"]
  assert {k: len(v) for k, v in report["paths"]["internal"]["paired"].items()} == {"manifold_a": 18, "manifold_b": 9}
  assert _check(report, "ROW-BRANCH-MAP", "SU1-RK01")["modeled"] == 24
  assert _check(report, "ROW-CONTINUOUS", "SU1-RK01")["margin"] == -38
  assert _check(report, "ROW-PEAK", "SU1-RK01")["margin"] == -25
  assert _check(report, "ROW-COLDPLATE", "SU1-RK01")["margin"] == -200
  assert _check(report, "ROW-FIT", "XDU-01")["margins_m"][1] == pytest.approx(-0.003)
  assert report["tim"]["ratio"] == pytest.approx((0.15 / 8.5) / (0.1 / 12))
  assert [row["pump_power_kw"] for row in report["cdu"]["conflicting_cells"]] == [14.1, 14.6]
  assert _check(report, "ROW-CDU-POINT", "XDU-01")["status"] == "pass"
  alt = report["selection"]["SU1-RK01"]["alternative"]
  assert alt["state"] == "rejected-envelope" and alt["fit_margin_m"][1] == pytest.approx(-0.13)
  assert alt["liquid_load_shift_kw"] == pytest.approx(14.4)
  assert alt["power_point"]["inputs"]["load_fraction"] == pytest.approx(0.75 + 0.25 * (180 - 169.5) / (220 - 169.5))
  assert alt["heat_balance_residual_kw"] == pytest.approx(0.0)
  assert report["selection"]["SU1-RK01"]["rack"]["power_point"]["reason"] == "power-outside-table"
  altered = dict(roots)
  del altered["ocp-pdk"]
  missing = assess_assembly(design, altered, assembly)
  assert missing["status"] == "error" and "PDK-NOT-LOCKED" in missing["checks"][0]["reason"]


def test_reference_in_range_and_missing_support(roots, inputs):
  design, assembly = inputs
  design["racks"][0].update(power_kw=135.0, branch_count=18, package_heat_w=1400)
  baseline = assess_assembly(design, roots, assembly)
  assert _check(baseline, "ROW-CONTINUOUS", "SU1-RK01")["status"] == "pass"
  point = baseline["selection"]["SU1-RK01"]["rack"]["power_point"]
  assert point["outputs"]["total_power_kw"]["value"] == pytest.approx(135.0)
  assert _check(baseline, "ROW-BRANCH-MAP", "SU1-RK01")["status"] == "indeterminate"
  design["site_conditions"]["tcs_supply_c"] = 45.001
  hot = assess_assembly(design, roots, assembly)
  assert hot["input_digest"] != baseline["input_digest"]
  assert _check(hot, "ROW-CURVE", "SU1-RK01")["reason"] == "tcs-outside-table"
  del design["racks"][0]["placement_id"]
  assembly["support_trial"]["support_fractions"] = [0, 0.25, 0.25, 1]
  failed = assess_assembly(design, roots, assembly)
  assert _check(failed, "ROW-PLACEMENT", "SU1-RK01")["status"] == "indeterminate"
  assert "support_fractions" in _check(failed, "ROW-INPUT", "assembly")["reason"]
  assert "support" not in failed["geometry"]


def test_route_support_and_electrical_changes_recompute(roots, inputs):
  design, assembly = inputs
  reference = assess_assembly(design, roots, assembly)
  geom = reference["geometry"]["support"]
  assert geom["modeled_length_m"] == 21
  assert geom["unmapped_network_length_m"] == 4
  assert geom["fluid_mass_kg"] == pytest.approx(1015 * 21 * math.pi * 0.1**2)
  assert geom["fluid_moment_residual_nm"] == pytest.approx(0, abs=1e-9)
  assert geom["force_residual_n"] == pytest.approx(0, abs=1e-9)
  ac = reference["ac_trial"]
  assert ac["residual_kw"] == pytest.approx(0, abs=1e-9)
  assert ac["line_current_a"] == pytest.approx((360 + 13.7) * 1000 / (math.sqrt(3) * 400))
  assert ac["busbar_loss_kw"] == pytest.approx(3 * ac["line_current_a"] ** 2 * ac["per_phase_minimum_r_ohm"] / 1000)
  assembly["support_trial"]["support_fractions"] = [0, 0.25, 0.75, 1]
  moved = assess_assembly(design, roots, assembly)
  assert moved["input_digest"] != reference["input_digest"]
  assert moved["geometry"]["support"]["max_span_m"] == 10.5
  assert moved["geometry"]["support"]["max_rod_load_lower_bound_n"] > geom["max_rod_load_lower_bound_n"]
  assert next(row for row in moved["bom"] if row["role"] == "rod")["quantity"] == 8
  design["pipe_segments_3d"][0]["p1_m"][0] += 2
  longer = assess_assembly(design, roots, assembly)
  assert longer["input_digest"] != moved["input_digest"]
  assert longer["geometry"]["support"]["fluid_mass_kg"] == pytest.approx(geom["fluid_mass_kg"] * 23 / 21)
  assert longer["geometry"]["support"]["unmapped_network_length_m"] == 2
  design["hydraulic_network"]["pipes"][0]["diameter_mm"] = 100
  narrower = assess_assembly(design, roots, assembly)
  factor = "distributed_dp_pa_per_darcy_f_per_m3s_squared"
  assert narrower["geometry"]["support"][factor] == pytest.approx(longer["geometry"]["support"][factor] * 32)
  assembly["ac_trial"]["series_busbar_modules"] *= 2
  extended = assess_assembly(design, roots, assembly)
  assert extended["ac_trial"]["busbar_loss_kw"] == pytest.approx(ac["busbar_loss_kw"] * 2)
  assert extended["ac_trial"]["busbar_total_mass_kg"] == pytest.approx(ac["busbar_total_mass_kg"] * 2)


def test_visual_levels_placement_and_engineering_exclusion(tmp_path, roots, inputs):
  design, assembly = inputs
  result = assess_assembly(design, roots, assembly)
  before = deepcopy(result)
  output = tmp_path / "model.usda"
  report = write_row_visual(result, output, roots)
  assert result == before
  stage = Usd.Stage.Open(str(output))
  root = stage.GetDefaultPrim()
  assert root.GetAttribute("texsys:engineeringValid").Get() is False
  variants = root.GetVariantSets().GetVariantSet("visualPurpose")
  counts = []
  for name in ("context", "walkthrough", "hero_render", "callout"):
    variants.SetVariantSelection(name)
    count = sum(p.IsA(UsdGeom.Gprim) for p in stage.Traverse())
    assert count == report["variant_shapes"][name]
    counts.append(count)
  assert all(x < y for x, y in zip(counts, counts[1:]))
  port = stage.GetPrimAtPath("/Row/XDU_01/Ports/tcs_supply")
  pos = UsdGeom.XformCache().GetLocalToWorldTransform(port).ExtractTranslation()
  assert Gf.IsClose(pos, Gf.Vec3d(24.56, 2.96, 2.069), 1e-10)
  with pytest.raises(ValueError, match="BREP-PROVENANCE-MISMATCH"):
    extract_usd_primitives(output)
  before["sources"]["cdu"]["digests"]["geometry"] = "stale"
  with pytest.raises(ValueError, match="Stale assembly"):
    write_row_visual(before, tmp_path / "stale.usda", roots)


@pytest.mark.parametrize(
  ("fws_c", "expected"), [(22.0, "indeterminate"), (26.0, "indeterminate"), (30.0, "fail"), (34.1, "indeterminate")]
)
def test_xdu_boundary_and_uncertainty(roots, inputs, fws_c, expected):
  # 2 × 760 × 0.9 = 1368 kW，只检验 XDU 表格边界，机柜本身显然超域。
  design, assembly = inputs
  for rack in design["racks"]:
    rack["power_kw"] = 760
  design["site_conditions"]["fws_supply_c"] = fws_c
  result = assess_assembly(design, roots, assembly)
  assert _check(result, "ROW-CDU-POINT", "XDU-01")["status"] == expected
  if fws_c > 34:
    assert result["cdu"]["point"]["outputs"] == {}
  else:
    point = result["cdu"]["point"]["outputs"]["pump_power_kw"]
    assert point["upper"] > result["cdu"]["dual_pump_max_kw"]


def test_missing_assembly_inputs_do_not_create_a_pass(roots, inputs):
  design, assembly = inputs
  del assembly["trial_connections"]["support"]
  design["hydraulic_network"]["pipes"][-1]["closed"] = True
  del design["racks"][0]["hydraulic_pipe_id"]
  design["electrical_network"]["branches"][0]["open"] = True
  result = assess_assembly(design, roots, assembly)
  assert _check(result, "ROW-PATH", "support")["status"] == "indeterminate"
  assert _check(result, "ROW-PIPE", "SU1-RK01")["status"] == "indeterminate"
  assert _check(result, "ROW-PIPE", "SU1-RK02")["status"] == "fail"
  assert _check(result, "ROW-FEEDER", "DC-BUS-1")["status"] == "fail"


def test_fixed_slot_substitutions_and_no_global_infeasibility_claim(roots, inputs):
  from texsys.evidence import canonical_digest
  from texsys.project import ProjectError
  from tools.row_substitutions import review_candidates

  design, _ = inputs
  catalog = json.loads((PROJECT / "src/candidates.json").read_text())
  def evaluate(doc):
    # No measured supply, so a compatible nominal point still cannot qualify a fitted connector.
    report = {"design_digest": canonical_digest(doc), "domain_results": {"rack_supply": {}}}
    return review_candidates(doc, report, roots, catalog)
  report = evaluate(design)
  assert len(report["sources"]) == 12
  assert report["by_slot"] == {"SU1-RK01": "fail", "SU1-RK02": "fail", "XDU-01": "fail"}
  assert all(s["status"] == "fail" for s in report["cdu"]["XDU-01"].values())
  assert len(report["rack"]["SU1-RK01"]) == 6
  vera = "@aidc-vendor-pdk/nvidia-vera-rubin-nvl72-rack"
  bmqc = "@ocp-pdk/orv3-bmqc-blind-mate-coupler"
  option = report["rack"]["SU1-RK01"][vera]
  assert option["slot_margin_m"][1] == pytest.approx(-0.13)
  assert option["failed_conditions"] == ["rack-outside-slot", "no-listed-connector-at-design-point"]
  assert option["liquid_heat_kw"]["value"] == pytest.approx(176.4)
  quick = option["couplers"][bmqc]
  assert quick["minimum_total_lpm"] == pytest.approx(176.4 * 60 / (1.015 * 3.92 * 12))
  assert quick["minimum_branches"] == 25 and quick["flow_capacity_lpm"] == 216
  assert option["couplers"]["@ocp-pdk/ocp-uqd04-v2-coupler"]["minimum_branches"] == 35
  assert option["couplers"]["@ocp-pdk/ocp-uqd-bmqc-coupler"]["reason"] == "superseded-concept"
  # Sensitivity only. This explicitly changed envelope cannot replace the frozen project case.
  design["placements"][0]["size_m"][1] = 1.2
  design["racks"][0]["branch_count"] = 25
  changed = evaluate(design)
  assert changed["input_digest"] != report["input_digest"]
  assert changed["by_slot"]["SU1-RK01"] == "indeterminate"
  assert changed["rack"]["SU1-RK01"][vera]["couplers"][bmqc]["reason"] == "no-verified-flow"
  catalog["coupler"] = []
  assert evaluate(design)["status"] == "indeterminate"
  catalog["coupler"] = ["@host/fake"]
  with pytest.raises(ProjectError, match="PDK-NOT-LOCKED"):
    evaluate(design)
