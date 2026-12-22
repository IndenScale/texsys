"""单排空气试验的解析控制、输入边界和伪收敛反例。"""

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.row_air_case import TRIALS, air_input, write_deck  # noqa: E402
from tools.row_air_reference import compare, heat_balance, numbers, residuals, trace  # noqa: E402
from tools.review_row_air import check_decks  # noqa: E402

SRC = ROOT / "examples/aidc-row-study/src"


def inputs():
  return [json.loads((SRC / (name + ".json")).read_text()) for name in ("derived-design", "air-trial")]


def test_heat_is_partitioned_by_actual_rack_and_placement(tmp_path):
  doc, cfg = inputs()
  base = air_input(doc, cfg, "source")
  assert base["status"] == "indeterminate" and not base["engineering_release"] and not base["executed"]
  assert [z["heat_w"] for z in base["zones"]] == pytest.approx([18000, 18000])
  assert [z["volume_m3"] for z in base["zones"]] == pytest.approx([1.605, 1.605])
  assert base["probes_m"]["SU1-RK02/intake/1.2"] == pytest.approx([4.0, 1.9, 1.2])
  doc["racks"].reverse()
  doc["racks"][0]["liquid_cooling_fraction"] = 0.8
  first = air_input(doc, cfg, "source")
  assert [z["heat_w"] for z in first["zones"]] == pytest.approx([18000, 36000])
  doc["placements"][1]["origin_m"][0] += 0.1
  second = air_input(doc, cfg, "source")
  assert second["probes_m"]["SU1-RK02/intake/1.2"] == pytest.approx([4.1, 1.9, 1.2])
  assert len({p["input_digest"] for p in (first, second, base)}) == 3
  for i, p in enumerate((base, first, second)):
    write_deck(tmp_path / str(i), p, "medium")
  assert (tmp_path / "0/constant/fvOptions").read_bytes() != (tmp_path / "1/constant/fvOptions").read_bytes()
  assert (tmp_path / "1/system/blockMeshDict").read_bytes() != (tmp_path / "2/system/blockMeshDict").read_bytes()
  assert (tmp_path / "1/0/U").read_bytes() != (tmp_path / "2/0/U").read_bytes()


@pytest.mark.parametrize(
  "defect", ["no-placement", "duplicate", "overlap", "bad-unit", "missing", "nan", "bool", "fraction", "height"]
)
def test_missing_or_invalid_air_basis(defect):
  doc, cfg = inputs()
  if defect == "no-placement":
    doc["racks"][0]["placement_id"] = "elsewhere"
  elif defect == "duplicate":
    doc["placements"].append(doc["placements"][0])
  elif defect == "overlap":
    doc["placements"][1]["origin_m"][0] = 3.5
  elif defect == "bad-unit":
    cfg["parameters"]["supply"]["unit"] = "m³/h"
  elif defect == "missing":
    cfg["parameters"].pop("density")
  elif defect == "nan":
    cfg["parameters"]["intensity"]["value"] = float("nan")
  elif defect == "bool":
    cfg["parameters"]["specific_heat"]["value"] = True
  elif defect == "fraction":
    doc["racks"][1]["liquid_cooling_fraction"] = 1.1
  else:
    cfg["parameters"]["ceiling"]["value"] = 2.5
  with pytest.raises((ValueError, KeyError)):
    air_input(doc, cfg, "a")


def test_return_temperature_is_only_changed_boundary_and_stale_deck_is_rejected(tmp_path):
  plan = air_input(*inputs(), "a")
  for name in TRIALS:
    write_deck(tmp_path / name, plan, name)
  medium = tmp_path / "medium"
  cold = tmp_path / "cold-return"
  changed = [
    p.relative_to(medium).as_posix()
    for p in medium.rglob("*")
    if p.is_file() and p.read_bytes() != (cold / p.relative_to(medium)).read_bytes()
  ]
  assert changed == ["0/T"]
  check_decks(tmp_path, plan)
  (medium / "0/T").write_bytes((cold / "0/T").read_bytes())
  with pytest.raises(ValueError, match="changed solver deck"):
    check_decks(tmp_path, plan)


def test_signed_backflow_and_storage_control():
  # 每秒流出 3 m³、流入 1 m³，分别相对送风升温 3 和 1 K。净焓增 80 W，储热 20 W。
  kwargs = dict(
    mean=[301.0, 302.0],
    mixed=[304.0, 304.0],
    inlet=[-2.0, -2.0],
    outflow=[2.0, 2.0],
    unsigned=[4.0, 4.0],
    initial_k=300.0,
    dt=1.0,
    heat=100.0,
    supply=2.0,
    capacity=10.0,
    volume=2.0,
  )
  exact = heat_balance(**kwargs)
  assert exact["max_imbalance_fraction"] == exact["max_unclosed_fraction"] == 0.0
  assert exact["reverse_volume_m3"] == 2 and exact["net_advected_j"] == 160 and exact["storage_j"] == 40
  # 若忽略首次的反流热量，末步即使抵消误差也要保留首次失衡。
  wrong = heat_balance(**(kwargs | {"mixed": [304.5, 303.5]}))
  assert wrong["unclosed_j"] == 0 and wrong["max_unclosed_fraction"] == pytest.approx(0.1)
  assert heat_balance(**(kwargs | {"inlet": [-1.0, -2.0]}))["max_imbalance_fraction"] == 0.5
  with pytest.raises(ValueError):
    heat_balance(**(kwargs | {"unsigned": [1.0, 4.0]}))
  with pytest.raises(ValueError):
    heat_balance(**(kwargs | {"mean": []}))


def test_time_alignment_uses_whole_trace_not_last_snapshot():
  labels = ["one/intake/low", "two/rear/mid"]
  a = [[300, 300], [300, 300]]
  b = [[301, 299], [302, 297], [300, 300], [300, 300]]
  result = compare(a, b, 0.02, 0.01, labels)
  assert result["all"] == {"max_delta_k": 3, "probe": "two/rear/mid", "time_s": 0.02}
  assert result["intake"]["max_delta_k"] == 2
  with pytest.raises(ValueError):
    compare(a, b[:-1], 0.02, 0.01, labels)


@pytest.mark.parametrize(
  "bad", ["0.02 300\n", "0.02 300\n0.02 301\n", "0.02 300\n0.04 nan\n", "0.02 300 301\n0.04 302\n"]
)
def test_no_forged_time_series(tmp_path, bad):
  path = tmp_path / "T"
  path.write_text("# Time\n0.02 300\n0.04 301\n")
  assert trace(path, 2, 0.02, 1) == [[300], [301]]
  path.write_text(bad)
  with pytest.raises(ValueError):
    trace(path, 2, 0.02, 1)


def test_no_success_from_empty_or_truncated_fields_and_solver_exit():
  assert numbers("\n2\n(\n3\n4\n)") == [3, 4]
  for text in ("", "\n0\n(\n)", "\n2\n(3)", "\n2\n(1 inf)"):
    with pytest.raises(ValueError):
      numbers(text)
  with pytest.raises(ValueError, match="missing pressure"):
    residuals("OPENFOAM=2606\nExec   : buoyantBoussinesqPimpleFoam\nTime = 1\nEnd", 1, 1)


@pytest.mark.parametrize("variant", ["exact", "lagged", "swapped", "wrong-temperature", "missing", "bad-mass"])
def test_face_replay_detects_wrong_backflow_even_if_net_heat_is_correct(tmp_path, variant):
  from zipfile import ZipFile
  from tools.row_air_reference import return_trace

  path = tmp_path / "return-faces.zip"
  with ZipFile(path, "x") as z:
    z.writestr("flow/surface/1/phi_patch_hot_return.raw", "# phi FACE_DATA 2\n# x y z phi\n0 0 1 3\n1 0 1 -1\n")
    if variant != "missing":
      # A lagged boundary (304 K instead of 301 K) and a hotter exhaust cancel in the net heat.
      outward, inward = (304, 304) if variant == "lagged" else (303, 301)
      if variant == "wrong-temperature":
        inward = 308
      sample = [f"0 0 1 {outward}", f"1 0 1 {inward}"]
      if variant == "swapped":
        sample.reverse()
      z.writestr("mixed/surface/1/T_patch_hot_return.raw", "# T FACE_DATA 2\n# x y z T\n" + "\n".join(sample) + "\n")

  def replay():
    return return_trace(
      path,
      dt=1.0,
      flow=[3.0 if variant == "bad-mass" else 2.0],
      unsigned=[4.0],
      mixed=[304.0],
      count=2,
      capacity=10.0,
      back_k=301.0,
      initial_k=300.0,
      heat=100.0,
    )

  if variant in ("missing", "bad-mass", "wrong-temperature"):
    with pytest.raises(ValueError):
      replay()
    return
  result = replay()
  assert result["net_advected_j"] == 80
  if variant == "lagged":
    assert result["mismatched_steps"] == 1 and result["first_mismatch_s"] == 1.0
    assert result["peak_face"]["signed_difference_w"] == -30.0
    assert result["mismatched_faces_over_time"] == 1
  else:
    assert result["mismatched_faces_over_time"] == 0 and result["peak_face"] is None


def test_more_pressure_corrections_do_not_change_load_or_time_step(tmp_path):
  plan = air_input(*inputs(), "a")
  for name in ("four-corrections", "short-step"):
    write_deck(tmp_path / name, plan, name)
  a, b = tmp_path / "four-corrections", tmp_path / "short-step"
  changed = [
    p.relative_to(a).as_posix()
    for p in a.rglob("*")
    if p.is_file() and p.read_bytes() != (b / p.relative_to(a)).read_bytes()
  ]
  assert changed == ["system/fvSolution"]
  assert (a / "system/fvSolution").read_text().replace("nOuterCorrectors 4", "nOuterCorrectors 2") == (
    b / "system/fvSolution"
  ).read_text()
