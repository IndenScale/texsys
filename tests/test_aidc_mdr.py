"""独立验收基线、交付欠项、反例和单列负荷守恒。"""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

from project_process import checkout_cached_example
from texsys.evidence import canonical_digest, file_digest, write_json

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
try:
  import aidc_transfer as thermal
  import review_aidc_mdr as cli
  import study_aidc_transfer as study
  from aidc_delivery.bundle import deliver, location
  from mdr.assessment import assess_temperature, catalog_basis, pump_check, valve_checks
  from mdr.capacity import capacity
  from mdr.register import evidence, external_sources, impact, read, register
  from mdr.transfer import inputs
  from mdr.resources import shared_cooling
finally:
  sys.path.pop(0)


@pytest.fixture
def basis():
  return read(cli.REFERENCE / "transfer.json")


@pytest.mark.e2e
def test_rebuild_separate_project_and_replay_mdr(tmp_path, basis):
  root = checkout_cached_example(tmp_path, cli.DEFAULT_PROJECT, REPO, "facility", warm_targets=("review-package",))
  assert deliver(root)["status"] == "pass"
  report = cli.replay(root)
  counts = report["summary"]
  assert counts["balance"] == "pass"
  assert counts["status"] == counts["temperature"] == "indeterminate"
  assert counts["engineering_release"] is False
  assert counts["delivery"] == {"delivered": 8, "missing": 8, "future": 2}
  mdr = report["register"]
  assert mdr["by_source"]["AIDC-M-018"] == ["M018"]
  assert mdr["items"]["M018"]["blocked_by"] == ["CDU"]
  assert mdr["items"]["E10"]["blocked_by"] == ["OPR"]
  assert mdr["items"]["F08"]["delivery"] == "future"
  assert "D16" in mdr["blocked"] and "F08" not in mdr["blocked"]
  assert mdr["items"]["MIX"]["assessment"] == "pass"
  table = report["capacity"]
  assert table["totals"] == {"it_kw": 1920, "liquid_kw": 1440, "air_kw": 480}
  assert len(table["racks"]) == 128 and len(table["pods"]) == 16
  assert table["shared_capacity"]["allocated_kw"] == pytest.approx(1440)
  assert table["shared_capacity"]["excluded"] == {"CoolContainer3": "offline"}
  for tr in table["alternative_trains"].values():
    assert tr["input_kw"] == pytest.approx(2144 / 0.96 + 537)
  sources = report["evidence"]["sources"]
  assert sources["mixed"]["detail"]["quantity"] == "mixed_c"
  assert report["evidence"]["identity"]["catalog"] == cli.PINNED["catalog"]
  assert set(sources["equipment"]["detail"]["documents"]) == {"DAN", "VER"}
  assert len(sources["equipment"]["detail"]["valves"]["points"]) == 44
  assert sources["equipment"]["detail"]["catalog_trial"]["by_instance"]["IT01/CduA"]["margin_mm"] == -569
  assert {r["review"] for r in sources["rules"]["detail"]["clauses"].values()} == {"pending"}
  assert list(report["impact"]["title"]["affected"]) == ["M018"]
  trial = report["impact"]["replacement"]
  assert trial["before"]["status"] == "pass" and trial["after"]["status"] == "fail"
  assert set(trial["affected"]) == {"CDU", "M018", "MTO", "COST", "HEAT", "D16", "F06", "F08", "ASSET"}
  assert trial["affected"]["F06"]["via"] == ["D16"]
  assert "CAP" not in trial["affected"]
  dest = tmp_path / "out"
  cli.export(report, dest, replaying=False)
  cli.export(report, dest, replaying=True)
  write_json(dest / "summary.json", {**counts, "status": "pass"})
  with pytest.raises(ValueError, match="改写"):
    cli.export(report, dest, replaying=True)
  # All mutations are local to this clean checkout or in-memory copies of the corresponding inputs.
  data = inputs(location(root))
  physical = thermal.plant(data, table, basis["criteria"])
  results = study.evaluate(
    physical,
    read(root / "mdr/transfer-control.json"),
    basis["criteria"],
    {"delivery": report["evidence"]["identity"]["delivery"], "review": counts["snapshot"]},
  )
  results["changes"] = study.study_impact(report, results)
  changes = results["changes"]
  assert set(changes["changed_delay"]["affected"]) == {"MIX", "D16", "F06", "F08", "ASSET"}
  assert changes["cases"]["reference"]["items"]["D16"]["assessment"] == "indeterminate"
  assert changes["cases"]["delayed"]["items"]["D16"]["assessment"] == "fail"
  assert changes["cases"]["unproved"]["items"]["D16"]["delivery"] == "missing"
  assert "56 s" in study.report(results)
  assert results["delayed"]["mixed_check"]["first_s"] == 176
  assert results["delayed"]["history"][60][2] == pytest.approx(25.516102)
  assert results["delayed"]["series"]["IT01/CduA.tcs_supply"][60][1] == pytest.approx(32.023185)
  trials = results["summary"]["cases"]
  assert [trials[k]["status"] for k in ("reference", "delayed", "unproved")] == ["pass", "fail", "indeterminate"]
  assert trials["reference"]["peak"]["temperature_c"] == pytest.approx(30.095682, abs=1e-5)
  assert trials["delayed"]["peak"]["temperature_c"] == pytest.approx(37.603272, abs=1e-5)
  assert results["summary"]["status"] == "fail" and not results["summary"]["engineering_release"]
  assert trials["delayed"]["points_exceeded"] == 16 and trials["delayed"]["first_exceedance_s"] == 120
  assert trials["delayed"]["associated_it_kw"] == 1920 and results["delayed"]["unserved_it_kw"] is None
  assert trials["unproved"]["peak"] is None and not results["unproved"]["series"]
  assert report["summary"]["temperature"] == "indeterminate"
  assert {x["last_transition"]["to"] for x in results["delayed"]["exceedances"]} == {"RESTART"}
  assert {x["back_in_band_s"] for x in results["delayed"]["exceedances"]} == {None}
  for k in ("reference", "delayed"):
    assert trials[k]["max_step_difference_k"] < 0.001 and trials[k]["max_residual_kj"] < 1e-5
    assert len(results[k]["history"]) == 2701
    assert results[k]["peak_kw"] <= results[k]["net_kw"]
    assert all(len(row) == 2701 for row in results[k]["series"].values())
  assert "IT16/Rack08" in study.report(results)
  for field in ("unavailable_plants", "terminals"):
    altered = deepcopy(data)
    altered["water"]["cases"]["plant-off:CoolContainer3"][field].clear()
    with pytest.raises(ValueError, match="检修工况"):
      thermal.plant(altered, table, basis["criteria"])

  for mutate, rule in [
    (lambda f: f["system"]["connections"].pop(0), "missing-edge"),
    (lambda f: f["system"]["connections"].append(f["system"]["connections"][0]), "duplicate-edge"),
    (lambda f: f["power"]["trains"]["A"]["terminal_kw"].update(orphan=20), "terminal-scope"),
    (lambda f: f["assets"].pop("IT01/Rack01"), "rack-scope"),
    (lambda f: f["assets"]["IT01/Rack01"].update(guid=f["assets"]["IT02/Rack01"]["guid"]), "duplicate-identity"),
    (lambda f: f["air"]["cases"]["normal"]["pods"]["IT01"]["racks"]["Rack02"].update(sensible_kw=5), "balance"),
  ]:
    copy = deepcopy(data)
    mutate(copy)
    check = capacity(copy, basis["criteria"])
    assert check["status"] == "fail" and rule in {i["check"] for i in check["issues"]}
  proposed = deepcopy(basis)
  proposed["criteria"]["maximum"] = 99
  proposed["items"] = [r for r in proposed["items"] if r["id"] != "OPR"]
  write_json(root / "mdr/transfer.json", proposed)
  changed = cli.replay(root)
  assert changed["summary"]["status"] == "fail" and changed["summary"]["basis_changed"]
  assert changed["register"]["items"]["OPR"]["delivery"] == "missing"
  assert changed["evidence"]["sources"]["secondary"]["detail"]["differences"] == ["maximum"]
  assert changed["summary"]["snapshot"] != counts["snapshot"]
  with pytest.raises(ValueError, match="独立研究基线"):
    original = cli.PINNED
    try:
      cli.PINNED = {**original, "verifiers": "sha256:changed"}
      cli.replay(root)
    finally:
      cli.PINNED = original


def test_frozen_set_and_external_removal(tmp_path, basis):
  assert canonical_digest(basis) == cli.PINNED["contract"]
  assert cli.verifier_digest() == cli.PINNED["verifiers"]
  assert set(row["volume"] for row in basis["items"]) == set(range(1, 13))
  doc = tmp_path / "owner.pdf"
  doc.write_text("signed test material")
  extra = {"owner": {"provider": "owner", "path": doc.name, "sha256": file_digest(doc)}}
  before = register(basis, external_sources(tmp_path, extra))
  assert before["items"]["OPR"]["assessment"] == "pass"
  doc.write_text("different")
  assert register(basis, external_sources(tmp_path, extra))["items"]["OPR"]["assessment"] == "fail"
  doc.unlink()
  after = register(basis, external_sources(tmp_path, extra))
  assert before["due"] == after["due"] == 16
  assert after["items"]["OPR"]["delivery"] == "missing"
  assert after["items"]["F08"]["delivery"] == "future" and "F08" not in after["blocked"]
  delta = impact(before, after)
  assert set(delta["affected"]) == {"OPR", "E10", "D16", "F06", "F08", "ASSET"}
  assert delta["affected"]["D16"]["via"] == ["E10"]
  extra["owner"]["path"] = "../escape"
  with pytest.raises(ValueError, match="路径"):
    external_sources(tmp_path, extra)


@pytest.mark.parametrize("case", ["cycle", "unknown", "duplicate", "missing-owner"])
def test_invalid_register(basis, case):
  item = basis["items"][0]
  if case == "cycle":
    item["depends"] = ["F06"]
  elif case == "duplicate":
    basis["items"].append(item)
  elif case == "unknown":
    item["depends"] = ["unknown"]
  else:
    item["owner"] = ""
  with pytest.raises(ValueError):
    register(basis, {})


def test_sibling_results_and_deletion_appear_in_delta(basis):
  ready = {s: evidence("pass", s, 1) for row in basis["items"] for s in row["sources"]}
  first = register(basis, ready)
  assert not first["blocked"] and first["due"] == 16
  ready.pop("equipment")
  second = register(basis, ready)
  assert second["items"]["CDU"]["delivery"] == "missing"
  assert second["items"]["M018"]["assessment"] == "indeterminate"
  assert second["items"]["CAP"]["assessment"] == "pass"
  assert "MIX" in impact(first, second)["unchanged_inputs"]
  assert set(impact(first, second)["affected"]) == set(impact(second, first)["affected"])


@pytest.fixture
def scenario(basis):
  fixed = {**basis["criteria"], "end_s": 4, "pods": ["IT01", "IT02"]}
  observed = {
    **fixed,
    "series": {f"{pod}/CduA.tcs_supply": [[0, 27, 0.1], [2, 31.8, 0.1], [4, 31, 0.1]] for pod in fixed["pods"]},
  }
  return fixed, observed


@pytest.mark.parametrize(
  ("key", "new"),
  [
    ("maximum", 45),
    ("end_s", 2),
    ("pods", ["IT01"]),
    ("racks", []),
    ("quantity", "mixed_c"),
    ("plant_out", ""),
    ("verifier", "always-succeeds"),
    ("rack_kw", 1),
  ],
)
def test_candidate_cannot_erase_failure(scenario, key, new):
  criteria, observations = scenario
  assert assess_temperature(criteria, observations)["assessment"] == "pass"
  observations["series"]["IT02/CduA.tcs_supply"][2][1] = 34
  attempt = assess_temperature(criteria, observations, proposal={**criteria, key: new})
  assert attempt["raw_status"] == attempt["assessment"] == "fail"
  assert attempt["differences"] == [key]
  assert attempt["first_exceedances"] == [
    {"point": "IT02/CduA.tcs_supply", "time_s": 4, "temperature_c": 34, "error_k": 0.1}
  ]


@pytest.mark.parametrize(
  "case",
  [
    "short",
    "missing",
    "uncertain",
    "position",
    "negative_error",
    "timing",
    "bool",
    "wrong-load",
    "missing-rack",
    "missing-pod",
  ],
)
def test_incomplete_temperature_evidence(scenario, case):
  expected, observed = scenario
  seq = observed["series"]["IT02/CduA.tcs_supply"]
  if case == "short":
    seq.pop()
  elif case == "missing":
    observed["series"].pop("IT02/CduA.tcs_supply")
  elif case == "uncertain":
    seq[1][2] = 0.4
  elif case == "position":
    observed["quantity"] = "mixed_c"
  elif case == "negative_error":
    seq[1][2] = -1
  elif case == "bool":
    seq[1][1] = True
  elif case == "missing-rack":
    observed["racks"] = expected["racks"][:-1]
  elif case == "missing-pod":
    observed["pods"] = ["IT01"]
  elif case == "wrong-load":
    observed["rack_kw"] = 5
  else:
    seq[1][0] = 0
  assert assess_temperature(expected, observed)["raw_status"] == "indeterminate"


def test_pump_inverse_and_unknown():
  pod = {"racks": {"k1": {"flow_m3_s": 0.001}, "k2": {"flow_m3_s": 0.001}}, "cdu_required_kpa": 80}
  curve = {"cdu_reference_flow_l_s": 4, "cdu_shutoff_kpa": 100, "cdu_head_kpa_at_reference_flow": 60}
  assert pump_check(pod, curve, 10)["margin_kpa"] == 0
  assert pump_check(pod, curve, 10)["status"] == "pass"
  assert pump_check(pod, curve, 11)["status"] == "fail"
  assert pump_check(pod, {}, 11)["status"] == "indeterminate"
  assert pump_check(pod, {**curve, "cdu_reference_flow_l_s": 1}, 11)["reason"] == "outside-curve"
  with pytest.raises(ValueError):
    pump_check(pod, {**curve, "cdu_shutoff_kpa": 59}, 11)


def test_real_catalog_at_reference_flow_and_swap():
  lib = read(cli.DEFAULT_PROJECT / "src/selection-library.json")
  values = {"v": {"segment": "s", "model": "065B7440", "dn": 50, "flow_m3_h": 79, "candidate_kpa": 100}}
  assert valve_checks(lib, values)["points"]["v"]["status"] == "pass"
  values["v"]["model"] = "065B7441"
  assert valve_checks(lib, values)["points"]["v"]["status"] == "fail"
  values["v"]["model"] = "unknown"
  assert valve_checks(lib, values)["points"]["v"]["status"] == "indeterminate"


def test_shared_plant_not_saleable_twice():
  zones = [{"id": k, "liquid_kw": 3000, "via": ["common", "reserve", "later"]} for k in ["A", "B"]]
  plants = [
    {"id": "common", "phase": 1, "cooling_kw": 5000, "online": True},
    {"id": "reserve", "phase": 1, "cooling_kw": 5000, "online": False},
    {"id": "later", "phase": 2, "cooling_kw": 1000, "online": True},
  ]
  for zone in zones:
    assert shared_cooling([zone], plants, phase=1)["status"] == "pass"
  both = shared_cooling(zones, plants, phase=1)
  assert both["status"] == "fail" and both["shortfall_kw"] == 1000
  assert both["limited_group"] == ["A", "B"]
  assert both["saturated_shared_plants"] == ["common"]
  assert both["cut_kw"] == 5000
  assert shared_cooling(zones, plants, phase=2)["allocated_kw"] == 6000
  plants[0]["cooling_kw"] = 6000
  assert shared_cooling(zones, plants, phase=1)["shortfall_kw"] == 0
  with pytest.raises(ValueError):
    shared_cooling(zones, plants + [plants[0]], phase=1)
  with pytest.raises(ValueError):
    shared_cooling(zones + [zones[0]], plants, phase=1)
  with pytest.raises(ValueError):
    shared_cooling([{**zones[0], "via": ["unknown"]}], plants, phase=1)


def test_shared_paths_reassign_and_detect_stranded_capacity():
  zones = [{"id": "a", "liquid_kw": 3000, "via": ["p1", "p2"]}, {"id": "b", "liquid_kw": 3000, "via": ["p1"]}]
  plants = [{"id": p, "phase": 1, "cooling_kw": 3000, "online": True} for p in ("p1", "p2")]
  full = shared_cooling(zones, plants, phase=1)
  assert full["status"] == "pass" and full["allocation_kw"]["a"]["p2"] == 3000
  zones[0]["via"] = ["p1"]
  assert shared_cooling(zones, plants, phase=1)["shortfall_kw"] == 3000
  plants[0]["cooling_kw"] = float("nan")
  with pytest.raises(ValueError):
    shared_cooling(zones, plants, phase=1)


def test_current_milestone_keeps_unfulfilled_work(basis):
  earlier = register(basis, {})
  basis["milestone"] = "现场联调"
  now = register(basis, {})
  assert now["due"] == 17
  assert now["items"]["OPR"]["delivery"] == now["items"]["F08"]["delivery"] == "missing"
  assert set(impact(earlier, now)["affected"]) == {"F08", "ASSET"}
  basis["milestone"] = "竣工移交"
  assert register(basis, {})["due"] == 18
  basis["phase"] = "二期"
  assert len(impact(now, register(basis, {}))["affected"]) == 18
  basis["items"][0]["due"] = "不认识的节点"
  with pytest.raises(ValueError, match="交付节点"):
    register(basis, {})


def test_catalog_evidence_from_independent_originals(tmp_path):
  library = read(cli.DEFAULT_PROJECT / "src/selection-library.json")
  digest, docs = catalog_basis(library, tmp_path)
  assert digest == cli.PINNED["catalog"]
  assert docs["VER"]["status"] == docs["DAN"]["status"] == "missing"
  original = tmp_path / docs["VER"]["file"]
  original.write_bytes(b"first revision")
  with pytest.raises(ValueError, match="VER 原件"):
    catalog_basis(library, tmp_path)
  library["documents"]["VER"]["sha256"] = file_digest(original)
  changed, check = catalog_basis(library, tmp_path)
  assert changed != digest and check["VER"]["status"] == "matched"
  assert check["VER"]["manufacturer_confirmation"] is None
  assert check["DAN"]["status"] == "missing"
  library["parts"]["Liebert XDU 1350"][2]["nominal_kw"] += 1
  assert catalog_basis(library, tmp_path)[0] != changed
  library["sources"]["VER"][1] = "https://example.com/current.pdf#page=4"
  with pytest.raises(ValueError, match="页码"):
    catalog_basis(library, tmp_path)
  library["documents"]["VER"]["file"] = "../other.pdf"
  with pytest.raises(ValueError, match="路径"):
    catalog_basis(library, tmp_path)
