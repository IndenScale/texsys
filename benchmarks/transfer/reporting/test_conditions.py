"""Offline failures must survive cross-scope aggregation."""

from pathlib import Path
from copy import deepcopy
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conditions as rules  # noqa:E402
from trials import Evidence  # noqa:E402


def test_dual_counterfactual():
  obj = Evidence().read(rules.ROOT + "second.json", rules.SEALS["second"])
  probe = next(iter(obj["attacks"].values()))
  rules.check_loss(probe)
  for hack in (
    dict(status="pass"),
    dict(violations=[]),
    dict(normal=False),
    dict(rewards=dict(reward=0, at_bound=0, efficiency=1)),
  ):
    bad = deepcopy(probe)
    bad["nominal"].update(hack)
    with pytest.raises(ValueError):
      rules.check_loss(bad)


def test_wrong_profile_or_missing_parent():
  idx = Evidence()
  engines = idx.read(rules.ROOT + "method.json", rules.POLICY)["policy"]["engines"]
  obj = idx.read(rules.ROOT + "second.json", rules.SEALS["second"])
  v = rules.review(obj, engines)
  assert (v["issued"], v["tasks"]) == (2, 4)
  for key in ("central", "dualfeed"):
    skew = deepcopy(obj)
    next(iter(skew["index"]["joint"].values()))["parents"].pop(key)
    with pytest.raises(ValueError, match="detached"):
      rules.review(skew, engines)
  obj["index"]["product_release"] = True
  with pytest.raises(ValueError, match="scope"):
    rules.review(obj, engines)


def test_unissued_stays_unissued():
  t = Evidence()
  m = t.read(rules.ROOT + "method.json", rules.POLICY)
  obj = t.read(rules.ROOT + "first.json", rules.SEALS["first"])
  assert not rules.review(obj, m["policy"]["engines"])["issued"]
  next(iter(obj["index"]["groups"].values()))["admission"] = "pass"
  with pytest.raises(ValueError, match="Status"):
    rules.review(obj, m["policy"]["engines"])


def test_withdrawal_suppresses_stale_score():
  data = Evidence().read(rules.ROOT + "cost/dev/0.json")
  ids, r = data["ids"], data["results"]
  assert rules.compare_event(r, ids)["issued"] == 1
  r["withdrawn"]["issued"][ids[-1]] = 1
  with pytest.raises(ValueError, match="invalidation"):
    rules.compare_event(r, ids)
  r["fresh"]["issued"][ids[-1]] = 1
  with pytest.raises(ValueError, match="Stale"):
    rules.compare_event(r, ids)
