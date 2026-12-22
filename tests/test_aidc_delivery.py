"""Reference arithmetic, negative controls and locked end-to-end delivery."""

from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
import struct
import sys
from zipfile import ZipFile

import pytest

from project_process import checkout_cached_example
from texsys.evidence import canonical_digest, file_digest, write_json

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
try:
  import pack_aidc_demo
  from aidc_delivery.books import render_atlas, render_book
  from aidc_delivery.bundle import DEFAULT_PROJECT, MARKER, _print, _print_atlas, deliver, location, read, reset, verify
  from aidc_delivery.construction import schedule, site_box, usd_projection
  from aidc_delivery.geometry import geometry
  from aidc_delivery.modules import fit_margins
  from aidc_delivery.options import compare
  from aidc_delivery.phasing import SCENE, phase
  from aidc_delivery.printed import _audit, printed_evidence
  from aidc_delivery.selection import coupling_comparison, equipment_index, upright_replacement, valve_comparison, _wet_exposures
  from aidc_delivery.transient import simulate
finally:
  sys.path.pop(0)


@pytest.fixture
def source():
  return read(DEFAULT_PROJECT / "src/delivery.json")


def test_archive_preserves_reviewed_files_and_rejects_changes(tmp_path, monkeypatch):
  path = tmp_path / "manifest.json"
  archive = tmp_path / "demonstration.zip"
  movie = tmp_path / "installation.mp4"
  movie.write_bytes(b"sample")
  guide = tmp_path / "index.html"
  files = {}
  for name in ("drawings.pdf", "calculations.pdf", "index.html"):
    (tmp_path/name).write_bytes(name.encode())
    files[name] = file_digest(tmp_path/name)
  write_json(path, {"snapshot": "abc", "files": files})
  stamp = file_digest(path)
  with pytest.raises(ValueError, match="清单发生变化"):
    pack_aidc_demo.pack(tmp_path, archive, "older")
  assert pack_aidc_demo.pack(tmp_path, archive, stamp) == 5
  with ZipFile(archive) as saved:
    assert saved.read("delivery/index.html") == guide.read_bytes()
    assert saved.read("delivery/manifest.json") == path.read_bytes()
  original = file_digest(archive)
  monkeypatch.setattr(pack_aidc_demo, "movie_snapshot", lambda _: "old")
  with pytest.raises(ValueError, match="版本不同"):
    pack_aidc_demo.pack(tmp_path, archive, stamp, movie)
  guide.write_text("changed")
  with pytest.raises(ValueError, match="解压摘要"):
    pack_aidc_demo.pack(tmp_path, archive, stamp)
  assert file_digest(archive) == original
  guide.write_text("index.html")
  monkeypatch.setattr(pack_aidc_demo, "movie_snapshot", lambda _: "abc")
  assert pack_aidc_demo.pack(tmp_path, archive, stamp, movie) == 6
  with ZipFile(archive) as saved:
    assert saved.read("installation.mp4") == movie.read_bytes()
  del files["drawings.pdf"]
  write_json(path, {"snapshot": "def", "files": files})
  with pytest.raises(ValueError, match="--pdf"):
    pack_aidc_demo.pack(tmp_path, archive, file_digest(path))


def test_pdf_readback_contract_and_page_errors():
  first = (419.8, 297.1, bytes([0, 255]))
  other = (420, 297, bytes([255, 0]))
  good = _audit("drawings.pdf", [first, other], 2, (420, 297))
  assert good["pages"] == 2 and good["max_dimension_error_mm"] == .2
  for failure, second in [
    ("纸幅", (297, 420, b"1")), ("纸幅", (420, 298, b"1")),
    ("纸幅", (float("nan"), 297, b"1")), ("重复", first),
    ("空白", (420, 297, b"")), ("空白", (420, 297, bytes([255, 255]))),
  ]:
    with pytest.raises(ValueError, match=failure):
      _audit("drawings.pdf", [first, second], 2, (420, 297))
  with pytest.raises(ValueError, match="页数"):
    _audit("drawings.pdf", [first], 2, (420, 297))


def test_partial_print_and_damaged_receipt_cannot_replace_or_remove_files(tmp_path):
  directory = location(tmp_path)
  directory.mkdir(parents=True)
  pdf = directory / "drawings.pdf"
  pdf.write_bytes(b"%PDF-placeholder")
  data = {"schema": MARKER, "files": {pdf.name: file_digest(pdf)}, "printing": {pdf.name: {}}}
  write_json(directory/"manifest.json", {**data, "digest": canonical_digest(data)})
  with pytest.raises(ValueError, match="同时提供"):
    reset(tmp_path)
  write_json(directory/"manifest.json", {**data, "digest": "corrupted"})
  with pytest.raises(ValueError, match="清单"):
    reset(tmp_path)
  assert pdf.read_bytes() == b"%PDF-placeholder"


@pytest.mark.e2e
@pytest.mark.skipif(sys.platform != "darwin", reason="打印与回读仅支持 macOS Google Chrome")
def test_google_chrome_print_and_quartz_readback(tmp_path):
  sheets = {}
  for key, position in [("main", 12), ("section", 205)]:
    svg = tmp_path / (key+".svg")
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297">'
                   f'<rect x="{position}" y="30" width="160" height="225" fill="#036d71"/></svg>')
    sheets[key] = {"title": key, "drawing_number": key, "file": svg.name}
  page = dict(title="切换容量", discipline="电气", sheet="main", references=[], boundary="试排",
              pending=["现场待核"], calculations=[("出力余量", "毛功率减去风机和设施耗功", 4.0, "kW")])
  (tmp_path/"calculations.html").write_text(render_book([page], sheets, {}, "test"))
  (tmp_path/"drawings.html").write_text(render_atlas(sheets))
  _print(tmp_path, "calculations")
  _print_atlas(tmp_path, sheets, batch_size=1)
  result = printed_evidence(tmp_path, {"chapters": 1, "drawings": 2})
  assert result["drawings.pdf"]["pages"] == 2
  assert result["calculations.pdf"]["paper_mm"] == [297, 210]
  with pytest.raises(ValueError, match="应为"):
    printed_evidence(tmp_path, {"chapters": 1, "drawings": 1})
  (tmp_path/"drawings.pdf").unlink()
  with pytest.raises(ValueError, match="缺少原件"):
    printed_evidence(tmp_path, {"chapters": 1, "drawings": 2})


def parameters():
  return dict(critical_kw=120, load_kw=100, design_kw=190, fixed_kw=165, cop=4, nameplate_kw=220,
              radiator_kw=10, battery_kwh=12, installed_cooling_kw=200, cw_ceiling_kw=250, water_kj_k=1250,
              volumetric_kj_m3_k=4000, flowing_volume_m3=.3125,
              setpoint_c=20, limit_c=28, engine_derate=0, stress_derate=.15)


def test_mixed_loop_against_integral_storage_and_source_replacement(source):
  cfg = {**source["transient"], "duration_s": 600}
  cases = simulate(parameters(), cfg)["cases"]
  nominal = cases["transfer"]
  # 100 kW for 45+12 s followed by a 20 s triangle, 1000 kJ/K effective water.
  assert nominal["peak_c"] == pytest.approx(26.7)
  assert nominal["peak_s"] == 77
  assert nominal["blackout_limit_s"] == pytest.approx(58)
  assert nominal["required_storage_factor"] == pytest.approx(6700/8000)
  assert cases["derating"]["blackout_limit_s"] is None
  assert nominal["recovered_s"] is not None
  assert nominal["battery_margin_s"] == pytest.approx(279)
  assert nominal["error_k"] < 1e-8 and abs(nominal["energy_residual_kj"]) < 1e-6
  assert nominal["status"] == "pass"
  assert cases["delay"]["first_hot_s"] == 80.25
  assert "FWS-HOT" in cases["delay"]["violations"]
  assert {"GEN-NET", "NO-RECOVERY"} <= set(cases["derating"]["violations"])
  assert "UPS-END" in simulate({**parameters(), "battery_kwh": 1}, cfg)["cases"]["transfer"]["violations"]
  reduced = simulate(parameters(), {**cfg, "effective_water_fraction": .4})["cases"]["transfer"]
  assert reduced["peak_c"] == pytest.approx(33.4)
  assert reduced["status"] == "fail"


def test_inverse_bounds_against_forward_recovery_and_unavailable_plant(source):
  cfg = {**source["transient"], "duration_s": 600}
  model = parameters()
  delayed = simulate(model, cfg)["cases"]["combined"]["sizing"]
  assert delayed["min_effective_m3"] == pytest.approx(26200 / (8*4000))
  assert delayed["min_nominal_m3"] == pytest.approx(26200 / (8*4000*.8))
  assert delayed["added_nominal_m3"] == pytest.approx(delayed["min_nominal_m3"] - .3125)
  c = delayed["required_cooling_kw"]
  assert c * (348 - c / 10) == pytest.approx(60000)
  assert delayed["min_gross_kw"] * .85 - 10 == pytest.approx(165 + c/4)
  # Re-run above and below the inverse estimate. Additional water alone cannot clear the heat.
  v = delayed["min_nominal_m3"] * 1.01
  wet = {**model, "flowing_volume_m3": v, "water_kj_k": v * 4000}
  assert simulate(wet, cfg)["cases"]["combined"]["recovered_s"] is None
  for delta in (-.5, .5):
    test = {**wet, "nameplate_kw": delayed["min_gross_kw"] + delta}
    case = simulate(test, cfg)["cases"]["combined"]
    assert (case["recovered_s"] is not None) == (delta > 0)
    assert case["first_hot_s"] is None
  limited = simulate({**model, "cw_ceiling_kw": 140}, cfg)["cases"]["combined"]["sizing"]
  assert limited["governing"] == "cooling" and limited["min_gross_kw"] is None
  off = simulate({**model, "stress_derate": 1}, cfg)["cases"]["combined"]["sizing"]
  assert off["governing"] == "unavailable" and off["added_gross_kw"] is None
  with pytest.raises(ValueError, match="水热容"):
    simulate({**model, "water_kj_k": 1400}, cfg)


@pytest.mark.parametrize(("key", "value"), [
  ("time_step_s", 0), ("effective_water_fraction", 1.01), ("duration_s", 6),
  ("base_blackout_s", -2), ("ramp_s", float("nan")), ("sample_s", 1.111),
  ("stress_blackout_s", True), ("ride_through_fraction", float("inf")),
])
def test_reject_bad_limits(source, key, value):
  with pytest.raises(ValueError):
    simulate(parameters(), {**source["transient"], key: value})
  del source["transient"][key]
  with pytest.raises(KeyError):
    simulate(parameters(), source["transient"])


def test_precedence_shared_crew_and_schedule_change(source):
  cfg = source["construction"]
  baseline = schedule(cfg)
  assert baseline["deadline_margin_days"] > 0
  work = baseline["activities"]
  assert work["witness"]["finish"] == baseline["duration_days"]
  assert "witness" in baseline["critical"]
  assert work["standby"]["start"] >= work["plant"]["finish"]
  assert work["supply"]["start"] >= work["standby"]["finish"]
  for item in work.values():
    assert item["float_days"] >= 0
    for p in item["predecessors"] + item["resource_predecessors"]:
      assert work[p]["finish"] <= item["start"]
  delayed = deepcopy(cfg)
  delayed["activities"][0][3] += 30
  assert schedule(delayed)["duration_days"] == baseline["duration_days"] + 30
  bad = deepcopy(cfg)
  next(r for r in bad["activities"] if r[0] == "energize")[4].remove("hydro")
  with pytest.raises(ValueError, match="hydro"):
    schedule(bad)
  bad = deepcopy(cfg)
  bad["activities"][0][4].append("witness")
  with pytest.raises(ValueError, match="成环"):
    schedule(bad)
  with pytest.raises(ValueError):
    schedule({**cfg, "activities": cfg["activities"][:-1]})


def test_valve_swap_at_reference_flow_and_catalog_holes():
  lib = read(DEFAULT_PROJECT / "src/selection-library.json")
  cfg = {"spine": "065B7445"}
  network = {"segments": {"S1": {"type": "spine", "valves": ["A"]}},
             "valves": {"A": {"normally_open": True, "minor_k": .16, "segment": "S1"}}}
  state = {"fluid": {"density_kg_m3": 1000},
           "pipes": {"S1": {"flow_m3_s": -121.2/3600, "velocity_m_s": 2, "isolated": False}}}
  v = valve_comparison(network, state, cfg, lib)["A"]
  assert v["candidate_kpa"] == pytest.approx(1)
  assert v["delta_kpa"] == pytest.approx(.68)
  assert v["spare"] == "065B7579"
  assert valve_comparison(network, state, {"spine": "065B7444"}, lib)["A"]["candidate_kpa"] > 1
  with pytest.raises(KeyError):
    valve_comparison(network, state, {"spine": "unknown"}, lib)
  lib["valve_family"]["variants"][5][2] = 0
  with pytest.raises(ValueError):
    valve_comparison(network, state, cfg, lib)


def test_water_above_power_and_temporal_projection():
  from pxr import Usd
  box = {"id": "pan", "layer": "power", "min": [0,0,0], "max": [2,2,2], "activity": "supply",
         "day": 2, "guid": "X"}
  pipe = {**box, "layer": "return", "id": "R1", "min": [1,1,4], "max": [6,2,4.2], "day": 4}
  assert _wet_exposures([box, pipe]) == [["R1", "pan"]]
  assert not _wet_exposures([box, {**pipe, "min": [2,1,4]}])
  stage = Usd.Stage.CreateInMemory()
  assert stage.GetRootLayer().ImportFromString(usd_projection({"shapes": [box, pipe], "duration_days": 6}))
  obj = stage.GetPrimAtPath("/Facility/Object_00001")
  assert obj.GetAttribute("texsys:object").Get() == "R1"
  assert obj.GetAttribute("visibility").Get(3) == "invisible"
  assert obj.GetAttribute("visibility").Get(4) == "inherited"


def test_full_scene_retimes_without_unhiding_or_replacing_native_geometry(tmp_path):
  from pxr import Usd, UsdGeom
  scene = Usd.Stage.CreateInMemory()
  scene.SetDefaultPrim(UsdGeom.Xform.Define(scene, "/AIDC").GetPrim())
  UsdGeom.SetStageMetersPerUnit(scene, 1)
  UsdGeom.SetStageUpAxis(scene, UsdGeom.Tokens.z)
  rack = UsdGeom.Cube.Define(scene, "/AIDC/ITPods/IT01/Equipment/Rack01/Cabinet")
  rack.GetSizeAttr().Set(1.91)
  hidden = UsdGeom.Xform.Define(scene, "/AIDC/FWSIsolation")
  hidden.CreateVisibilityAttr("invisible")
  UsdGeom.Cube.Define(scene, "/AIDC/FWSIsolation/Valve")
  original = tmp_path / SCENE
  original.parent.mkdir(parents=True)
  original.write_text(scene.GetRootLayer().ExportToString())
  digest = file_digest(original)
  plan = {"duration_days": 9, "activities": {"survey": {"first_date": "2027-01-01"},
          "pods": {"start": 2, "finish": 5}, "water": {"start": 5, "finish": 7}},
          "lifts": {"IT01": {"day": 3}}, "ifc_tasks": {"R": "pods"}}
  data = {"pod-layout": {"pods": {"IT01": {}}},
          "ifc-map": {"objects": {"R": {"identity": "asset/IT01/Rack01"}}}}
  config = {"install_by_system": {"FWSIsolation": "water"}}
  phase(tmp_path, data, config, plan, "test")
  assert plan["installation"]["primitives"] == 2 and plan["installation"]["visible_at_end"] == 1
  first = file_digest(tmp_path/"installation.usda")
  plan["lifts"]["IT01"]["day"] = 5
  phase(tmp_path, data, config, plan, "second")
  assert file_digest(original) == digest and file_digest(tmp_path/"installation.usda") != first
  changed = Usd.Stage.Open(str(tmp_path/"installation.usda"))
  obj = changed.GetPrimAtPath(rack.GetPath())
  assert obj.GetAttribute("size").Get() == 1.91 and obj.GetAttribute("texsys:ifcGuid").Get() == "R"
  assert UsdGeom.Imageable(obj).ComputeVisibility(4) == "invisible"
  assert UsdGeom.Imageable(obj).ComputeVisibility(5) == "inherited"
  assert UsdGeom.Imageable(changed.GetPrimAtPath("/AIDC/FWSIsolation/Valve")).ComputeVisibility(9) == "invisible"
  plan["shapes"] = [{"guid": "R", "id": "asset/IT01/Rack01", "layer": "rack"}]
  mesh = geometry(tmp_path, plan)
  assert mesh["objects"] == [["asset/IT01/Rack01", "R", "pods", "rack", 5]]
  vertices = list(struct.iter_unpack("<3f4B2H", b64decode(mesh["vertex"])))
  assert len(vertices) == 8 and len(set(v[:3] for v in vertices)) == 8
  for xyz in vertices:
    assert [abs(v) for v in xyz[:3]] == pytest.approx([.955]*3)
    assert xyz[6:] == (mesh["layers"].index("rack"), 5, 1)
  assert len(b64decode(mesh["triangles"])) == 12 * 3 * 4
  assert len(b64decode(mesh["edges"])) == 12 * 2 * 4
  plan["installation"]["visible_at_end"] = 2
  with pytest.raises(ValueError, match="可见模型"):
    geometry(tmp_path, plan)
  with pytest.raises(ValueError, match="缺少工序"):
    phase(tmp_path, data, {"install_by_system": {}}, plan, "test")
  plan["lifts"]["IT01"]["day"] = 6
  with pytest.raises(ValueError, match="日期越界"):
    phase(tmp_path, data, config, plan, "test")
  plan["ifc_tasks"]["R"] = "water"
  with pytest.raises(ValueError, match="IFC 工序"):
    phase(tmp_path, data, config, plan, "test")


def test_component_and_assembly_have_distinct_bom_and_ifc_identities():
  bounds = {"minimum_m": [0, 0, 0], "maximum_m": [.8, 1.2, 2.2]}
  top = {**bounds, "ports_m": {}, "module": "@pkg/modules/it-container/it-container.sdl.json"}
  rack = {**bounds, "ports_m": {"supply": [.1, .1, 2.2]}, "family": "liquid-cooled-rack", "document": "rack"}
  model = {"layout": {"objects": {"IT01": top}},
           "pod-layout": {"pods": {"IT01": {"local_equipment": {"Rack01": rack}}}},
           "ifc-map": {"objects": {"P": {"identity": "asset/IT01", "ifc_class": "IfcElementAssembly"},
                                   "R": {"identity": "asset/IT01/Rack01", "ifc_class": "IfcFurniture",
                                         "geometry": dict(bounds)}}},
           "bom": {"items": [{"id": "IT01/Rack01/Frame"}, {"id": "IT01/Rack010"}, {"id": "Feed"}]}}
  plan = {"shapes": [{"guid": "R", "day": 32}], "ifc_tasks": {"P": "pods", "R": "pods"}}
  assets, items = equipment_index(model, plan)
  assert assets["IT01/Rack01"]["items"] == ["IT01/Rack01/Frame"]
  assert items["IT01/Rack01/Frame"]["guid"] == "R"
  assert items["IT01/Rack010"]["guid"] == "P"
  assert items["Feed"]["relationship"] == "unplaced"
  assert assets["IT01/Rack01"]["day"] == 32 and assets["IT01"]["day"] is None
  rack["maximum_m"] = [.9, 1.2, 2.2]
  with pytest.raises(ValueError, match="安装包络"):
    equipment_index(model, plan)
  del model["ifc-map"]["objects"]["R"]
  with pytest.raises(ValueError, match="IFC 映射"):
    equipment_index(model, plan)


def test_ordered_fit_margins_exclude_interchange_without_rotation():
  assert fit_margins([.8, 1.2, 2.2], [.6, 1.2, 2.495]) == [200, 0, -295]
  assert fit_margins([.8, 1.2, 2.5], [.6, 1.2, 2.495]) == [200, 0, 5]
  assert fit_margins([1, 2, 3], [2, 1, 3]) == [-1000, 1000, 0]
  for part in ([], [1, 2], [1, 1, -1], [True, 2, 3], [1, float("nan"), 3]):
    with pytest.raises(ValueError):
      fit_margins([1, 2, 3], part)


def test_replacement_must_fit_both_axes_at_the_same_door():
  pod = {"doors": {"wide": {"clear_height_m": 2.17, "clear_width_m": 1.1},
                   "tall": {"clear_height_m": 2.4, "clear_width_m": .65}},
         "local_equipment": {"R1": {"family": "liquid-cooled-rack", "dimensions_m": [.8,1.2,2.2]}}}
  result = upright_replacement({"H": pod})["H/R1"]
  assert result["upright"] == "excluded" and result["best_margin_mm"] == -30
  pod["doors"]["tall"]["clear_width_m"] = .9
  updated = upright_replacement({"H": pod})["H/R1"]
  assert updated["best_door"] == "tall" and updated["upright"] == "pending"
  pod["doors"].clear()
  with pytest.raises(ValueError, match="门洞"):
    upright_replacement({"H": pod})


def test_pod_shell_uses_published_frame():
  part = {"minimum_m": [1, 3, 0], "maximum_m": [2, 5, 3]}
  pose = {"rotation_deg": 90, "origin_m": [10, 20, 1]}
  assert site_box(part, pose) == ([5, 21, 1], [7, 22, 4])
  assert site_box(part, {**pose, "rotation_deg": 180}) == ([8, 15, 1], [9, 17, 4])
  with pytest.raises(ValueError):
    site_box(part, {**pose, "rotation_deg": 45})


def test_quick_disconnect_pressure_is_per_parallel_path_and_includes_both_legs():
  rack = {"flow_m3_s": 1.14/3600, "equipment_drop_parts_kpa": {"quick_disconnect_pair_drop": 2}}
  case = {"available_side": "A", "racks": {"R1": dict(rack)}}
  data = {"cases": {"normal": {"pods": {"pod": case}}},
          "sides": {"pod": {"A": {"required_duty": {"racks": {"R1": rack}}}}}}
  lib = {"UQD04": {"kv_m3_h": 1.14, "coefficient_basis": "test"}}
  trials = coupling_comparison(data, lib, [1, 10, 20], 24)
  assert [r["candidate_pair_kpa"] for r in trials] == pytest.approx([200, 2, .5])
  assert trials[-1]["delta_kpa"] == pytest.approx(-1.5)
  for bad in ([], [0], [25], [1,1], [2.5]):
    with pytest.raises(ValueError):
      coupling_comparison(data, lib, bad, 24)
  rack["flow_m3_s"] /= 2
  with pytest.raises(ValueError, match="设计流量"):
    coupling_comparison(data, lib, [10], 24)


@pytest.fixture
def yard_study(source):
  raw = read(DEFAULT_PROJECT / "src/generator-yard.json")
  lib = read(DEFAULT_PROJECT / "src/selection-library.json")
  parts = lib["parts"]
  ref = raw["reference"]
  parts[ref["model"]] = ["MTU", "柴油机", {**ref, **lib["yard_rating"]}, "test"]
  cases = {side+str(i): dict(train=side, running=side+str(3-i), usable_l=10340, required_h=12)
           for side in ("A", "B") for i in (1, 2)}
  p = dict(critical_kw=2144, load_kw=1440, design_kw=2771, fixed_kw=2771-1440/5.5, cop=5.5,
           nameplate_kw=2880, radiator_kw=105, battery_kwh=600, installed_cooling_kw=2000, cw_ceiling_kw=2300,
           water_kj_k=5*4171.64, volumetric_kj_m3_k=4171.64, flowing_volume_m3=5,
           setpoint_c=20, limit_c=28, engine_derate=0, stress_derate=.01)
  original = simulate(p, {**source["transient"], "duration_s": 1200})
  rain = {k: dict(capacity_m3=46.39, rain_m3=q, prior_m3=1.5, spill_m3=12.1, remaining_m3=32.79-q)
          for k, q in {"shorter": 10, "longer": 24.24}.items()}
  fuel = {"family_assumptions": {"containment": {"minimum_remaining_storage_m3": .35}},
          "day_tanks": {k: {"gross_l": 412.8} for k in cases}}
  return dict(cae=original, yard={"reference": ref, "power_and_fuel_cases": cases, "rain_cases": rain}, fuel=fuel,
              electrical=raw["electrical"], parts=parts, spec=source["resilience"])


def test_duty_storage_and_parallel_margin_are_independent(yard_study):
  study = yard_study
  original = deepcopy(study)
  rows = {r["id"]: r for r in compare(**study)["trials"]}
  assert original == study
  assert rows["yard"]["peak_c"] == study["cae"]["cases"]["combined"]["peak_c"]
  assert "NO-RECOVERY" in rows["storage"]["blockers"]
  assert rows["storage"]["power_margin_kw"] == pytest.approx(-24.8)
  alt = rows["standby"]
  assert alt["power_margin_kw"] == pytest.approx(292)
  assert alt["average_margin_kw"] == pytest.approx(-156)
  assert alt["steady_fraction"] == pytest.approx(.89875)
  assert alt["duty_violations"] == ["平均负载率", "恒定负荷"]
  assert alt["required_fuel_l"] == 9816 and alt["status"] == "excluded"
  assert rows["pair"]["new_positions_per_train"] == 1 and "FWS-HOT" in rows["pair"]["blockers"]
  assert rows["pair_storage"]["fuel_margin_l"] == -6892
  assert rows["pair_storage"]["blockers"] == ["额定储油"]
  joint = rows["joint"]
  assert joint["positions_per_train"] == 3 and joint["required_fuel_l"] == 17232
  assert joint["fuel_margin_l"] == 1108 and joint["extra_nominal_m3"] == pytest.approx(14.376)
  assert joint["recovered_s"] is not None and joint["peak_c"] < 28
  assert joint["storm"] == "longer" and joint["min_extra_spill_m3"] == pytest.approx(8.4128)
  assert joint["upper_containment_margin_m3"] == pytest.approx(-.2128)
  assert joint["blockers"] == ["事故池容积"]
  assert rows["joint_basin"]["upper_containment_margin_m3"] == pytest.approx(1.7872)
  assert rows["joint_basin"]["status"] == "pending" and not rows["joint_basin"]["blockers"]
  study["spec"].update(annual_runtime_h=501, extra_buffers=1, extra_usable_fuel_l_per_train=6891)
  changed = {r["id"]: r for r in compare(**study)["trials"]}
  assert "年运行时长" in changed["standby"]["duty_violations"]
  assert "FWS-HOT" in changed["joint"]["blockers"] and changed["joint"]["fuel_margin_l"] == -1
  assert changed["joint"]["upper_containment_margin_m3"] > 0
  # Annual hours are a shared input. All physical results for the unchanged 3F yard stay identical.
  assert changed["yard"] == {**rows["yard"], "annual_runtime_h": 501}


def test_incomplete_or_incompatible_equipment_is_rejected(yard_study):
  incompatible = deepcopy(yard_study)
  incompatible["yard"]["rain_cases"]["longer"]["rain_m3"] += .01
  with pytest.raises(ValueError, match="水量不闭合"):
    compare(**incompatible)
  incompatible["fuel"]["day_tanks"].clear()
  with pytest.raises(ValueError, match="日用箱"):
    compare(**incompatible)
  for change in [{"voltage_v": 11000}, {"max_average_fraction": 1.1}, {"constant_load_allowed": 1}]:
    study = deepcopy(yard_study)
    study["parts"][study["spec"]["substitute"]][2].update(change)
    with pytest.raises(ValueError):
      compare(**study)
  yard_study["yard"]["power_and_fuel_cases"]["A1"]["running"] = "A1"
  with pytest.raises(ValueError, match="退出"):
    compare(**yard_study)
  del yard_study["parts"][yard_study["spec"]["substitute"]][2]["annual_h_cap"]
  with pytest.raises(KeyError):
    compare(**yard_study)


@pytest.mark.e2e
def test_real_package_stale_evidence_and_rebuild(tmp_path):
  root = checkout_cached_example(tmp_path, DEFAULT_PROJECT, REPO, "facility", warm_targets=("review-package",))
  summary = deliver(root)
  assert summary["status"] == "pass" and summary["engineering_acceptance"] == "pending-responsible-review"
  assert summary["chapters"] == 14 and summary["drawings"] == 108 and summary["cad"] == 6
  directory = location(root)
  timetable = read(directory/"construction.json")["data"]["installation"]
  assert timetable["primitives"] == summary["phased_primitives"] == 6952
  assert timetable["systems"] == 27 and timetable["visible_at_end"] == 4544
  assert timetable["linked_ifc_objects"] == 495
  assert (directory/"installation.usda").is_file() and (directory/"installation.csv").is_file()
  stamp = read(directory/"manifest.json")["snapshot"]
  scenarios = read(directory/"transient.json")["data"]["cases"]
  assert scenarios["transfer"]["power_margin_kw"] == pytest.approx(4)
  assert scenarios["derating"]["power_margin_kw"] == pytest.approx(-24.8)
  assert scenarios["delay"]["status"] == "fail"
  assert scenarios["combined"]["sizing"]["added_gross_kw"] > 0
  assert scenarios["combined"]["sizing"]["added_nominal_m3"] > 0
  assert (directory/"sizing.csv").is_file()
  options = read(directory/"transient.json")["data"]["options"]["trials"]
  assert len(options) == 7 and (directory/"alternatives.csv").is_file()
  assert all(t["status"] != "pass" for t in options)
  assert next(t for t in options if t["id"] == "standby")["average_margin_kw"] == -156
  assert next(t for t in options if t["id"] == "joint")["upper_containment_margin_m3"] < 0
  practice = read(directory/"assurance.json")["data"]["practice"]
  assert next(r for r in practice if r["id"] == "GEN-DUTY")["findings"] == ["MTU 20V4000 DS4000 3D"]
  selected = read(directory/"selection.json")["data"]
  assert len(selected["valves"]) == 44
  assert len(selected["coupling_study"]) == 128 * 4 * 2
  assert sum(a["family"] == "liquid-cooled-rack" for a in selected["assets"].values()) == 128
  assert selected["assets"]["IT01/Rack01"]["day"] is not None
  assert selected["replacement"]["IT01/Rack01"]["best_margin_mm"] == -30
  assert selected["replacement"]["IT01/CduA"]["upright"] == "pending"
  assert selected["item_index"]["PowerPathA/Ups1"]["asset"] == "PowerPathA"
  assert set(selected["item_index"]) == {item["id"] for item in selected["items"]}
  rack = selected["assets"]["IT01/Rack01"]
  assert selected["item_index"]["IT01/Rack01/Frame"]["guid"] == rack["guid"]
  assert selected["assets"]["IT01/CduA"]["parameters"]["nameplate_capacity"]["value"] == 120
  assert (directory/selected["modules"][rack["module"]]["exports"]["geometry"]).is_file()
  assert {tuple(x["margin_mm"]) for x in selected["compatibility"]} >= {(200, 0, -295), (0, -400, -700)}
  assert any(x["status"] == "excluded" and x["model"] == "Liebert XDU 1350" for x in selected["substitutions"])
  assert read(directory/"assurance.json")["data"]["decision"] == "pending-responsible-review"
  assert "/*DATA*/" not in (directory/"index.html").read_text()
  assert summary == verify(root)
  target = root / "src/delivery.json"
  cfg = json.loads(target.read_text())
  cfg["construction"]["assumed_lift_limit_kg"] = 20000
  write_json(target, cfg)
  with pytest.raises(ValueError, match="变化"):
    verify(root)
  assert deliver(root)["status"] == "fail"
  assert read(directory/"manifest.json")["snapshot"] != stamp
  asset = directory / "calculations.json"
  original = asset.read_bytes()
  asset.write_text("{}")
  with pytest.raises(ValueError):
    verify(root)
  with pytest.raises(ValueError):
    reset(root)
  manifest_path = directory / "manifest.json"
  manifest = read(manifest_path)
  original_manifest = manifest_path.read_bytes()
  manifest["files"][asset.name] = file_digest(asset)
  manifest.pop("digest")
  write_json(manifest_path, {**manifest, "digest": canonical_digest(manifest)})
  with pytest.raises(ValueError, match="重放"):
    verify(root)
  asset.write_bytes(original)
  manifest_path.write_bytes(original_manifest)
  reset(root)
  assert not directory.exists() and (root/"src/system.sdl.json").is_file()
