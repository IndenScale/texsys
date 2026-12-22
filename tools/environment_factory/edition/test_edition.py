"""Exercise source identity, duplicate restoration and revoked bytes on a real mixed build."""

from pathlib import Path
import json
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition_core as ed  # noqa:E402
import test_collection as cases  # noqa:E402


def test_sources_and_scope():
  x = "sha256:" + "a" * 64
  y = "sha256:" + "b" * 64
  a = ("raw", "a", "x", x)
  assert ed.identity([a]) == {"raw": x}
  for invalid in [[], [a, a], [a, ("b", "b", "y", x)], [a, ("../x", "b", "y", y)], [("b", "b", "y", "1")]]:
    with pytest.raises(ValueError):
      ed.identity(invalid)


def test_bindings():
  d = dict(
    components=dict(declared="seal"),
    groups=dict(one=dict(scopes=dict(declared={"k": "verified"}), tasks=["declared/d"], product_release=False)),
    tasks={"declared/d": dict(contract="c", form="f", groups=["one"], scope="declared")},
  )
  stamp = dict(
    entries={"k": dict(task="d", contract="c", form="f", stage="verified", admission="pass")}, release="seal"
  )
  assert ed.links(d, "declared", stamp) == {"k": ["one"]}
  for row, field, wrong in [
    (stamp, "release", "unsealed"),
    (stamp["entries"]["k"], "contract", "else"),
    (d["tasks"]["declared/d"], "groups", []),
    (d["groups"]["one"], "product_release", True),
    (d["groups"]["one"], "tasks", []),
    (stamp["entries"]["k"], "form", "x"),
  ]:
    prior = row[field]
    row[field] = wrong
    with pytest.raises(ValueError):
      ed.links(d, "declared", stamp)
    row[field] = prior


def test_colliding_sources():
  parts, bindings = {}, {}

  def add(name, text):
    ed.incorporate(parts, bindings, dict(item=text), dict(item={}), dict(item=["group"]), name, "joint")

  add("a", b"content")
  add("b", b"content")
  assert len(parts) == 1 and set(bindings["item"]["sources"]) == {"a", "b"}
  for key, body in [("b", b"content"), ("c", b"different")]:
    with pytest.raises(ValueError):
      add(key, body)


def test_raw_to_harbor_and_revoke(tmp_path):
  caseset = []
  for label in ["a", "b"]:
    raw = tmp_path / ("raw-" + label)
    (raw / label).mkdir(parents=True)
    (raw / "empty").mkdir()
    (raw / label / "attachment").write_text(json.dumps(cases.firmware()))
    source = tmp_path / ("edition-" + label)
    record = ed.full.build(raw, source, workers=1)
    caseset.append((label, raw, source, record["receipt"]))
  out = tmp_path / "stage"
  method = ed.fingerprint(ed.policy())
  seal = ed.compose(caseset, out, method)
  report = ed.verify(caseset[::-1], out, seal)
  assert (
    report["groups"],
    report["observed"],
    report["issued"],
    report["scoped_occurrences"],
    report["tasks"],
    report["classes"],
  ) == (4, 2, 2, 2, 1, 1)
  g, st = ed.reopen(out, seal, "declared")
  source = g.restored(st["stamp"])
  target = tmp_path / "packs"
  target.mkdir()
  package = ed.trial_set.archive(source, g, st["stamp"], "probe", target)
  assert package["data"]["archive"] == ed.file_sha(target / "texsys-harbor-probe.tar.gz")
  with pytest.raises(ValueError):
    ed.verify(caseset[:1], out, seal)
  with pytest.raises(ValueError):
    ed.reopen(out, "0", "declared")
  (caseset[0][1] / "a" / "attachment").write_text(json.dumps(cases.firmware(3, 7)))
  with pytest.raises(ValueError):
    ed.verify(caseset, out, seal)
  next(g.src.iterdir()).unlink()
  with pytest.raises(ValueError):
    ed.reopen(out, seal, "declared")
