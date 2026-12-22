from __future__ import annotations

from pathlib import Path
import sys
import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "linkage")]
import selective as s  # noqa:E402
import panel_study as board  # noqa:E402

SCOPE = board.SCOPE["family"]


def items(k, n=14):
  rows = ["1"] * (n - 1) + [format((1 << n) - 1, "x")]
  return s.traced.material(SCOPE, str(k), "outline", dict(cols=n, pitch_mm=5, rows=rows), "reader", dict(origin=k))


def run(path, data, previous=None):
  driver = s.traced.Driver(board, s.traced.approvals(data))
  engine = s.traced.policy(driver)
  old = path / "cold"
  dst = path / "changed"
  src = path / "src"
  s.traced.stage(data, src)
  method = s.producer()
  actual = s.build(driver, src, dst, engine, method, previous)
  ref = driver.build(src, old, engine)
  assert ref["content"] == actual["content"]
  assert s.delta.harbor_pack.inventory(old / "release") == s.delta.harbor_pack.inventory(dst / "release")
  return actual, (dst, actual["content"])


def test_add_remove_and_replace(tmp_path):
  a, b, c = items("a"), items("b"), items("c", 16)
  start, first = run(tmp_path / "start", {"a": a})
  duplicate, second = run(tmp_path / "duplicate", {"a": a, "b": b}, first)
  assert start["minted"] == 1 and not start["retained"]
  assert duplicate["reuse"] == 1 and duplicate["minted"] + duplicate["retained"] == 1
  extra, third = run(tmp_path / "extra", {"a": a, "b": b, "c": c}, second)
  assert (extra["reuse"], extra["minted"], extra["retained"]) == (2, 1, 1)
  # Drop whichever copy was elected representative and require a new binding even for the same geometry.
  subject = min(
    (s.delta.material.Unit(s.delta.material.File(Path(k), k, len(v), s.lib.digest(v)), None).key, k)
    for k, v in {"a": a, "b": b}.items()
  )[1]
  left = {"a": a, "b": b, "c": c}
  del left[subject]
  promotion, fourth = run(tmp_path / "demote", left, third)
  assert (promotion["reuse"], promotion["minted"], promotion["retained"]) == (2, 1, 1)
  left["c"] = items("c", 18)
  changed, _ = run(tmp_path / "replace", left, fourth)
  assert (changed["reuse"], changed["minted"], changed["retained"]) == (1, 1, 1)


def test_unapproved_changed_or_duplicate_material(tmp_path):
  data = {"a": items("a")}
  _, prior = run(tmp_path / "start", data)
  driver = s.traced.Driver(board, s.traced.approvals(data))
  engine = s.traced.policy(driver)
  method = s.producer()
  src = tmp_path / "src"
  out = tmp_path / "out"
  s.traced.stage(data, src)
  f = next(src.iterdir())
  for test_args in [
    (src, out, "wrong", method),
    (src, out, engine, "wrong"),
    (src, out, engine, method, (prior[0], "bad")),
  ]:
    with pytest.raises(ValueError):
      s.build(driver, *test_args)
    assert not out.exists()
  f.write_bytes(items("b"))
  with pytest.raises(ValueError):
    s.build(driver, src, out, engine, method, prior)
  f.write_bytes(data["a"])
  duplicate = src / "copy"
  duplicate.write_bytes(data["a"])
  with pytest.raises(ValueError):
    s.build(driver, src, out, engine, method, prior)
  duplicate.unlink()
  log = src / (f.name + ".observation")
  log.write_bytes(b"untrusted")
  with pytest.raises(ValueError):
    s.build(driver, src, out, engine, method, prior)
  log.unlink()
  task = next((prior[0] / "release").rglob("test.sh"))
  task.chmod(0o644)
  with pytest.raises(ValueError):
    s.build(driver, src, out, engine, method, prior)
  assert not out.exists()


def test_failed_worker_never_publishes(tmp_path, monkeypatch):
  data = {"a": items("a")}
  d = s.traced.Driver(board, s.traced.approvals(data))
  src = tmp_path / "src"
  out = tmp_path / "out"
  s.traced.stage(data, src)

  def broken(rule):
    raise RuntimeError("failure")

  monkeypatch.setattr(d, "solve", broken)
  with pytest.raises(ValueError, match="Evaluation error"):
    s.build(d, src, out, s.traced.policy(d), s.producer())
  assert not out.exists()


def test_withheld_or_different_release(tmp_path):
  data = {"a": items("x")}
  d = s.traced.Driver(board, s.traced.approvals(data))
  src = tmp_path / "src"
  out = tmp_path / "out"
  s.traced.stage(data, src)
  with pytest.raises(ValueError, match="approved release"):
    s.build(d, src, out, s.traced.policy(d), s.producer(), expected="different")
  assert not out.exists()


def test_reference_binding(tmp_path):
  import rebuild
  import cluster

  data = {"a": items("A"), "b": items("B")}
  group = cluster.Group(board, data, tmp_path / "selected")
  stamp = group.assemble()
  auth = tmp_path / "selection.json"
  pin = cluster.seal(auth, dict(group=stamp))
  dest = tmp_path / "reopened"
  with pytest.raises(ValueError, match="enrollment"):
    rebuild.reissue(auth, "bad", group.src, dest, None, s.producer())
  result = rebuild.reissue(auth, pin, group.src, dest, (group.result, stamp["release"]), s.producer())
  assert result["content"] == stamp["release"] and result["reuse"] == 2 and result["retained"] == 1
  f = next(group.src.iterdir())
  f.rename(f.with_name("renamed"))
  with pytest.raises(ValueError, match="Unbound observation"):
    rebuild.verified(auth, pin, group.src)


def test_round_trip_of_attacks_is_json_stable():
  inputs = {"data": True}
  rep = {"subjects": {"a": {"admission": "indeterminate", "metrics": {"attacks": {"outage": (1, 2, 3)}}}}, "tasks": {}}
  tree = s.delta.Tree()
  tree.file(s.delta.BATCH + "/inputs.json", s.delta.packed(inputs))
  tree.file(s.delta.BATCH + "/report.json", s.delta.packed(rep))
  assert s.integrity(tree, inputs, rep)
  rep["subjects"]["a"]["metrics"]["attacks"]["outage"] = (1, 2, 4)
  with pytest.raises(ValueError, match="Report changed"):
    s.integrity(tree, inputs, rep)
