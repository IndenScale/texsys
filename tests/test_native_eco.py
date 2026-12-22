"""T04 原生变更的完整对照、证据一致性、缺资料与锁漂移回归。"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

from texsys.evidence import canonical_digest, file_digest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools import run_native_eco as eco  # noqa: E402


@pytest.mark.integration
def test_native_eco_cli_and_independent_checks(tmp_path: Path) -> None:
  paths = [eco.BASELINE, eco.SOURCE / eco.DESIGN, eco.SOURCE / "texsys.toml", eco.SOURCE / "texsys.lock"]
  initial = [file_digest(path) for path in paths]
  out = tmp_path / "separate" / "cases.json"
  assert eco.main(["--output", str(out)]) == 0
  assert [file_digest(path) for path in paths] == initial
  text = out.read_text(encoding="utf-8")
  assert str(ROOT) not in text and str(tmp_path) not in text and "texsys-native-eco-" not in text
  result = json.loads(text)
  assert result["matches_expected"] and result["distinct_derivations"]
  cases = result["cases"]
  assert [(c["id"], c["verdict"], len(c["violations"])) for c in cases] == [
    ("baseline", "pass", 0), ("upgrade", "fail", 6), ("partial", "fail", 2),
    ("repaired", "pass", 0), ("missing", "indeterminate", 0),
  ]
  assert len({c["input_digest"] for c in cases}) == len({c["derivation_digest"] for c in cases}) == 5
  assert len({c["judge"]["cache_key"] for c in cases}) == 5
  assert result["provenance"]["task_lock_digest"] == initial[-1]
  assert result["provenance"]["locked_packages"]["aidc-vendor-pdk"].startswith("sha256:")
  assert result["coverage"]["expected_violations"] == 8
  assert result["coverage"]["missed_violations"] == result["coverage"]["unexpected_violations"] == 0
  assert result["coverage"]["unresolved_cases"] == 1 and result["coverage"]["unresolved_items"] == 2
  assert result["coverage"]["field_false_negative_rate"] is None

  baseline, upgrade, partial, repaired, missing = cases
  assert baseline["input"] == json.loads(eco.BASELINE.read_text(encoding="utf-8"))
  assert upgrade["input"] == json.loads((eco.SOURCE / eco.DESIGN).read_text(encoding="utf-8"))
  assert [c["inventory"]["total_it_kw"] for c in cases] == [270, 360, 360, 360, 360]
  assert [c["inventory"]["total_branches"] for c in cases] == [36, 36, 48, 48, 48]
  assert [c["pod_kw"] for c in cases] == [2500, 3600, 3600, 3600, 3600]
  assert [c["header_diameter_mm"] for c in cases] == [200, 80, 80, 200, 200]
  assert all(c["inventory"]["rack_count"] == 2 for c in cases)
  assert [c["reference_checks"]["ampacity_exceeded"] for c in cases] == [False, True, True, False, False]
  assert {d["field"] for d in partial["changes"]} == {"branch_count"}
  assert {d["field"] for d in repaired["changes"]} == {"r_ohm", "ampacity_a", "diameter_mm"}
  assert missing["changes"] == [
    {"target": "SU1-RK01", "field": "coupler_family", "before": "orv3-bmqc", "after": None}
  ]
  for case in cases:
    assert case["input_digest"] == canonical_digest(case["input"]) == case["judge"]["design_source"]["document_digest"]
    assert case["derivation_digest"] == case["evidence"]["derivation_manifest"]["manifest_digest"]
    assert case["judge"]["incremental_cache_hits"] == 0
    for field in ("obstacles", "site_conditions", "power_redundancy", "pdk_refs"):
      assert case["input"][field] == baseline["input"][field]
    assert case["reference_checks"]["electrical_agrees"]
    assert case["matches_expected"] and all(case["checks"].values())

  # 18 个并联支路在 9 L/min 限值与 12 K 温差下的液侧热量上限。
  heat_cap = 18 * 9 / 60 * 1.015 * 3.92 * 12
  for rack in upgrade["racks"]:
    assert rack["residual_kw"] == pytest.approx(180 * 0.9 - heat_cap, abs=0.00005)
    assert rack["residual_kw"] == rack["heat_deficit_kw"]
    assert rack["branch_flow_lpm"] > rack["max_branch_flow_lpm"]
  assert partial["residual_kw"] == repaired["residual_kw"] == 0
  assert partial["vdrop_pct"] == upgrade["vdrop_pct"] > upgrade["max_vdrop_pct"]
  assert repaired["vdrop_pct"] < repaired["max_vdrop_pct"]
  assert repaired["header_flow_lpm"] != partial["header_flow_lpm"]
  assert missing["branch_flow_lpm"] is None and missing["residual_kw"] is None
  assert missing["racks"][1]["branch_flow_lpm"] == repaired["racks"][1]["branch_flow_lpm"]
  assert {(u["reason"], u["target"]) for u in missing["unresolved"]} == {
    ("unknown-coupler-family", "SU1-RK01-MANIFOLD"), ("missing-frc-heat-export", "SU1-RK01-BAL")
  }


def test_wrong_target_cannot_hide_a_missed_violation() -> None:
  report = {
    "verdict": "fail", "violations": [{"rule": "RULE-PROFILE-MAX_BUSWAY_VDROP_PCT", "target": "wrong-bus"}],
    "unresolved": [], "waived_violations": [], "hard_gate": False, "incremental_cache_hits": 0,
  }
  comparison = eco._compare("partial", report)
  assert not comparison["checks"]["violations"]
  coverage = eco._coverage([{**report, **comparison}])
  assert coverage["missed_violations"] == 2 and coverage["unexpected_violations"] == 1


def test_reference_exposes_stale_thermal_and_electrical_results() -> None:
  doc = eco.designs()["upgrade"]
  stale = {
    "vdrop_pct": 1.106, "current_a": 3159.948,
    "racks": [{"id": rack["id"], "branch_flow_lpm": 8.4825, "max_branch_flow_lpm": 9, "residual_kw": 0}
              for rack in doc["racks"]],
  }
  checks = eco._reference_checks(doc, stale)
  assert not checks["electrical_agrees"] and not any(r["agrees"] for r in checks["racks"])


def test_stale_lock_is_an_execution_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  spec = json.loads((eco.TASK / "tests/grader_spec.json").read_text(encoding="utf-8"))
  altered = deepcopy(spec)
  altered["expected_manifest"]["locked_packages"]["datacenter"] = "sha256:" + "0" * 64
  monkeypatch.setattr(eco, "_read", lambda _: altered)
  out = tmp_path / "cases.json"
  out.write_text('{"matches_expected": true}', encoding="utf-8")
  assert eco.main(["--output", str(out)]) == 2
  data = json.loads(out.read_text(encoding="utf-8"))
  assert not data["matches_expected"] and not data["cases"] and "grader_spec" in data["error"]
