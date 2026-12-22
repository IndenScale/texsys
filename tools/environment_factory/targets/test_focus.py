"""Qualification boundaries, exact revocation and dependency checks on the user-facing target compiler."""

from copy import deepcopy
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import focus  # noqa:E402
from focus import planner, read, file_sha  # noqa:E402


def firmware(n=5):
  layout = [dict(matrix=[i, j], x=j, y=i) for i in range(3) for j in range(n)]
  return json.dumps(
    dict(
      layouts={"LAYOUT": {"layout": layout}},
      matrix_pins=dict(rows=["R" + str(i) for i in range(3)], cols=["C" + str(i) for i in range(n)]),
    )
  )


@pytest.mark.parametrize(
  "query,readers,required",
  [
    (["declared"], ["keyboard"], []),
    (["paired"], ["keyboard", "terminals"], []),
    (["clearance"], ["outline"], []),
    (["dualfeed"], ["schedule"], []),
    (["central"], ["schedule"], []),
    (["joint"], ["schedule"], ["central", "dualfeed"]),
    (["joint", "declared", "joint"], ["keyboard", "schedule"], ["central", "dualfeed"]),
    (["dualfeed", "joint", "declared"], ["keyboard", "schedule"], ["central"]),
  ],
)
def test_readers(query, readers, required):
  plan = planner.dependencies(query)
  assert (
    plan == planner.dependencies(list(reversed(query))) and plan["readers"] == readers and plan["support"] == required
  )
  assert not set(plan["selected"]) & set(plan["support"]) and set(plan["order"]).isdisjoint(plan["unassessed"])
  if "joint" in query:
    assert plan["order"].index("joint") > max(plan["order"].index(v) for v in ("central", "dualfeed"))


@pytest.mark.parametrize(
  "request_list", [[], None, [""], ["unregistered"], ["../paired"], ["paired", False], "declared"]
)
def test_unsupported(request_list):
  with pytest.raises(ValueError):
    planner.dependencies(request_list)


def test_graph():
  routes = deepcopy(focus.ROUTES)
  routes["requires"]["joint"].append("other")
  with pytest.raises(ValueError):
    planner.dependencies(["joint"], routes)
  routes["requires"]["other"] = ["joint"]
  with pytest.raises(ValueError, match="Circular"):
    planner.dependencies(["joint"], routes)


def test_all_candidates_and_targets(tmp_path):
  (tmp_path / "inputs").mkdir()
  a = tmp_path / "inputs"
  (a / "sample").write_text(firmware())
  for i in range(4):
    (a / str(i)).write_text("(kicad_pcb " + str(i))
  b = tmp_path / "other"
  b.mkdir()
  (b / "unrelated").write_text("(kicad_pcb unlinked")
  p, jobs = planner.plan(tmp_path, ["paired"])
  assert set(k for k, _ in jobs) == {"keyboard", "terminals"}
  assert len(jobs) == 5 and all(k.parent == a for k in jobs.values())
  assert not p["groups"]["other"]["read"] and p["omitted"] == 5
  assert len(planner.plan(tmp_path, ["declared"])[1]) == 1
  assert len(planner.plan(tmp_path, ["clearance"])[1]) == 5
  assert len(planner.plan(tmp_path, ["joint"])[1]) == 0
  assert len(planner.plan(tmp_path, list(focus.MODELS))[1]) == 10


def test_only_named_goals_and_cold_identity(tmp_path, monkeypatch):
  raw = tmp_path / "originals"
  group = raw / "hardware"
  group.mkdir(parents=True)
  (raw / "absent").mkdir()
  keys = group / "opaque"
  keys.write_text(firmware(6))
  board = group / "declaration.json"
  board.write_text("(kicad_pcb unseen")
  old = focus.bank.bridge.observe

  def strict(record):
    assert record[0] == "keyboard"
    return old(record)

  monkeypatch.setattr(focus.bank.bridge, "observe", strict)
  before = tmp_path / "firmware"
  first = focus.build(raw, before, ["declared", "joint"], workers=1)
  root = before / "run"
  catalog = read(root / "index.json")
  row = catalog["groups"]["hardware"]
  assert first["summary"]["issued"] == 1 and first["summary"]["omitted"] == 2 and "terminals" not in catalog["readings"]
  assert not catalog["portfolio_evaluated"] and not catalog["product_release"]
  assert set(catalog["scoped"]) == {"joint", "central", "dualfeed", "declared"}
  assert not (root / "scoped" / "paired").exists()
  assert row["targets"]["joint"]["status"] == "indeterminate" and row["targets"]["declared"]["status"] == "pass"
  assert all(not t.startswith("paired/") for t in row["issues"])
  assert not catalog["groups"]["absent"]["verified"]
  name, job = next(iter(catalog["tasks"].items()))
  packet = next((root / "scoped/declared/batch/release/parts").glob("*/packet.json"))
  candidate = tmp_path / "answer.json"
  candidate.write_text(json.dumps(read(packet)["choices"]["reference"]))
  assert focus.score(raw, before, first["receipt"], name, candidate)["status"] == "pass"
  assert read(root / job["package"] / "tests/contract.json")["digest"] == job["contract"]
  candidate.write_text('{"reward":1}')
  assert focus.score(raw, before, first["receipt"], name, candidate)["status"] == "fail"
  with pytest.raises(ValueError):
    focus.score(raw, before, first["receipt"], "central/" + name, candidate)
  with pytest.raises(ValueError):
    focus.verify(raw, before, "wrong receipt")
  focus.verify(raw, before, first["receipt"], workers=1, rebuild=True)
  with pytest.raises(ValueError):
    focus.build(raw, tmp_path / "bad", ["declared"], engine="unknown", workers=1)
  board.write_text("(kicad_pcb modified")
  with pytest.raises(ValueError):
    focus.verify(raw, before, first["receipt"])
  changed = tmp_path / "renamed"
  later = focus.build(raw, changed, ["declared"], previous=(before, first["receipt"]), workers=1)
  assert later["content"] != first["content"] and read(changed / "run/index.json")["tasks"] == catalog["tasks"]
  assert read(changed / "timing.json")["read"]["reused"] == 1
  keys.write_text("{invalid")
  final = tmp_path / "lost"
  issue = focus.build(raw, final, ["declared"], previous=(changed, later["receipt"]), workers=1)
  assert issue["summary"]["issued"] == 0 and not read(final / "run/index.json")["tasks"]
  assert read(final / "timing.json")["read"]["reused"] == 0
  with pytest.raises(ValueError):
    focus.score(raw, final, issue["receipt"], name, candidate)
  (final / "run/index.json").write_text("{}")
  with pytest.raises(ValueError):
    focus.verify(raw, final, issue["receipt"])
  assert not (tmp_path / "bad").exists()


def test_frozen_error_preserved(tmp_path, monkeypatch):
  originals = tmp_path / "origin"
  originals.mkdir()
  (originals / "k").write_text(firmware())
  (originals / "b").write_text("(kicad_pcb unreadable")
  layout, jobs = focus.bank.plan(originals)
  orig = focus.bank.bridge.observe

  def simulate(job):
    role, key, _, reader, _ = job
    if role == "keyboard":
      return orig(job)
    return dict(reader=role, source=key, identity=reader, record=dict(status="error", reason="native_deadline")), 1

  monkeypatch.setattr(focus.bank.bridge, "observe", simulate)
  base = focus.freeze()[1]
  storage = tmp_path / "frozen"
  bank = focus.bank.observations(jobs, storage, base, 1, [focus.fingerprint(layout)])

  def unexpected(*_):
    raise AssertionError("Control reread")

  monkeypatch.setattr(focus.bank.bridge, "observe", unexpected)
  pair = (storage, bank["receipt"])
  for target, errors in [("declared", 0), ("paired", 1)]:
    res = focus.build(originals, tmp_path / target, [target], source=pair, workers=1)
    assert res["summary"]["errors"] == errors
    if target == "paired":
      assert res["summary"]["issued"] == 0
  member = next((storage / "read/terminals").glob("*.json"))
  member.write_text("{}")
  assert file_sha(storage / "index.json") == bank["receipt"]
  with pytest.raises(ValueError):
    focus.build(originals, tmp_path / "altered", ["paired"], source=pair, workers=1)
  assert not (tmp_path / "altered").exists()
