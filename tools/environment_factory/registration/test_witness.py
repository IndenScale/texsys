from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import witness as vw  # noqa:E402


def layout():
  return dict(
    matrix_size=dict(rows=3, cols=4),
    layouts=dict(
      staggered=dict(
        layout=[dict(matrix=[r, c], x=c + r * 0.25, y=r) for r, count in enumerate([4, 3, 2]) for c in range(count)]
      )
    ),
  )


def assembly(rows):
  return dict(
    sites={
      str(i): [round(y / vw.DEN) + 11753, 84002 - round(x / vw.DEN)]
      for i, (x, y) in enumerate(vw.coordinates(rows, vw.PITCH))
    },
    ends={str(i): ["A" + str(c), "B" + str(r)] for i, (r, c, *_) in enumerate(rows)},
  )


def test_unlabeled_net_permutation_rotation_and_recalculation():
  dims, options, omitted = vw.layouts(layout())
  (keys,) = options
  assert dims == [3, 4] and not omitted
  board = assembly(keys)
  match = vw.pair(keys, board)
  assert match["stage"] == "coupled" and match["ambiguity"] == 1 and match["transforms"][0]["topology"] == [1]
  assert match["transforms"][0]["turn_clockwise"] == 3
  assert vw.pair(keys, dict(board, sites=dict(list(board["sites"].items())[:-1])))["stage"] == "count"
  altered = deepcopy(board)
  altered["ends"]["0"], altered["ends"]["4"] = altered["ends"]["4"], altered["ends"]["0"]
  assert vw.pair(keys, altered)["reason"] == "different_partition"
  shifted = deepcopy(board)
  shifted["sites"]["1"][1] += 800
  assert vw.pair(keys, shifted)["stage"] == "location"
  mirrored = dict(board, sites={k: [-x, y] for k, (x, y) in board["sites"].items()})
  assert vw.pair(keys, mirrored)["stage"] == "location"
  assert vw.pair(keys, dict(board, ends=None, unresolved="no_copper"))["reason"] == "no_copper"


def test_symmetry_is_recorded_and_missing_declarations_retained():
  config = layout()
  keys = config["layouts"]["staggered"]["layout"][:4]
  config["layouts"] = {"line": dict(layout=keys)}
  (_, entries, _) = vw.layouts(config)
  (rows,) = entries
  pair = vw.pair(rows, assembly(rows))
  assert pair["ambiguity"] == 2
  keys[0]["matrix"] = keys[1]["matrix"]
  assert vw.layouts(config)[2] == {"line": "nonunique_firmware_address"}
  keys[0]["matrix"] = [0, 0]
  keys[1]["r"] = 30
  assert vw.layouts(config)[2] == {"line": "rotated_key"}
  with pytest.raises(vw.Missing, match="firmware_warnings"):
    vw.layouts(dict(config, parse_warnings=1))
  with pytest.raises(vw.Missing, match="unknown_matrix"):
    vw.layouts(dict(layouts={}))


def test_assignment_edge_exact_fractions_and_collisions():
  nominal = [(0, 0), (20000 * vw.DEN, 0)]
  for d, valid in [(999, True), (1000, True), (1001, False), (2000, False)]:
    observed = [(154000, -4800), (174000 + d, -4800)]
    assert (vw.exact(nominal, observed) is not None) == valid
    assert (vw.independent(nominal, observed) is not None) == valid
  assert vw.exact([(0, 0), (0, 0)], [(10, 0), (-10, 0)]) is None


def test_bound_csv_and_cross_projection_coordinates():
  part = dict(ref="SW1", part="SW_TEST", value="TEST", x_um=10001, y_um=13000, side="F.Cu", angle=90)
  data = (",".join(vw.COLUMNS) + "\nSW1,TEST,SW_TEST,10.0006,-13,-270,top\n").encode()
  assert vw.site(part, vw.table(data)) == [10001, 13000]
  with pytest.raises(vw.Missing, match="pos_coordinate"):
    vw.site(part, vw.table(data.replace(b"-13", b"13")))
  with pytest.raises(vw.Missing, match="missing_or_repeated"):
    vw.site(part, vw.table(data + data.splitlines()[-1]))
  with pytest.raises(vw.Missing, match="identity"):
    vw.site(part, vw.table(data.replace(b"top", b"bottom")))
  with pytest.raises(vw.Missing, match="invalid_position"):
    vw.site(part, vw.table(data.replace(b"10.0006", b"nan")))
  with pytest.raises(vw.Missing, match="unknown_pos"):
    vw.table(data.replace(b"PosX", b"PosY"))
  with pytest.raises(vw.Missing, match="angle"):
    vw.site(dict(part, angle=91), vw.table(data))


def test_all_numbered_switches_must_be_projected():
  raw = dict(
    status="pass", matrix={"switches": ["SW1", "SW2", "SW3"]}, placement=[dict(ref="SW" + str(i)) for i in range(1, 5)]
  )
  with pytest.raises(vw.Missing, match="partial_key_index"):
    vw.footprint(raw, b"")
  assert vw.same([[0, 0], [0, 1], [1, 0]], [["y", "a"], ["y", "c"], ["x", "a"]]) == [0]
  assert not vw.same([[0, 0], [0, 1], [1, 0]], [["y", "a"], ["x", "c"], ["x", "a"]])
