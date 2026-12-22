"""DC05 双柜试配的可证伪条件。覆盖锁、原件、物理守恒、图模回读和重放。"""

import csv
import json
from math import fsum, isclose, sqrt, pi
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture
def inputs():
  from unit_design import basis
  from mdr.register import read

  cfg = read(basis.DEFAULT / "src/design.json")
  cat = read(basis.DEFAULT / "src/catalog.json")
  parent = read(basis.row.DEFAULT / "src/derived-design.json")
  return parent, cfg, cat, basis.comparison(basis.DEFAULT, cfg, cat)


def test_heat_ledger_and_scenarios(inputs):
  from unit_design.study import evaluate

  parent, cfg, cat, ref = inputs
  d = evaluate(*inputs)
  assert d["screen"] == "pass" and d["verified_service_kw"] is None and not d["engineering_release"]
  assert ref["cooler"]["available_kw"] == pytest.approx(1728)
  assert ref["conflicts"]["cdu_kg"] == {"SL70618_ATS": 891, "pdk_estimate": 780}
  assert ref["conflicts"]["liquid_fraction"] == {"generic": 0.98, "LP2527": 0.96}
  assert cat["coupler"]["half"]["mate"] is None
  for mode, t in d["trials"].items():
    assert len(t["cases"]) == 4 and set(t["cases"].values()) == {"pass"}
    liquid = 172.8 if mode == "catalog" else 162
    for r in t["racks"].values():
      assert r["kw"] == 180 and r["liquid_kw"] == pytest.approx(liquid)
      assert r["gpu_stress_kw"] == 115.2 and r["gpu_count"] == 72
      assert r["flow_lpm"] == pytest.approx(liquid * 60 / (1.015 * 3.92 * 12))
    for rail, p in t["power"].items():
      q = t["heat"][rail]
      assert len(p["circuits"]) == 8 and 0 < p["wire_loss_kw"] < 0.4 and p["output_current_margin_a"] > 0
      assert p["kva"] == pytest.approx(sqrt(3) * 0.48 * p["phase_a"])
      assert p["input_kw"] == pytest.approx(360 + sum(p["aux_kw"].values()) + p["wire_loss_kw"] + p["ups_loss_kw"])
      assert q["cdu_duty_kw"] == pytest.approx(2 * liquid + 13.7)
      assert p["input_kw"] == pytest.approx(q["plant_kw"] + 8)
      assert q["room_kw"] / cfg["water"]["air_chiller_cop"] == pytest.approx(p["aux_kw"]["air_chiller"])
      assert abs(q["residual_kw"]) < 1e-9 and abs(p["air_power_residual_kw"]) < 1e-9
      assert 2 < p["iterations"] < 12
    for h in t["hydraulic"].values():
      assert h["node_residual_lpm"] < 1e-10 and h["actual_flow_lpm"] is None
      assert h["total_lpm"] == pytest.approx(2 * liquid * 60 / (1.015 * 3.92 * 12))
      for lane in h["lanes"].values():
        assert lane["required_kpa"] + lane["balancing_kpa"] == pytest.approx(180)
        assert len(set(lane["path"])) == len(lane["path"])
        assert lane["pipe_kpa"] == pytest.approx(sum(h["segments"][k]["kpa"] for k in lane["path"]))


def test_outages_and_threshold_are_not_total_flow_checks(inputs):
  from unit_design.study import evaluate

  t = evaluate(*inputs)["trials"]["catalog"]
  for cdu in ("XDU-01", "XDU-02"):
    scenarios = t["challenges"]
    assert scenarios[cdu + "/heavy-65"]["minimum_margin_kpa"] > 10
    assert scenarios[cdu + "/heavy-70"]["minimum_margin_kpa"] < -10
    assert scenarios[cdu + "/heavy-90"]["minimum_margin_kpa"] is None
    assert scenarios[cdu + "/heavy-90"]["peak_lpm"] > 189
    for lane in range(1, 3):
      threshold = t["pressure_brackets"][cdu + f"/L{lane}"]
      assert 0.674 < threshold["last_pass"] < threshold["first_pressure_failure"] < 0.677
      assert threshold["first_pressure_failure"] - threshold["last_pass"] < 1e-6
      for rack in t["racks"]:
        loss = scenarios[cdu + f"/loss-{rack}-L{lane}"]
        assert loss["status"] == "fail" and loss["failures"] == [f"above-catalog-flow:{rack}/L{3 - lane}"]
        assert loss["total_lpm"] == pytest.approx(t["hydraulic"][cdu]["total_lpm"])
        assert loss["peak_lpm"] == pytest.approx(217.15089977)


def test_installed_quantity_and_impact(inputs):
  from unit_design.study import evaluate, perturb

  before = evaluate(*inputs)
  lay, asm = before["layout"], before["assembly"]
  assert not lay["failures"] and not asm["failures"] and len(asm["points"]) == 30
  assert len(lay["pipes"]) == 22 and len(asm["pieces"]) == 34
  assert len(lay["supports"]) == 24 and len(asm["hardware"]) == 120
  assert asm["gross_m"] == pytest.approx(61.407)
  assert asm["net_m"] == pytest.approx(asm["gross_m"] - 8 * 0.12 - 4 * 0.18)
  for edge, item in lay["pipes"].items():
    parts = [p for p in asm["pieces"].values() if p["edge"] == edge]
    valves = [p for p in asm["valves"].values() if p["edge"] == edge]
    assert isclose(fsum(p["length_m"] for p in parts) + fsum(p["face_to_face_m"] for p in valves), item["length_m"])
    if item["role"] == "header":
      supports = [s for s in lay["supports"].values() if s["parent"] == edge]
      assert fsum(s["weight_n"] - 55 for s in supports) == pytest.approx(item["wet_kg"] * 9.80665)
  rack = lay["floor"]["SU1-RK01"]
  assert rack["unspread_kpa"] > 13.5 > rack["assumed_uniform_kpa"]
  assert rack["known_subtotal_kg"] == pytest.approx(882.78)
  assert rack["reaction_verification"] is None
  _, after, change = perturb(*inputs, before)
  assert change["after"] == "fail" and after["screen"] == "fail"
  assert set(change["changed"]) == {"water", "material", "cases"} and change["delta_wet_kg"] < 0
  assert before["screen"] == "pass" and inputs[1]["water"]["pipe"]["rack"]["od_mm"] == 33.7


@pytest.mark.parametrize(
  "case,expected",
  [
    ("common", "common-source"),
    ("temp", "air-temperature-or-cop"),
    ("cross", "temperature-cross"),
    ("ambient", "dry-cooler-approach"),
    ("capacity", "room-capacity"),
    ("hot", "heat-rejection"),
    ("filter", "filtration"),
    ("voltage", "supply-class"),
    ("gauge", "static-gauge-budget"),
    ("door", "door:SU1-RK01"),
    ("anchor", "hanger:"),
    ("collision", "clash:"),
    ("load", "floor:"),
  ],
)
def test_negative(inputs, case, expected):
  from unit_design import basis, study

  parent, cfg, cat, _ = inputs
  w, e, m = cfg["water"], cfg["electric"], cfg["placement"]
  if case == "common":
    e["external"]["B"][2] = "RPP-A"
  if case == "temp":
    w["air_chilled_supply_c"] = 24
  if case == "cross":
    w["primary_delta_k"] = 21
  if case == "ambient":
    w["ambient_dry_c"] = 30
  if case == "capacity":
    w["air_capacity_kw"] = 31
  if case == "hot":
    w["stage_heat_rejection_kw"] = 402
  if case == "filter":
    w["secondary_filter_um"] = 100
  if case == "voltage":
    e["nominal_v"] = 415
  if case == "gauge":
    w["fill_return_kpag"] = 350
  if case == "door":
    m["rack_exit"]["opening_x_m"] = [3.2, 5]
  if case == "anchor":
    w["anchor_rating_n"] = 5
  if case == "collision":
    cfg["positions"]["UPS-B"]["xy_m"] = [6.6, 2]
  if case == "load":
    m["rack_combined_mass_allowance_kg"] = 2400
  d = study.evaluate(parent, cfg, cat, basis.comparison(basis.DEFAULT, cfg, cat))
  assert d["screen"] == "fail" and not d["engineering_release"]
  errors = d["layout"]["failures"] + d["assembly"]["failures"]
  for trial in d["trials"].values():
    for domain in ("power", "heat", "hydraulic"):
      errors.extend(f for case in trial[domain].values() for f in case.get("failures", []))
  assert any(f.startswith(expected) for f in errors)


def test_no_phantom_curve_and_no_silent_fallback(inputs):
  from unit_design import basis, study
  from unit_design.energy import feeder
  from unit_design.hydraulic import assess, requests, interpolate, loss
  from unit_design.layout import route

  parent, cfg, cat, _ = inputs
  assert feeder(45, 480, 0.98, 5)["reason"] == "no-voltage-root"
  assert feeder(45, 480, 1, 0.02)["end_v"] == pytest.approx((480 + sqrt(480**2 - 4 * 0.02 * 45000)) / 2)
  assert interpolate([[1, 7], [2, 1]], 0.99) is None
  with pytest.raises(ValueError):
    interpolate([[2, 7], [2, 1]], 1)
  cfg["water"]["ambient_dry_c"] = 14
  ref = basis.comparison(basis.DEFAULT, cfg, cat)
  assert ref["cooler"]["available_kw"] is None
  assert study.evaluate(parent, cfg, cat, ref)["screen"] == "indeterminate"
  layout = route(parent, cfg, cat)
  pipe = next(iter(layout["pipes"].values()))
  fluid = parent["hydraulic_network"]["fluid"]
  lpm = 3000 * fluid["viscosity_pa_s"] * pi * pipe["hydraulic_section"]["inside_m"] / 4 / fluid["density_kg_m3"] * 60000
  assert loss(pipe, lpm, fluid, 0.045)["kpa"] is None
  cat["cdu"]["curve"]["points"] = cat["cdu"]["curve"]["points"][5:]
  r = assess(parent, layout, cfg, cat, requests(parent, cat), "XDU-01")
  assert r["status"] == "indeterminate" and r["filtered_curve_kpa"] is None


@pytest.mark.parametrize("split", [[0.3, 0.6], [], [1.2, -0.2], [True, 0], {"SU1-RK01": [0.5, 0.5]}, [1]])
def test_split_integrity(inputs, split):
  from unit_design.study import evaluate

  inputs[1]["water"]["rack_split"] = split
  with pytest.raises(ValueError):
    evaluate(*inputs)


def test_lock_and_record_integrity(inputs, tmp_path):
  from unit_design import basis

  _, _, cat, _ = inputs
  tmp = tmp_path.resolve()
  assert basis.sources(cat, tmp)["status"] == "indeterminate"
  (tmp / "lp2527.pdf").write_bytes(b"wrong")
  assert basis.sources(cat, tmp)["status"] == "fail"
  project = tmp / "test-unit"
  shutil.copytree(basis.DEFAULT, project)
  for file in ("texsys.lock", "src/catalog.json", "mdr/unit.json"):
    path = project / file
    old = path.read_bytes()
    path.write_bytes(old.replace(b"189,", b"250,") if file.startswith("src") else old + b" ")
    with pytest.raises(ValueError):
      basis.snapshot(project, tmp)
    path.write_bytes(old)
  (project / "src/design.json").write_text('{"schema":1,"schema":1}')
  with pytest.raises(ValueError, match="重复键"):
    basis.snapshot(project, tmp)


@pytest.mark.e2e
def test_bundle_isolated_parent_and_replay(tmp_path):
  from mdr.register import read

  directory = tmp_path / "proof"

  def run(mode):
    process = subprocess.run(
      ["uv", "run", "--locked", "tools/verify_aidc_unit.py", mode, str(directory)],
      cwd=ROOT,
      capture_output=True,
      check=False,
      text=True,
      timeout=180,
    )
    assert process.returncode == 3, (process.stdout, process.stderr)
    return json.loads(process.stdout)

  result = run("--output")
  assert result["original"] == "fail" and result["screen"] == "pass" and result["status"] == "indeterminate"
  assert (
    result["verified_service_kw"] is None and not result["engineering_release"] and result["failed_challenges"] == 22
  )
  assert read(directory / "parent.json")["allocation"]["unallocated_kw"] == 3240
  assert run("--verify")["replay"] == "identical"
  doc = read(directory / "ifc-check.json")
  assert doc["geometry_checked"] == 176 and doc["connections_checked"] == 68
  assert doc["status"] == "pass" and doc["port_uses"]["SU1-RK02"] == 4
  assert doc["classes"]["IfcPipeSegment"] == 34 and doc["classes"]["IfcValve"] == 12
  plan = ElementTree.parse(directory / "M-01.svg").getroot()
  assert plan.get("width") == "420mm" and "SU1-RK01" in set(plan.itertext())
  with (directory / "materials.csv").open(encoding="utf-8-sig") as stream:
    rows = list(csv.DictReader(stream))
  assert len(rows) == 206 and len({r["IFC GlobalId"] for r in rows if r["IFC GlobalId"]}) == 188
  assert sum(float(r["数量"]) for r in rows if r["类别"] == "净直管") == pytest.approx(59.727)
  study = read(directory / "trial.json")
  observations = read(directory / "observations.json")["candidates"]
  assert set(observations) == {"pressure", "above-catalog-flow"}
  for mode in observations.values():
    assert mode["level"] == "L4" and not mode["published"] and mode["field_confirmation"] is None
    for obs in mode["observations"]:
      path = obs["counterexample"].split("#/")[1].split("/")
      case = study
      for token in path:
        case = case[token.replace("~1", "/")]
      assert case["status"] == "fail" and len(obs["point_to_valve_guid"]) == 5
      assert set(obs["point_to_valve_guid"].values()) <= {
        r["IFC GlobalId"] for r in rows if r["类别"] in ("调节阀", "隔离阀")
      }
  ledger = read(directory / "mdr.json")
  assert ledger["due"] == 15 and ledger["delivery"]["future"] == 3
  assert ledger["items"]["SPLIT"]["assessment"] == "fail"
  assert ledger["items"]["CAPACITY"]["delivery"] == "missing"
  assert "external:OPR" in ledger["items"]["OPR"]["missing"]
  delta = read(directory / "change.json")["mdr"]
  assert set(delta["unchanged_inputs"]) == {"LOADS", "SOURCE", "OPR", "POWER", "HEAT", "WEIGHT"}
  assert delta["affected"]["HEAD"]["current_assessment"] == "fail"
  assert delta["affected"]["IFC"]["prior_evidence"] == "stale" and "IFC" in delta["affected"]["IO"]["via"]
  (directory / "unit.ifc").write_bytes(b"edited")
  (directory / "report.json").write_text('{"status":"pass"}')
  (directory / "extra").write_text("extra")
  changed = run("--verify")
  assert changed["replay"] == "mismatch" and changed["changed"] == ["extra", "report.json", "unit.ifc"]
