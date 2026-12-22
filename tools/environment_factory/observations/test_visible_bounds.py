from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import visible_bounds as view  # noqa:E402


@pytest.mark.parametrize(
  "bad",
  [
    (-367, 213, -355, 221),
    (-0.01, 12, 15, 20),
    (15, 0, 15, 25),
    (0, 0, 200.001, 19),
    (0, 0, 10, 101),
    (12, 0, 13, float("inf")),
    (15, 10, 10, 20),
    (18, float("nan"), 19, 22),
  ],
)
def test_hidden_cannot_become_visible_by_clipping(bad):
  assert not view.admissible((200, 100), bad)


def test_both_projections_must_fit_and_be_rasterizable():
  def row(box):
    return SimpleNamespace(anchors=lambda: [SimpleNamespace(box=(1, 1, 4, 4)), SimpleNamespace(box=box)])

  edge = row((0, 0, 200, 100))
  shifted = row((0.3, 0, 200.3, 100))
  assert view.inspect(edge, shifted, (200, 100), (201, 100)) == []
  assert view.inspect(edge, shifted, (200, 100), (200, 100)) == [
    dict(lane="secondary", anchor=1, box=[0.3, 0, 200.3, 100], extent=[200, 100])
  ]
  assert not view.admissible((7600, 7500), (1, 1, 7000, 140))
  assert not view.admissible((4000, 4000), (1, 1, 3500, 900))
  assert not view.admissible((7900, 7900), (5700, 300, 5800, 310))
  assert view.admissible((7900, 7900), (330, 320, 482, 335))
