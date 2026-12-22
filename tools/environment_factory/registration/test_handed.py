from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handed as h  # noqa:E402


def board():
  posts = {"SW1": [200, 200], "SW2": [19250, 200], "SW3": [200, 19250]}
  parts = [dict(ref=k, side="F.Cu", pads=[["1", "return"], ["2", "n" + k]]) for k in posts]
  parts.append(dict(ref="U", side="F.Cu", pads=[[str(i), "n" + k] for i, k in enumerate(posts)] + [["r", "return"]]))
  ipc = dict(
    revision="C",
    components=[[p["ref"], p["side"]] for p in parts],
    edges={p["ref"]: deepcopy(p["pads"]) for p in parts},
  )
  return dict(
    matrix=dict(ok=True, direct=True, invalid={}, switches=list(posts)), export={"code": 0}, ipc=ipc, placement=parts
  ), posts


def firmware():
  return dict(
    matrix_size=dict(rows=2, cols=2),
    matrix_pins={"direct": [["A", "B"], ["C", None]]},
    layouts={
      "all": {"layout": [dict(matrix=[0, 0], x=0, y=0), dict(matrix=[0, 1], x=1, y=0), dict(matrix=[1, 0], x=0, y=1)]}
    },
  )


def test_star_has_individual_channels_and_independent_export():
  doc, posts = board()
  star = h.common(doc, posts)
  assert star["common"] == "return" and len(star["independent"]) == 3
  m = firmware()
  dims, options, _ = h.v.layouts(m)
  boards = {"sha": dict(sites=posts, star=star, ends=None)}
  ok = h.admitted(m, options, boards, dims)
  assert ok["compatible"] and ok["items"][0]["circuit"] == "direct"
  assert h.admitted(m, options, dict(boards, duplicate=boards["sha"]), dims)["withheld"] == ["full"]
  m["matrix_pins"]["direct"][0][1] = "A"
  assert not h.admitted(m, options, boards, dims)["compatible"]
  doc["placement"][1]["pads"][1][1] = "nSW1"
  with pytest.raises(h.Outside, match="ipc_terminal_disagreement"):
    h.common(doc, posts)
  doc["ipc"]["edges"]["SW2"][1][1] = "nSW1"
  with pytest.raises(h.Missing, match="not_direct"):
    h.common(doc, posts)


def test_absent_downstream_copper():
  doc, posts = board()
  doc["placement"][-1]["pads"].pop(0)
  with pytest.raises(h.Missing, match="floating"):
    h.common(doc, posts)


def test_split_has_two_distinct_physical_roles():
  _, posts = board()
  m = firmware()
  m.update(
    split={"enabled": True}, matrix_size={"rows": 4, "cols": 2}, matrix_pins=dict(rows=["a", "b"], cols=["c", "d"])
  )
  row = m["layouts"]["all"]["layout"]
  row.extend([dict(matrix=[2 + r, c], x=6 + x, y=y) for r, c, x, y in [(0, 0, 0, 0), (0, 1, 1, 0), (1, 1, 1, 1)]])
  dims, options, _ = h.v.layouts(m)
  full = dict(
    left=dict(sites=posts, ends={"SW1": ["r", "a"], "SW2": ["r", "b"], "SW3": ["s", "a"]}),
    right=dict(sites=dict(posts, SW3=[19250, 19250]), ends={"SW1": ["r", "a"], "SW2": ["r", "b"], "SW3": ["s", "b"]}),
  )
  lone = h.admitted(m, options, {"left": full["left"]}, dims)
  # A congruent drawing in both orientations must not be inferred to supply both parts.
  assert not lone["compatible"]
  result = h.admitted(m, options, full, dims)
  assert not result["compatible"] and set(result["withheld"]) == {"left", "right"}
  m["matrix_size"]["rows"] = 5
  with pytest.raises(h.Missing, match="unbalanced"):
    h.split_views(m, next(iter(options)))


def test_confirmed_split_without_rotation_ambiguity_and_one_side_only():
  keys = [(r, c, c * 10000, r * 10000, 10000, 10000) for r, c in [(0, 0), (0, 1), (0, 2), (1, 0)]]
  right = [(r + 2, c, x + 60000, y, 10000, 10000) for r, c, x, y, *_ in keys[:3]]
  m = dict(
    split={"enabled": True}, matrix_size=dict(rows=4, cols=3), matrix_pins=dict(rows=["x", "y"], cols=["a", "b", "c"])
  )

  def attach(points):
    return dict(
      sites={str(i): [19050 * c, 19050 * r] for i, (r, c, *_) in enumerate(points)},
      ends={str(i): [str(r), str(c + 100)] for i, (r, c, *_) in enumerate(points)},
    )

  options = {tuple(keys + right): ["row"]}
  parts = dict(left=attach(keys), right=attach(right))
  both = h.admitted(m, options, parts, [4, 3])
  assert both["compatible"] and {r["role"] for r in both["items"]} == {"left", "right"}
  only = h.admitted(m, options, dict(left=parts["left"]), [4, 3])
  assert not only["compatible"] and only["items"][0]["role"] == "left"
  assert not h.admitted(m, options, dict(left=parts["left"], other=parts["left"]), [4, 3])["items"]
