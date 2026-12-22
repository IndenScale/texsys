"""从同一次锁内网络求解复核直段、试配与几何变更。"""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from texsys.evidence import canonical_digest
from texsys.locked_assets import locked_package_roots

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.row_geometry import _clearance, _darcy, evaluate_row_geometry  # noqa: E402

PROJECT = ROOT / "examples/aidc-row-study"


def _verify(design):
  code = """
import json, sys
from pathlib import Path
from texsys.judge_engine import _discover_judge_provider
from texsys.overlays import load_overlay_bundle
root = Path(sys.argv[1])
provider = _discover_judge_provider(root)
overlay = load_overlay_bundle(base_rules=provider.base_rules(), base_cost_quota=provider.default_cost_quota(),
                              preset_weight_profiles=provider.preset_weight_profiles())
print(json.dumps(provider.verify(root, json.load(sys.stdin), overlay, mode="full")))
"""
  run = subprocess.run([sys.executable, "-B", "-c", code, str(PROJECT)], input=json.dumps(design),
                       text=True, capture_output=True, check=True, timeout=120)
  return json.loads(run.stdout)


@pytest.fixture(scope="module")
def inputs():
  design, assembly, geometry = [
    json.loads((PROJECT / "src" / f"{name}.json").read_text()) for name in ("derived-design", "assembly", "geometry")
  ]
  return design, locked_package_roots(PROJECT), assembly, _verify(design), geometry


@pytest.fixture(scope="module")
def report(inputs):
  before = [canonical_digest(inputs[i]) for i in (0, 2, 3, 4)]
  result = evaluate_row_geometry(*inputs)
  assert before == [canonical_digest(inputs[i]) for i in (0, 2, 3, 4)]
  return result


def _check(report, rule, target):
  (item,) = [c for c in report["checks"] if (c["rule"], c["target"]) == (rule, target)]
  return item


def test_network_mass_pressure_and_unmodeled_lengths(inputs, report):
  assert report["status"] == "indeterminate"
  assert not any(c["rule"] == "GEO-INPUT" for c in report["checks"])
  assert report["hydraulic_digest"] == inputs[3]["derivation_manifest"]["upstream_digests"]["hydraulics"]
  unlocated = {c["target"] for c in report["checks"] if c["rule"] == "GEO-ROUTE"}
  assert unlocated == {"BR-POD1", "BR-POD2", "TIE-NS"}
  for suffix, gap in [("N", 4), ("S", 7)]:
    sid = f"TCS-RING-{suffix}"
    segment = report["segments"][sid]
    assert segment["length_m"] == 21
    assert segment["network_length_m"] == 21 + gap
    assert _check(report, "GEO-LENGTH", sid)["delta_m"] == gap
    assert _check(report, "GEO-LENGTH", sid)["status"] == "indeterminate"
    assert segment["fluid_mass_kg"] == pytest.approx(1015 * 21 * math.pi * 0.1**2)
    assert segment["outer_envelope_lateral_area_m2"] == pytest.approx(math.pi * 0.22 * 21)
    assert segment["wall_mass_kg"] is segment["flanges"] is segment["unlocated_elbows"] is None
    assert segment["flow_lpm"] == inputs[3]["domain_results"]["hydraulic_network"]["pipes"][f"HDR-{suffix}"]["flow_lpm"]
    assert segment["modeled_straight_loss_pa"] * gap / 21 == pytest.approx(segment["unmodeled_straight_loss_pa"])
    assert _check(report, "GEO-DP", sid)["status"] == "pass"
    assert segment["solver_dp_pa"] == pytest.approx(
      segment["modeled_straight_loss_pa"]
      + segment["unmodeled_straight_loss_pa"]
      + segment["unallocated_minor_loss_pa"],
      abs=0.15,
    )
    (bom,) = [item for item in report["bom"] if item["id"] == sid]
    assert bom["quantity"] == 21 and bom["material"] is None
    assert bom["fluid_kg"] == pytest.approx(segment["fluid_mass_kg"])


def test_insulation_is_rejected_and_separate_from_straight_bom(report):
  trial = report["segments"]["TCS-RING-N"]["insulation_trial"]
  assert not trial["applied"] and trial["status"] == "fail"
  assert trial["max_remaining_radial_space_mm"] == pytest.approx(-22.5)
  assert [item["material"] for item in trial["layers"]] == ["Armaflex-NBR", "Al-3003"]
  assert sum(item["minimum_volume_m3"] for item in trial["layers"]) == pytest.approx(
    math.pi * (0.1325**2 - 0.1**2) * 21
  )
  assert not any(bom.get("material") in {"Armaflex-NBR", "Al-3003"} for bom in report["bom"])


def test_flat_end_cylinder_and_block_clearances(report):
  assert _check(report, "GEO-CLEARANCE", "TCS-RING-N")["actual_m"] == pytest.approx(math.hypot(0.23, 0.90) - 0.11)
  assert _check(report, "GEO-CLEARANCE", "TCS-RING-S")["actual_m"] == pytest.approx(1.89)
  segment = {"p0_m": [0, 0, 0], "p1_m": [1, 0, 0]}
  box = {"origin_m": [4, 3, 4], "size_m": [1, 1, 1]}
  assert _clearance(segment, 1, box) == pytest.approx(5)
  assert _clearance(segment, 1, {**box, "origin_m": [0.5, 0, 0]}) == 0
  with pytest.raises(ValueError, match="unsupported-box-pose"):
    _clearance(segment, 1, {**box, "yaw_deg": 5})
  with pytest.raises(ValueError, match="orthogonal"):
    _clearance({**segment, "p1_m": [1, 1, 0]}, 1, box)


def test_collision_and_route_shortfall_are_explicit_failures(inputs):
  design, roots, assembly, _, geometry = deepcopy(inputs)
  design["obstacles"][0]["origin_m"] = [4, 3.3, 3.4]
  design["pipe_segments_3d"][0]["p1_m"][0] += 5
  result = evaluate_row_geometry(design, roots, assembly, _verify(design), geometry)
  assert _check(result, "GEO-CLEARANCE", "TCS-RING-N")["status"] == "fail"
  assert _check(result, "GEO-LENGTH", "TCS-RING-N")["status"] == "fail"
  assert result["segments"]["TCS-RING-N"]["unmodeled_straight_loss_pa"] is None
  assert result["status"] == "fail"


def test_hose_trial_uses_rack_port_and_bend_allowance(report):
  hose = report["hose_trial"]
  assert (hose["header"], hose["terminal"]) == ("HDR-N", "BR-POD1")
  assert hose["start_m"] == pytest.approx([3.46, 3.068, 2.35])
  assert hose["end_m"] == pytest.approx([3.46, 3.3, 3.4])
  assert hose["tangent_lengths_m"] == pytest.approx([0.052, 0.87])
  developed = 0.052 + 0.87 + math.pi * 0.18 / 2
  assert hose["developed_length_m"] == pytest.approx(developed)
  assert hose["fluid_volume_m3"] == pytest.approx(math.pi * 0.025**2 * developed / 4)
  assert hose["bend_k"] is None and hose["status"] == "indeterminate"


def test_length_mutation_preserves_gap_and_resolves_the_network(inputs, report):
  trial = report["perturbations"]["longer_header"]
  assert trial["status"] == "pass"
  assert trial["solver_digest"] == report["sources"]["solver"]["digest"]
  assert trial["network_digest"] != canonical_digest(inputs[0]["hydraulic_network"])
  assert trial["solution_digest"] != report["hydraulic_digest"]
  assert trial["mutated_design_digest"] != canonical_digest(inputs[0])
  assert trial["segment"]["length_m"] == pytest.approx(22.05)
  assert trial["segment"]["network_length_m"] == pytest.approx(26.05)
  assert trial["segment"]["unmodeled_length_m"] == pytest.approx(4)
  assert trial["changed_bom_length_m"] == pytest.approx(1.05)
  assert trial["segment"]["volume_m3"] == pytest.approx(1.05 * report["segments"]["TCS-RING-N"]["volume_m3"])
  assert trial["flow_delta_lpm"]["HDR-N"] == pytest.approx(-1.40794, abs=1e-4)
  assert trial["flow_delta_lpm"]["HDR-S"] > 1.4
  assert trial["max_mass_residual_kg_s"] < 1e-6 and trial["max_head_residual_pa"] < 0.1
  assert trial["known_gravity_n"] > report["support"]["known_gravity_n"]
  changed = deepcopy(inputs)
  changed[4]["sensitivity"]["length_factor"] = 1.02
  rerun = evaluate_row_geometry(*changed)
  assert rerun["input_digest"] != report["input_digest"]
  assert rerun["perturbations"]["longer_header"]["solution_digest"] != trial["solution_digest"]
  assert rerun["perturbations"]["longer_header"]["changed_bom_length_m"] == pytest.approx(0.42)


def test_support_and_ac_changes_do_not_certify_capacity(report):
  removed = report["perturbations"]["first_internal_support_removed"]
  assert len(removed["support_reactions"]) == 4
  assert removed["max_span_m"] == pytest.approx(10.5)
  assert removed["max_rod_load_lower_bound_n"] > report["support"]["max_rod_load_lower_bound_n"]
  assert abs(removed["force_residual_n"]) < 1e-7 and abs(removed["fluid_moment_residual_nm"]) < 1e-7
  base, extended = report["ac_trial"], report["perturbations"]["one_more_ac_module"]
  assert [base["joints_total"], extended["joints_total"]] == [3, 6]
  assert [base["fasteners_total"], extended["fasteners_total"]] == [12, 24]
  assert extended["contact_loss_kw"] == pytest.approx(3 * base["current_a"] ** 2 * (2 * 4.2e-6) / 1000)
  assert extended["bar_r_per_phase_ohm"] == pytest.approx(1.5 * base["bar_r_per_phase_ohm"])
  assert extended["minimum_ups_output_kw"] > base["minimum_ups_output_kw"]
  assert extended["ac_only"] and extended["status"] == "indeterminate"


def test_roughness_change_and_colebrook_reference(inputs, report):
  assert _darcy(1000, 0) == pytest.approx(0.064)
  with pytest.raises(ValueError, match="transitional-reynolds"):
    _darcy(3100, 0)
  x = 1 / math.sqrt(_darcy(1e5, 0.001))
  assert abs(x + 2 * math.log10(0.001 / 3.7 + 2.51 * x / 1e5)) < 1e-12
  changed = deepcopy(inputs)
  changed[4]["solver_reference"]["roughness_mm"] = 2
  failed = evaluate_row_geometry(*changed)
  assert failed["input_digest"] != report["input_digest"]
  assert _check(failed, "GEO-DP", "TCS-RING-N")["status"] == "fail"
  assert failed["status"] == "fail"


@pytest.mark.parametrize(
  "change,reason",
  [
    ("move", "stale-design"),
    ("alter", "stale-hydraulic-solution"),
    ("empty", "hydraulics-not-converged"),
    ("duplicate", "duplicate-mapping"),
    ("missing", "missing-roughness-source"),
  ],
)
def test_stale_or_missing_inputs_cannot_pass(inputs, change, reason):
  changed = deepcopy(inputs)
  design, _, _, verification, geometry = changed
  hyd = verification["domain_results"]["hydraulic_network"]
  if change == "move":
    design["pipe_segments_3d"][0]["p0_m"][0] += 0.1
  elif change == "alter":
    hyd["pipes"]["HDR-N"]["flow_lpm"] *= 2
  elif change == "empty":
    hyd["pipes"] = {}
    verification["derivation_manifest"]["upstream_digests"]["hydraulics"] = canonical_digest(hyd)
  elif change == "duplicate":
    geometry["extra_bindings"] *= 2
  else:
    geometry["solver_reference"]["source"] = ""
  result = evaluate_row_geometry(*changed)
  assert result["status"] == "indeterminate"
  assert _check(result, "GEO-INPUT", "geometry")["reason"] == reason
  assert "longer_header" not in result["perturbations"]


@pytest.mark.parametrize("cause", ["unlocked", "verification", "linked", "nonfinite"])
def test_execution_error_never_falls_back_to_host(inputs, tmp_path, cause):
  changed = deepcopy(inputs)
  if cause == "unlocked":
    del changed[1]["domain-rc"]
  elif cause == "verification":
    changed[3]["status"] = "error"
  elif cause == "linked":
    (tmp_path / "link").symlink_to(changed[1]["domain-rc"], target_is_directory=True)
    changed[1]["domain-rc"] = tmp_path / "link"
  else:
    changed[4]["sensitivity"]["length_factor"] = float("nan")
  result = evaluate_row_geometry(*changed)
  assert result["status"] == "error"
  assert _check(result, "GEO-DIGEST" if cause == "nonfinite" else "GEO-EXECUTION", "geometry")["reason"]
  assert "longer_header" not in result["perturbations"]


def test_host_solver_module_cannot_change_result(inputs, report, monkeypatch):
  stub = SimpleNamespace(solve_hydraulic_network=lambda *args: pytest.fail("host solver ran"))
  monkeypatch.setitem(sys.modules, "texsys_domain_rc.network_solvers", stub)
  assert evaluate_row_geometry(*inputs) == report


def test_trial_stack_uses_family_datums_and_recomputes_each_direction(inputs, report):
  basis = report["ac_trial"]["tolerance_trial"]
  assert basis["status"] == "pass" and basis["installed_alignment"] == "indeterminate"
  assert [r["quantity"] for r in report["perturbations"]["one_more_ac_module"]["tolerance_trial"]["chains"]] == [3, 6]
  assert [r["quantity"] for r in basis["chains"]] == [2, 3]
  for row, nominal, allowance, consumed in zip(basis["chains"], [3, 1.5], [3, 1.5], [1.7, 0.7], strict=True):
    assert canonical_digest(row["basis"]) == row["basis_digest"]
    assert row["normal"]["nominal_sum_mm"] == nominal
    for probe in row["probes"].values():
      assert probe["remaining_mm"] == pytest.approx(allowance - consumed)
      assert probe["limit"]["evaluation"]["status"] == "pass"
      assert probe["outside"]["evaluation"]["status"] == "fail"
      assert probe["outside"]["shift_mm"] == pytest.approx(allowance - consumed + 0.01)
      assert probe["limit"]["digest"] != probe["outside"]["digest"]
      if row["role"] == "joint":
        assert probe["limiting"] == ["gap"] and probe["outside"]["evaluation"]["worst_case_closed"]
  changed = deepcopy(inputs)
  changed[-1]["sensitivity"]["stackup_step_mm"] = 0.05
  rerun = evaluate_row_geometry(*changed)
  assert rerun["input_digest"] != report["input_digest"]
  assert rerun["ac_trial"]["tolerance_trial"]["chains"][1]["probes"]["plus"]["outside"]["shift_mm"] == pytest.approx(0.85)
  assert rerun["segments"] == report["segments"]


@pytest.mark.parametrize(("rep", "status"), [("promo_mesh", "fail"), (None, "indeterminate")])
def test_rejected_placement_never_supplies_fit_load_or_geometry(inputs, rep, status):
  from texsys_datacenter.synthesis import row_floor_trial
  from tools.aidc_families import assess_assembly
  from tools.row_substitutions import review_candidates
  design, roots, assembly, _, geometry = deepcopy(inputs)
  design["placements"][0]["representation"] = rep
  verification = _verify(design)
  assert verification["status"] == status
  measured = evaluate_row_geometry(design, roots, assembly, verification, geometry)
  floor = row_floor_trial(design, assembly, roots)
  choice = assess_assembly(design, roots, assembly)
  candidates = review_candidates(design, verification, roots, {})
  assert measured["status"] == choice["status"] == floor["status"] == candidates["status"] == status
  assert not measured["segments"] and not measured["bom"] and not choice["geometry"] and not floor["patches"]
  assert floor["issues"][0]["target"] == candidates["issues"][0]["target"] == "NVL-ROW1-01"
