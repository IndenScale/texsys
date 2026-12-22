from copy import deepcopy
import csv
from pathlib import Path

import pytest
from texsys.formal import _load_json
from texsys.sdl_text import parse_sdl_text, json_to_sdl_text
from texsys_electrical.radial import export_radial, project_radial, import_radial

PROJECT = Path(__file__).resolve().parents[1] / "examples/menorca-me1"


def table(key):
  with (PROJECT / "research" / (key + ".csv")).open() as fh:
    return list(csv.DictReader(fh))


@pytest.fixture
def source():
  return _load_json((PROJECT / "src/system.sdl.json").read_text())


def branch(doc, key):
  return next(b for b in doc["components"]["Distribution"]["connections"] if b["id"] == key)


def test_official_inputs_and_back(source):
  nets = [{**c, "board": "CM" + c["net"][1]} for c in table("circuits")]
  doc = import_radial(
    nets,
    table("spans"),
    document="https://www.cime.es/documents/documents/860docpub.pdf",
    behavior="assets/radial.json",
  )
  assert doc == source == parse_sdl_text(json_to_sdl_text(source))
  result = project_radial(doc)
  assert result["assessment"] == "indeterminate"
  assert len(result["circuits"]) == 12 and len(result["spans"]) == 198
  assert sum(r["metres"] for r in result["bom"]) == 5388
  assert sum(r["lamps"] for r in result["summary"]) == 186
  obs = {(r["net"], r["line"]): r for r in table("observed")}
  for item in result["results"]:
    expected = obs[item["net"], item["line"]]
    assert abs(float(expected["amps"]) - item["amps"]) < 0.005
    assert abs(float(expected["volts"]) - item["volts"]) < 0.06
  for actual, expected in zip(result["summary"], nets, strict=True):
    assert actual["design_w"] == pytest.approx(float(expected["source_w"]))


def test_changes_flow_to_paths_and_quantities(source):
  ref = project_radial(source)
  # A leaf edit affects only that leaf and the takeoff of its circuit.
  branch(source, "C22_L8")["parameters"]["length_m"]["value"] += 25
  new = project_radial(source)
  assert new["input_digest"] != ref["input_digest"]
  changed = [(a["net"], a["line"]) for a, b in zip(ref["results"], new["results"], strict=True) if a != b]
  assert changed == [("C22", "8")]
  assert sum(b["metres"] for b in new["bom"]) == 5388 + 25
  branch(source, "C22_L1")["parameters"]["length_m"]["value"] = 3000
  bad = project_radial(source)
  assert bad["assessment"] == "fail"
  assert any(x["rule"] == "voltage_drop" for x in bad["violations"])


@pytest.mark.parametrize(
  "mutation",
  [
    lambda b: b["parameters"]["length_m"].update(unit="s"),
    lambda b: b["parameters"]["length_m"].update(value=0),
    lambda b: b["parameters"]["length_m"].update(state="assumed"),
    lambda b: b["bindings"].update(conductor="Installation"),
    lambda b: b["bindings"].update(installation="unknown"),
    lambda b: b.update({"from": "C11_N1_2.p"}),
    lambda b: b.update({"from": "C22_N2_6.p"}),
  ],
)
def test_reject_unsupported_physical_inputs(source, mutation):
  mutation(branch(source, "C22_L3"))
  with pytest.raises(ValueError):
    export_radial(source)


def test_reject_unassigned_wires(source):
  source["components"]["Distribution"]["nets"]["C11"]["connections"].remove("C11_L17")
  with pytest.raises(ValueError):
    export_radial(source)


def test_branch_swap_changes_analysis(source):
  changed = deepcopy(source)
  a = branch(changed, "C22_L6")
  b = branch(changed, "C22_L8")
  a["to"], b["to"] = b["to"], a["to"]
  one, two = (project_radial(d) for d in (source, changed))
  assert one["bom"] == two["bom"]
  paths = [{s["end"]: s["path"] for s in r["results"] if s["net"] == "C22"} for r in (one, two)]
  assert paths[0]["2.5"] != paths[1]["2.5"]


def test_cross_document_disagreements_are_not_transport_loss(source, monkeypatch):
  monkeypatch.syspath_prepend(str(PROJECT / "research"))
  import study

  receipt, output = study.study(source)
  transport = receipt["transport"]
  assert sum(r["fields"] for r in transport.values()) == 4548
  assert sum(r["blanks"] for r in transport.values()) == 206
  assert all(not r["differences"] for r in transport.values())
  assert not receipt["changed_provenance"]
  assert receipt["release"] == "blocked" and receipt["assessment"] == "indeterminate"
  assert receipt["different"]["panel_w"] == 4 and receipt["different"]["breaking_ka"] == 12
  assert receipt["unknown"]["rcd_a"] == 10
  checks = receipt["by_circuit"]
  assert len(output["drawing"]) == 206
  assert sum(c["matched"] for c in checks) == 196
  assert {c["net"] for c in checks if c["only_drawing"]} == {"C11", "C21", "C51", "C61", "C62"}
  assert {c["net"] for c in checks if c["duplicate_drawing_lines"]} == {"C11", "C51", "C61"}
  assert receipt["baseline"]["detected_rewires"] == receipt["baseline"]["detected_membership"] == 0
  assert receipt["probe"]["detected_rewires"] == receipt["probe"]["detected_membership"] == 12
  assert receipt["residuals"]["thermal_s"]["n"] == 191
  assert receipt["residuals"]["fault_end_a"]["max_abs"] > 760
  residuals = receipt["calibration"]["residuals"]
  assert residuals["fault_end_a"]["n"] == 179 and residuals["fault_end_a"]["max_abs"] < 0.08
  assert residuals["volts"]["max_abs"] < 0.00051
  alt = receipt["variants"]["cable_substitution"]
  assert alt["changed"] == ["C11"] and alt["input_digest"] != receipt["input_digest"]
  assert alt["annex"]["min_end_a"] > 820 and alt["alternative"]["min_end_a"] < 116
  drawn = receipt["variants"]["drawing"]["by_circuit"]
  assert sum(item["metres"] for item in drawn.values()) == 5563
  assert sum(item["lamps"] for item in drawn.values()) == 193
  assert all(item["panel_delta_w"] == 0 for item in drawn.values())
  assert {k: v["bill_delta_lamps"] for k, v in drawn.items() if v["bill_delta_lamps"]} == {"C11": 1, "C12": -1}
  assert source == study.import_design()


def test_reject_drawing_semantic_corruption(monkeypatch):
  monkeypatch.syspath_prepend(str(PROJECT / "research"))
  import views

  doc, _ = views.round_trip()
  for field, change in [
    ("bindings", {"wire": "GG31450V"}),
    ("from", "C11_N1_1.p"),
    ("to", "C21_N1_1.p"),
  ]:
    broken = deepcopy(doc)
    wire = next(b for b in broken["components"]["Record"]["connections"] if b["id"] == "To_C11_NR1")
    wire[field] = change
    with pytest.raises(ValueError):
      views.decode(broken)
  del doc["components"]["Record"]["nets"]["C12"]["parameters"]["panel_w"]
  with pytest.raises(ValueError, match="units"):
    views.decode(doc)
