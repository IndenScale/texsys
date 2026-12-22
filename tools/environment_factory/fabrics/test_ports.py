"""Exercise catalogue controls and the delivered plan only on the family at issue."""

from pathlib import Path
import json
import os
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ports as api  # noqa:E402
from ports import batch  # noqa:E402


def block(n):
  return ("# name lanes index speed\n" + "".join(f"Ethernet{i} {i} {i // 2} 100000\n" for i in range(2 * n))).encode()


def yaml_port(n):
  return json.dumps(
    dict(manufacturer="unit", model="deck", interfaces=[dict(name=str(i), type="100gbase-x-qsfp28") for i in range(n)])
  ).encode()


def write(root, k, raw):
  path = root / k
  path.mkdir(parents=True, exist_ok=True)
  (path / "unlabelled").write_bytes(raw)


def test_missing_cannot_borrow_complete_observation(tmp_path):
  raw = tmp_path / "source"
  for k in ("good", "again", "partial"):
    write(raw, k, block(4))
  rows, files = batch.snapshot({"shard": raw}, ["shard/partial"])
  assert len(rows) == 3 and len(files) == 1 and rows["shard/partial"]["source"] not in files
  with pytest.raises(ValueError):
    batch.snapshot({"shard": raw}, ["shard/not_a_member"])
  (raw / "substitute").symlink_to(raw / "good")
  with pytest.raises(ValueError):
    batch.snapshot({"shard": raw}, [])


def test_publish_change_and_named_schedule(tmp_path):
  name = os.environ.get("TEXSYS_SONIC_READER")
  if not name:
    pytest.skip("Requires the pinned native reader")
  native = Path(name).read_bytes()
  raw = tmp_path / "raw"
  roots = {"d": raw}
  for k, b in [
    ("twin", block(5)),
    ("sibling", block(5)),
    ("template", yaml_port(8)),
    ("infeasible", block(2)),
    ("thin", block(4)),
    ("unknown", b"no data"),
    ("partial", block(5)),
  ]:
    write(raw, k, b)
  method = api.policy()
  engine = api.fingerprint(method)
  missing = ["d/partial"]
  one = tmp_path / "one"
  a = batch.build(roots, missing, one, api, native, engine)
  g, s, data, links, receipt = batch.trusted(one, a, method, api.study, (roots, missing))
  assert len(links) == 7 and len(data) == 6 and len(g.items) == 4
  assert links["d/twin"]["task"] == links["d/sibling"]["task"]
  assert links["d/partial"]["reason"] == "missing_member"
  assert links["d/infeasible"]["reason"] == "insufficient_resilient_capacity"
  assert links["d/thin"]["reason"] == "no_quality_alternative"
  assert receipt["states"] == {"indeterminate": 4, "pass": 3}
  path = tmp_path / "candidate"
  for plan, status in [
    ([2, 2], "pass"),
    ([1, 1], "fail"),
    ([2, 4], "fail"),
    ([2, True], "fail"),
    (None, "indeterminate"),
  ]:
    path.write_text(json.dumps(dict(plan=plan)))
    out = batch.score(roots, missing, one, a, api, "d/twin", path)
    assert out["status"] == status and ("deliverable" in out) == (status == "pass")
    if status == "pass":
      assert out["deliverable"]["planes"]["A"]["remaining_gbps"] == 200
      ends = [d["name"] for z in out["deliverable"]["planes"].values() for row in z["blocks"] for d in row["members"]]
      assert len(set(ends)) == len(ends) == 8
  write(raw, "template", yaml_port(9))
  with pytest.raises(ValueError, match="Source collection"):
    batch.trusted(one, a, method, api.study, (roots, missing))
  for folder, prior in [("two", (one, a)), ("three", None)]:
    dest = tmp_path / folder
    key = batch.build(roots, missing, dest, api, native, engine, prior)
    record = batch.trusted(dest, key, method, api.study, (roots, missing))[-1]
    if prior:
      assert batch.read(dest / "clock.json")["read"] == 1
      assert batch.read(dest / "clock.json")["build"]["reuse"] == 3
      rebased = record["identity"]
    else:
      assert record["identity"] == rebased != receipt["identity"]
  (one / "data" / "links.json").write_text("{}")
  with pytest.raises(ValueError, match="artefact"):
    batch.trusted(one, a, method, api.study)
