"""Independent ledger failure modes for committed, externally evaluated trial histories."""

from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trials  # noqa:E402
import shipping  # noqa:E402


@pytest.fixture(scope="module")
def sample():
  i = trials.Evidence()
  path = "transfer-35/cuts/trial-dev/"
  return (
    i.read("transfer-35/cuts/release/dev.json")["group"],
    i.read(path + "input.json"),
    i.read(path + "audit/review.json"),
    i.read(path + "responses.json"),
  )


def test_empty_delivery_uses_source_denominator():
  i = trials.Evidence()
  rows = shipping.report(i)
  assert len({(s["version"], s["label"], s["phase"]) for s in rows}) == len(rows)
  assert all(s["trial"] is None for s in rows if s["issued"] == 0 and not s["tasks"])
  assert all(s["n"] >= s["issued"] for s in rows)
  row = next(r for r in rows if r["unit"] == "厂商和名称" and r["partial"])
  assert row["tasks"] >= row["issued"] + row["partial"]
  assert sum(bool(s["tasks"]) for s in rows) == len(shipping.RUNS)


@pytest.mark.parametrize(
  "fault",
  (
    "record",
    "claim",
    "label",
    "empty",
    "formula",
    "status",
    "responses",
    "order",
    "denominator",
    "hash",
    "control",
    "overbudget",
  ),
)
def test_change_rejected(sample, fault):
  g, i, review, raw = deepcopy(sample)
  a = review["groups"]["dev"]["actions"]
  stats = review["results"]["dev"]["summary"]
  k = next(iter(a))
  if fault == "record":
    g["summary"]["records"] += 1
  if fault == "claim":
    i["units"][k]["observation"] = "sha256:" + "0" * 64
  if fault == "label":
    i["units"][k]["representative"] = "ghost"
  if fault == "empty":
    g["release"] = None
  if fault == "formula":
    a[k]["oracle"]["rewards"]["efficiency"] -= 0.1
  if fault == "status":
    a[k]["nop"]["rewards"]["reward"] = 1
  if fault == "responses":
    raw["requests"].pop()
  if fault == "order":
    raw["requests"][0]["index"] = 0
  if fault == "denominator":
    stats["program"]["n"] += 1
  if fault == "hash":
    raw["requests"][1]["response"] = "unknown"
  if fault == "control":
    a[k].pop("oracle")
  if fault == "overbudget":
    a[k]["direct"]["history"] *= 4
  with pytest.raises(ValueError):
    tasks = shipping.validate(g)
    shipping.verify_trial(i, a, tasks, "dev")
    shipping.histories(a, stats, raw)


@pytest.mark.parametrize("fault", ["double", "loss", "index", "count", "absent"])
def test_joined_reconciliation(fault):
  i = trials.Evidence()
  d = i.read("transfer-39/release/dev.json")
  entry = next(k for k, v in d["checks"].items() if v["status"] == "pass")
  if fault == "double":
    next(iter(d["sources"].values()))["scopes"].append(entry)
  if fault == "loss":
    d["checks"][entry]["flow"]["deficits_w30"]["A"] = {"B": 1}
  if fault == "index":
    d["checks"][entry]["difference"] += 1
  if fault == "count":
    d["summary"]["available"] += 1
  if fault == "absent":
    d["group"]["entries"].pop(entry)
  with pytest.raises(ValueError):
    shipping.attribution(39, d, "release/", i, "dev", d["group"])
