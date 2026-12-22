"""Adversarial unit checks on synthetic generic matrices and assembly-level bindings."""

from __future__ import annotations

from copy import deepcopy
from itertools import product
from pathlib import Path
import sys
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import device_sources as sources  # noqa:E402
from device_sources import resolve as m, wiring_study as study  # noqa:E402


def sample(offset=0):
  values = {"diode-direction": "col2row"}
  pins = []
  for j, field in enumerate(("row-gpios", "col-gpios")):
    values[field] = []
    for i in range(2):
      address = j * 2 + i
      pin = dict(controller="/device", status="okay", tags=[], parameters=dict(pin=address, flags=j))
      values[field].append(pin)
      pins.append(["/scan", field, i, "/device", address, j])
  mapping = [0, 1, 2, 3, 256, 257, 258, 259]
  settings = {"columns": 4, "rows": 2, "row-offset": 0, "col-offset": offset, "map": mapping}
  board = dict(keys=[[100, 100, k % 4 * 100, k // 4 * 100, 0, 0, 0] for k in range(8)], transform="/map", kscan="/scan")
  nodes = [
    dict(active="okay", path=k, tags=[tag], values=v)
    for k, tag, v in [("/scan", m.MATRIX, values), ("/map", m.TRANSFORM, settings), ("/view", m.LAYOUT, board)]
  ]
  lookup = dict(
    rows=2,
    columns=4,
    col_offset=offset,
    row_offset=0,
    positions=[i + offset if i + offset < 8 else -22 for i in range(8)],
  )
  return dict(
    nodes=nodes,
    layer_sizes={"base": 8},
    status="pass",
    chosen={},
    binary=dict(status="pass", inspected={"/map/map": 8, "/view/keys": 8}),
    host=dict(status="pass", pins=pins, layouts=["/view"], transforms={"/map": lookup}),
  )


def join():
  return m.resolve([m.member(sample()), m.member(sample(2))])


def test_common_transform_distinct_controllers():
  data = join()
  assert data["dimensions"] == [4, 4]
  assert data["sites"] == [[0, 0], [0, 1], [2, 2], [2, 3], [1, 0], [1, 1], [3, 2], [3, 3]]
  geometric = m.shapes(data)
  sources.indexed.kernel.validate(sources.indexed.recipe(geometric))
  assert geometric["variants"][1][0] == [2, 2, 100, 100, 200, 200]
  rule = study.kernel.recipe(m.fixture(data))
  metric, ticket, choices = study.solve(rule)
  assert study.proof.prove(rule, ticket) == metric["value"] == 2
  assert study.proof.calculate(rule, choices["alternative"]) == 3
  ticket["value"] = 3
  with pytest.raises(ValueError):
    study.proof.prove(rule, ticket)


@pytest.mark.parametrize(
  ("path", "replacement", "cause"),
  [
    (["layer_sizes", "base"], 7, "keymap_span"),
    (["chosen"], {m.LAYOUT: "/wrong"}, "layout_selection"),
    (["binary", "inspected", "/map/map"], 7, "binary_map"),
    (["binary", "status"], "fail", "flattened_tree"),
    (["nodes", 1, "values", "columns"], 1, "transform_readback"),
    (["nodes", 1, "values", "map", 0], 256, "duplicate_position"),
    (["nodes", 1, "values", "map", 0], 4, "outside_declared_grid"),
    (["nodes", 0, "active"], "disabled", "missing_scan"),
    (["nodes", 0, "tags"], ["zmk,kscan-composite"], "unsupported_scan"),
    (["nodes", 0, "values", "col-gpios", 0, "status"], "disabled", "disabled_gpio"),
    (["host", "pins", 0, 4], 99, "controller_readback"),
    (["host", "transforms", "/map", "positions", 0], 1, "native_map_disagreement"),
    (["chosen"], {"zmk,matrix-input": "/other"}, "unknown_input_backend"),
    (["host", "status"], "indeterminate", "native_transform"),
    (["status"], "indeterminate", "zephyr_build"),
  ],
)
def test_bad_component(path, replacement, cause):
  specimen = sample()
  parent = specimen
  for key in path[:-1]:
    parent = parent[key]
  parent[path[-1]] = replacement
  with pytest.raises(m.Outside, match=cause):
    m.member(specimen)


def test_compound_contradiction():
  raw = sample()
  raw["nodes"][0]["values"]["row-gpios"][0]["parameters"]["pin"] = 2
  raw["host"]["pins"][0][4] = 2
  with pytest.raises(m.Outside, match="shared_pin"):
    m.member(raw)
  left = m.member(sample())
  with pytest.raises(m.Outside, match="missing_position"):
    m.resolve([left])
  with pytest.raises(m.Outside, match="shared_position"):
    m.resolve([left, left])
  with pytest.raises(m.Outside, match="offset_overrun"):
    m.member(sample(3))
  right = m.member(sample(2))
  right["keys"][0][-1] = 1
  with pytest.raises(m.Outside, match="inconsistent_keys"):
    m.resolve([left, right])


def test_semantic_and_physical_limits():
  d = join()
  original = m.fixture(d)
  d["members"][0]["keys"][0][4] = 2**32 - 100
  with pytest.raises(m.Outside, match="rotated_layout"):
    m.shapes(d)
  assert m.signed(2**32 - 100) == -100
  assert m.fixture(d) == original
  d["members"][0]["keys"] = None
  with pytest.raises(m.Outside, match="missing_physical_keys"):
    m.shapes(d)
  d["members"][0]["kind"] = "direct"
  with pytest.raises(m.Outside, match="direct_unpaired_input"):
    m.fixture(d)
  d = join()
  d["members"][0]["keys"][1][2] = 0
  with pytest.raises(m.Outside, match="overlap"):
    sources.indexed.kernel.validate(sources.indexed.recipe(m.shapes(d)))


def test_changed_inputs_and_permutation():
  base = study.kernel.recipe(m.fixture(join()))
  altered = deepcopy(base)
  altered["study"]["frame_limit"] += 1
  with pytest.raises(m.Outside, match="wrong_limit"):
    study.kernel.validate(altered)
  bad = deepcopy(base)
  bad["observed"]["sites"][2] = [0, 2]
  with pytest.raises(m.Outside):
    study.kernel.validate(bad)
  new = study.kernel.recipe(bad["observed"])
  m0, b0, _ = study.solve(base)
  m1, b1, _ = study.solve(new)
  assert m1["value"] == 3
  assert study.equivalence(new, m1, b1) != study.equivalence(base, m0, b0)
  with pytest.raises(ValueError):
    study.proof.prove(new, b0)
  permuted = deepcopy(base)
  permuted["observed"]["sites"].reverse()
  assert study.equivalence(permuted, m0, b0) == study.equivalence(base, m0, b0)


def test_exhaustive_small_matrix():
  f = m.fixture(join())
  f.update(rows=2, columns=2, sites=[[0, 0], [0, 1], [1, 0], [1, 1]])
  rule = study.kernel.recipe(f)
  for labels in product(range(4), repeat=4):
    plan = list(labels)
    ok = study.challenge.fixture(f, rule["study"], plan)
    checks, quality = study.kernel.assess(rule, plan)
    assert all(v["status"] == "pass" for v in checks) == ok
    assert (quality["value"] if quality else None) == study.proof.calculate(rule, dict(plan=plan))


def test_no_pin_inference_from_side_name():
  driver = sources.Reading("wiring", {}, {"records": {}}, {}, {"entries": {}}, {})
  with pytest.raises(m.Outside, match="partial_or_changed_family"):
    driver.extract_set([])
  with pytest.raises(m.Outside, match="unresolved_local_inputs"):
    m.evidence({"board": "b"}, {"inputs": []}, dict(kind="board", path="d", files={}))
  declaration = dict(labels=["header"])
  options = {"header": dict(targets=[], parts=["part1", "part2"])}
  assert m.project(declaration, options, {}, m.fixture)[2] == {"missing_controller": 1}
