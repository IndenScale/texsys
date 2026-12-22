"""Changing a candidate, ledger status, or submission coverage must invalidate the control claim."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strategy_ledger import arc, join_action, strategy_identity  # noqa:E402


def row(k=0, q=0.8):
  return dict(
    candidate=arc.pin({"plan": [k]}) if k is not None else None,
    status="pass" if q else "indeterminate",
    rewards=dict(at_bound=int(q == 1), reward=int(q > 0), efficiency=q),
    decision=arc.pin("d"),
    merit=arc.pin("m"),
  )


def test_single_missing_changed_and_repeated():
  cases = {i: row() for i in range(10)}
  classify = lambda: strategy_identity.profile(cases, True)  # noqa:E731
  assert classify()["screen"]
  cases[0] = row(1, 1)
  assert classify()["shape"] == "varying" and not classify()["screen"]
  cases[0] = row(None, 0)
  assert classify()["shape"] == "partial" and classify()["conditional"] == 0.8
  cases[0] = row(0, 0)
  assert classify()["screen"] and classify()["passed"] == 9
  cases[1] = row(0, 0)
  assert not classify()["screen"] and classify()["optimal"] == 0
  assert strategy_identity.profile({1: row()}, True)["shape"] == "singleton"
  assert strategy_identity.profile({1: row(None, 0)}, False)["shape"] == "empty"
  assert strategy_identity.profile(cases, False)["conditional"] is None
  assert not strategy_identity.profile({i: row(q=0.7999) for i in range(8)}, True)["screen"]


@pytest.mark.parametrize(
  "bad",
  [
    {},
    {1: row(None)},
    {1: dict(row(), candidate="unknown")},
    {1: row(q=float("nan"))},
    {1: dict(row(), rewards=dict(reward=1, at_bound=1, efficiency=0.5))},
  ],
)
def test_incomplete_or_malformed(bad):
  with pytest.raises(ValueError):
    strategy_identity.profile(bad, True)


def test_related_actions_and_verdict():
  r = row()
  upstream = dict(r, choice={"plan": [0]})
  del upstream["candidate"]
  assert join_action(r, upstream, True, False) == r
  with pytest.raises(ValueError):
    join_action(r, dict(upstream, choice={"plan": [1]}), True, False)
  with pytest.raises(ValueError):
    join_action(r, dict(upstream, merit="another"), True, False)
  brief = dict(status="pass", digest=r["decision"], rewards=r["rewards"])
  assert join_action(brief, dict(r, reward=1), True, True)["candidate"] == r["candidate"]
  with pytest.raises(ValueError):
    join_action(brief, dict(r, reward=1, decision=arc.pin("d2")), True, True)
