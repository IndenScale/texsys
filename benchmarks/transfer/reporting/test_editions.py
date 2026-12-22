"""Small offline regressions for source membership, protocol errors, history, and target closure."""

from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import directories as d  # noqa:E402
import directory_history as prior  # noqa:E402
import editions as editions  # noqa:E402
import requests_report as target  # noqa:E402
from trials import Evidence  # noqa:E402


def test_no_partial_credit_from_worker_timeout():
  t = Evidence()
  name = "guides-005"
  batch = t.read(d.SOURCE + "initial/prior/" + name + ".json")
  group = list(batch["results"])
  prior.interrupted(batch, group)
  batch["results"][group[0]]["tasks"] = ["unverified"]
  with pytest.raises(ValueError):
    prior.interrupted(batch, group)


def test_target_preserves_antecedents():
  t = Evidence()
  cfg = t.read(target.ROOT + "method.json", target.METHOD)
  shard = "first-000"
  proof = t.read(target.ROOT + "same/shards/" + shard + ".json")
  old = t.read(d.SOURCE + "run/shards/" + shard + ".json", proof["source"])

  def ready(run):
    return target.controls(run, cfg["goals"]["joint"], old, cfg, "same")

  rec = proof["results"]["joint"]
  assert len(ready(rec)) == 1
  for key in ("central", "dualfeed"):
    damaged = deepcopy(rec)
    damaged["scope"]["support"].remove(key)
    with pytest.raises(ValueError):
      ready(damaged)
  rec["readings"]["outline"] = 0
  with pytest.raises(ValueError):
    ready(rec)


def test_exclusion_is_not_a_success():
  case = Evidence().read(editions.ROOT + "replay/second.json", editions.REPLAY)
  trace = next(r for r in case["scopes"]["joint"]["tasks"].values() if r["matches"])["matches"][0]
  turns = [row for channel in trace["channels"].values() for row in channel]
  assert sum(editions.confirm_turn(r, r) for r in turns) == 1
  invalid = next(r for r in turns if r["status"] == "protocol")
  valid = next(r for r in turns if "new" in r)
  with pytest.raises(ValueError):
    editions.confirm_turn(dict(invalid, new=valid["new"]), invalid)
  with pytest.raises(ValueError):
    editions.confirm_turn(dict(valid, response=invalid["response"]), valid)
  shifted = deepcopy(valid)
  shifted["new"]["gap"] = 100
  with pytest.raises(ValueError):
    editions.confirm_turn(shifted, valid)


def test_remove_related_historical_turns():
  t = Evidence()
  part = "second"
  meta = t.read(editions.ROOT + part + ".json", editions.END)
  data = t.read(editions.ROOT + "replay/second.json", editions.REPLAY)["scopes"]["central"]
  member = next(r for r in data["tasks"].values() if r["matches"])
  match = member["matches"][0]
  m = t.read(editions.ROOT + "replay/method.json", editions.HISTORY)
  key = match["group"]
  config = {"inputs": {key: m["inputs"][key]}}
  records = t.read(editions.ROOT + "collection/second/central/record.json")["stamp"]["entries"]
  book = editions.history(t, config)["central"]
  data["counts"]["prior_tasks"] = len(book)

  def run():
    return editions.verify_replay(
      data, book, {v["task"]: v for v in records.values()}, meta["scopes"]["central"]["forms"]
    )

  assert run()["restored"] == 3
  member["matches"].clear()
  with pytest.raises(ValueError, match="Omitted history"):
    run()
