"""The first causal split is measured before later differences can hide it."""

from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stability_trials as st  # noqa:E402

FIELDS = ("request", "response", "finish", "decoder", "candidate", "judgement", "feedback")


def one():
  return dict.fromkeys(FIELDS, "same")


@pytest.mark.parametrize("key", FIELDS)
def test_first_difference(key):
  rows = [one(), one(), one()]
  changed = deepcopy(rows)
  changed[1][key] = "different"
  changed[2]["request"] = "different"
  assert st.difference(rows, changed)["event"] == key
  assert st.difference(rows, changed)["at"] == 2


def test_length_and_identity():
  assert st.difference([one()], [one()]) == {"event": "none"}
  assert st.difference([one()], [one(), one()])["event"] == "length"


def test_bound_to_choice():
  memo = {}
  record = dict(status="fail", decision="a", merit="b", rewards={}, gap=None, value=None, issue=None, failed=[])
  st.add(memo, "q", "a", record)
  st.add(memo, "q", "b", dict(record, status="pass"))
  st.add(memo, "q", "a", dict(**record, seconds=3))
  with pytest.raises((ValueError, RuntimeError, AssertionError)):
    st.add(memo, "q", "a", dict(record, status="pass"))


def test_cross_repeat_denominators():
  rows = [
    dict(history={k: dict(record=dict(rewards=dict(reward=v))) for k, v in zip(st.rep.NAMES, vals, strict=True)})
    for vals in [(1, 1, 1), (1, 0, 1), (0, 0, 0), (0, 1, 0)]
  ]
  assert st.variability(rows, "reward") == dict(all=1, any=3, changed=2, distribution={"0": 1, "1": 1, "2": 1, "3": 1})
