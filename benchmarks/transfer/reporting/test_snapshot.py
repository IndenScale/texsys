"""Regression and negative controls for the evidence ledger."""

from copy import deepcopy
from pathlib import Path
import sys
import json
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshot  # noqa:E402
import trials  # noqa:E402
import controllers  # noqa:E402


@pytest.fixture(scope="module")
def total():
  return snapshot.compile_report()


def test_crosscheck(total):
  data = total["trials"]
  demand = trials.demand
  demand(data["invocations"] == sum(data["observed"].values()), "Uncounted outcomes")
  assert data["invocations"] == sum(r["trials"] for r in data["series"])
  assert all(r["source"] in total["inputs"] and r["n"] >= r["issued"] for r in total["rows"])
  assert total["triads"]["fresh"] < total["triads"]["records"]
  assert total["origin"]["expanded"]["total"] > total["origin"]["expanded"]["verified"]
  assert not total["products_released"]
  assert total["devices"]["phases"]["dev"]["wiring"]["swapped"] > 0
  for state in ("pass", "indeterminate", "fail"):
    assert data["observed"][state] > 0
  assert str(data["invocations"]) in snapshot.results(total).replace(",", "")


@pytest.mark.parametrize("attr", ["n", "classes", "issued", "tasks"])
def test_bad_denominators_rejected(total, attr):
  d = deepcopy(total)
  d["history"][0][attr] = -1
  with pytest.raises(ValueError, match="denominators"):
    snapshot.table(d)


def test_replay_untrusted(total):
  d = deepcopy(total)
  d["trials"]["observed"]["pass"] += 1
  with pytest.raises(ValueError, match="Incomplete reporting"):
    snapshot.results(d)


def test_same_key_tracked(tmp_path):
  evidence = trials.Evidence(tmp_path)
  path = tmp_path / "input.json"
  path.write_text("{}")
  assert not evidence.read("input.json")
  path.write_text("[]")
  with pytest.raises(ValueError, match="Receipt differs"):
    evidence.read("input.json")


@pytest.mark.parametrize("text", ['{"a":1,"a":1}', '{"a":Infinity}', "NaN", "-Infinity"])
def test_ill_typed_records(tmp_path, text):
  path = tmp_path / "bad.json"
  path.write_text(text)
  with pytest.raises(ValueError):
    trials.Evidence(tmp_path).read(path.name)


@pytest.mark.parametrize("field", ["status", "decision", "merit", "rewards"])
def test_changed_model_scores(tmp_path, field):
  folder = Path("transfer-23/validated-first/audit")
  base = tmp_path / folder
  base.mkdir(parents=True)
  (base / "review.json").write_bytes((trials.ROOT / folder / "review.json").read_bytes())
  ledger = json.loads((trials.ROOT / folder / "harbor.json").read_bytes())
  (base / "harbor.json").write_bytes(trials.canonical(ledger))
  trials.Evidence(tmp_path).signed(23, "validated-first/audit/harbor")
  item = next(iter(ledger["groups"]["first"]["direct"]["results"].values()))
  item[field] = None
  (base / "harbor.json").write_bytes(trials.canonical(ledger))
  with pytest.raises(ValueError, match="do not agree"):
    trials.Evidence(tmp_path).signed(23, "validated-first/audit/harbor")


def test_repeated_invocation():
  idx = trials.Evidence()
  idx.signed(23, "validated-first/audit/harbor")
  with pytest.raises(ValueError, match="Duplicate Harbor"):
    idx.signed(23, "validated-first/audit/harbor")


def test_no_evidence(tmp_path):
  idx = trials.Evidence(tmp_path)
  idx.signed(23, "validated-first/audit/harbor")
  assert not idx.rows and len(idx.missing) == 1
  with pytest.raises(FileNotFoundError):
    snapshot.compile_report(tmp_path)


def test_cost_changed_scope():
  rows = json.loads((trials.ROOT / "transfer-29/cost-dev.json").read_bytes())["rows"][1:]
  assert controllers.marginal(rows)["n"] == len(rows)
  rows[1]["existing"]["receipt"] = rows[0]["existing"]["receipt"]
  with pytest.raises(ValueError, match="Changed incremental"):
    controllers.marginal(rows)


def test_coverage_units_differ(total):
  summary = total["issuance"]
  scope = summary["panels"]["initial"]
  assert scope["members"] > scope["observations"] > scope["forms"]
  assert sum(summary["archives"]["form"]["groups"].values()) == scope["forms"]
  assert sum(summary["archives"]["visible"]["groups"].values()) == scope["observations"]
  assert all(not a["orders"]["new_renamed"] for a in summary["areas"].values())
  for mode in summary["repetitions"]["summary"]["arms"].values():
    assert mode["passed"]["all"] + mode["passed"]["changed"] == mode["passed"]["any"]
  d = total["catalogues"]
  assert sum(v["tasks"] for v in d["totals"].values()) == sum(
    v["profiles"][k]["tasks"] for v in d["phases"].values() for k in d["forms"]
  )
  assert all(sum(p["profiles"][k]["novel"] for p in d["phases"].values()) == c for k, c in d["forms"].items())
  assert all(v["manual_seconds"] is None for v in d["by_kind"].values())


def test_controller_frames():
  frame = dict(metric="frames", unit="frames", value=14, lower_bound=12, ratio=round(12 / 14, 8), direction="min")
  item = dict(
    candidate=trials.digest(b"p"),
    decision=trials.digest(b"d"),
    merit=trials.digest(b"m"),
    status="pass",
    rewards=dict(at_bound=0, efficiency=12 / 14, reward=1),
    quality=frame,
  )
  assert trials.inspect(item, True) == ("frames", "frames", 12)
  for patch in [
    dict(unit="kW"),
    dict(direction="max"),
    dict(metric="other"),
    dict(extra=True),
    dict(lower_bound=13),
    dict(ratio=0.9),
    dict(unit=None),
  ]:
    with pytest.raises(ValueError):
      trials.inspect(dict(item, quality=dict(frame, **patch)), True)


def test_lost_insertion_or_wrong_digest():
  from catalogues import incremental

  src = trials.Evidence()
  entries = src.read("transfer-31/increment-first.json")
  group = src.read("transfer-31/group-first.json")

  def check():
    return incremental(
      entries, group["members"], entries["cohort"], group["replays"]["run-first"]["inventory"]["semantic"]
    )

  assert len(check()) == 12
  key, row = entries["entries"].popitem()
  with pytest.raises(ValueError, match="Lost insertions"):
    check()
  entries["entries"][key] = row
  row["result"]["reuse"]["semantic"] = row["result"]["prior"]["semantic"]
  with pytest.raises(ValueError, match="Stale"):
    check()


def test_changed_coverage_count():
  from issuance import check_panel

  with pytest.raises(ValueError, match="Contaminated"):
    check_panel({}, dict(totals=dict(members=2, observations=1, contracts=1, forms=1)))


def test_sampled_hit_not_ground_truth(total):
  data = total["catalogues"]["phases"]
  prior = data["dev"]["profiles"]["directbanks"]
  assert prior["support"]["frequency_support"]["records"]["passed"] == prior["tasks"]
  for phase in ("first", "second"):
    results = data[phase]["profiles"]["directbanks"]
    assert results["novel"] == 0
    assert results["support"]["frequency_support"]["new"]["efficiency"] is None
