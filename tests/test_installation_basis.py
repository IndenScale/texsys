"""Independent dimensional checks, missing evidence, source rejection and recomputation."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from texsys.asset_tiers import (
  ToleranceChainSpec, ToleranceCompensation, ToleranceContributor, evaluate_tolerance_chain,
)
from texsys.evidence import canonical_digest, file_digest
from texsys_electrical import power_domain
from texsys_hvac import thermal_domain
from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

ROOT = Path(__file__).resolve().parents[1]
ROW = ROOT / "examples/aidc-row-study"
CHAIN = {
  "chain_id": "assembly", "datum_ref": "surface-A",
  "contributors": [{"name": "bend", "nominal_mm": 3, "plus_mm": 1.2, "minus_mm": 0.75},
                   {"name": "hole", "nominal_mm": 0, "plus_mm": 0.5, "minus_mm": 0.25}],
  "compensation": {"mechanism": "slots", "plus_mm": 2, "minus_mm": 1.25},
}


def test_asymmetric_bounds_include_a_one_sided_clearance_and_rss_cannot_override():
  nominal = evaluate_tolerance_chain(CHAIN)
  assert nominal["status"] == "pass" and nominal["gap_window_ok"] is None
  assert nominal["worst_case_interval_mm"] == pytest.approx([2, 4.7])
  assert nominal["compensation_margin_plus_mm"] == pytest.approx(0.3)
  assert nominal["compensation_margin_minus_mm"] == pytest.approx(0.25)
  exact = evaluate_tolerance_chain(dict(CHAIN, allowable_gap_min_mm=2, allowable_gap_max_mm=4.7))
  assert exact["status"] == "pass"
  assert exact["gap_lower_margin_mm"] == exact["gap_upper_margin_mm"] == 0
  low = evaluate_tolerance_chain(dict(CHAIN, allowable_gap_min_mm=2.01))
  assert low["status"] == "fail" and low["worst_case_closed"]
  assert low["gap_lower_margin_mm"] == pytest.approx(-0.01)
  assert low["gap_upper_margin_mm"] is None and "allowable gap" in low["reason"]
  high = evaluate_tolerance_chain(dict(CHAIN, allowable_gap_max_mm=4.69))
  assert high["status"] == "fail" and high["gap_upper_margin_mm"] == pytest.approx(-0.01)
  res = evaluate_tolerance_chain(dict(CHAIN, compensation=dict(CHAIN["compensation"], plus_mm=1.5)))
  assert res["rss_closed"] and res["status"] == "fail" and "compensation" in res["reason"]
  assert res["rss_plus_mm"] == pytest.approx(1.3)


@pytest.mark.parametrize(("field", "value", "status"), [
  ("nominal_mm", None, "indeterminate"), ("plus_mm", -1, "error"), ("minus_mm", True, "error"),
  ("nominal_mm", float("nan"), "error"), ("plus_mm", float("inf"), "error"),
])
def test_invalid_contributors(field, value, status):
  chain = deepcopy(CHAIN)
  item = chain["contributors"][0]
  if value is None:
    item.pop(field)
  else:
    item[field] = value
  assert evaluate_tolerance_chain(chain)["status"] == status
  chain = ToleranceChainSpec("joint", "lap", "A", (ToleranceContributor(**item, category="test"),),
                             ToleranceCompensation("slots", 3, 3)) if value is not None else None
  assert evaluate_tolerance_chain(chain)["status"] == status


def test_no_duplicate_stack_up_or_inverted_window():
  assert evaluate_tolerance_chain(dict(CHAIN, contributors=CHAIN["contributors"] * 2))["status"] == "error"
  assert evaluate_tolerance_chain(dict(CHAIN, allowable_gap_min_mm=4, allowable_gap_max_mm=3))["status"] == "error"
  assert evaluate_tolerance_chain(dict(CHAIN, allowable_gap_min_mm=None))["status"] == "indeterminate"


@pytest.mark.parametrize(("module", "prefix"), [(power_domain, "PWR"), (thermal_domain, "THM")])
def test_provenance_is_explicit_and_instance_does_not_replace_family(module, prefix):
  item = {"id": "test", "size_m": [1, 1, 1], "origin_m": [0, 0, 0]}
  study = {"geometry_layout": {"entities": [item]}}

  def check(family=None):
    violations, missing = [], []
    checks, model, volumes = module._evaluate_tolerances_and_geometry(
      study, family or {}, canonical_digest(study), violations, missing)
    return checks["tolerances"], violations, missing, model.by_type("IfcElement"), volumes

  _, violations, missing, products, volumes = check()
  assert not violations and not products and not volumes and missing[0]["reason"] == "missing-geometry-provenance"
  item["representation"] = "promo_mesh"
  _, violations, missing, products, volumes = check()
  assert not products and not volumes and not missing and violations[0]["rule"] == f"{prefix}-GEO-BREP-001"
  item["representation"] = "engineering_brep"
  item["tolerance_chain"] = {}
  reports, violations, missing, products, _ = check()
  assert products and not violations and reports[0]["status"] == "indeterminate"
  assert missing[0]["reason"] == "missing-tolerance-basis"
  item["tolerance_chain"] = dict(CHAIN, allowable_gap_min_mm=5, allowable_gap_max_mm=3)
  reports, violations, missing, _, _ = check()
  assert reports[0]["status"] == "error" and missing[0]["reason"] == "invalid-tolerance-input" and not violations
  item["tolerance_chain"] = CHAIN
  family = {"part": {"geometry_engineering": {"tolerances": [dict(CHAIN, allowable_gap_min_mm=3)]}}}
  reports, violations, missing, _, _ = check(family)
  assert [(r["origin"], r["status"]) for r in reports] == [("family", "fail"), ("instance", "pass")]
  assert not missing and violations[0]["target"] == "part:assembly" and violations[0]["rule"] == f"{prefix}-TOLERANCE-001"


@pytest.mark.parametrize("section", ["placements", "obstacles", "pipe_segments_3d"])
def test_native_collision_exclusions(section):
  data = json.loads((ROW / "src/derived-design.json").read_text())
  data[section].append({"id": "invalid", "engineering_valid": False})
  result = compile_and_verify_derived_design(data, base_dir=ROW, strict_derived=False)
  geom = result["domain_results"]["geometry_3d"]
  assert result["status"] == geom["status"] == "fail" and not geom["collisions"]
  assert geom["violations"][0]["target"] == "invalid"
  assert geom["violations"][0]["rule"] == "BREP-PROVENANCE-MISMATCH"


def test_usd_same_path_changed_provenance_and_geometry_digest(tmp_path):
  path = tmp_path / "fixture.usda"
  data = {"schema_version": 1, "usd_scene": path.name}
  runs = []
  for declaration, status in [
    ('custom token texsys:representation = "engineering_brep"', "pass"),
    ('custom token texsys:representation = "promo_mesh"', "fail"),
    ("", "indeterminate"),
  ]:
    path.write_text(f'''#usda 1.0
(
    defaultPrim = "Root"
    metersPerUnit = 1
    upAxis = "Z"
)
def Xform "Root"
{{
    {declaration}
    def Cube "Body"
    {{
        double size = 1
    }}
}}
''')
    result = compile_and_verify_derived_design(data, base_dir=tmp_path, strict_derived=False)
    geom = result["domain_results"]["geometry_3d"]
    assert geom["status"] == status
    assert geom["primitive_count"] == int(status == "pass")
    assert geom["usd_source_digest"] == file_digest(path)
    runs.append(result["derivation_manifest"]["upstream_digests"]["geometry_3d"])
  assert len(set(runs)) == 3
