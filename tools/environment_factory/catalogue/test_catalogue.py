"""Untrusted deltas, shared controls, reproducible publication and isolation of the cited lot."""

from pathlib import Path
import sys
from types import SimpleNamespace
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import production  # noqa: E402
import segments as seg  # noqa: E402
from catalog_paths import source, DRIVERS, raw, identity  # noqa: E402
from test_travel import raw as cycle  # noqa: E402
from test_bank import text as power  # noqa: E402


def operate(tmp, kind, action, **kw):
  a = SimpleNamespace(kind=kind, command=action, source=tmp / "inputs", store=tmp / "library", **kw)
  return production.execute(a)


def source_file(tmp, label, name, data):
  p = tmp / "inputs" / label / name
  p.parent.mkdir(exist_ok=True, parents=True)
  p.write_bytes(data)
  return p


@pytest.mark.parametrize("kind", ["meter", "cycle", "duty"])
def test_reuse_and_complete_equivalence(tmp_path, kind):
  start, _ = operate(tmp_path, kind, "start")
  s = start["content"]
  for name in ("a", "b"):
    source_file(tmp_path, name, "series", power() if kind == "meter" else cycle())
    if kind == "duty":
      source_file(tmp_path, name, "second", cycle(550))
    update, code = operate(tmp_path, kind, "add", expect=s, label=name, folder=name)
    assert not code and update["validated_scope"] == "incoming"
    s = update["content"]
  assert update["counts"]["classes"] == 1 and update["counts"]["effective"] == 2
  report, code = operate(tmp_path, kind, "verify", expect=s)
  assert not code and report["verified"]
  index = seg.read(DRIVERS[kind], tmp_path / "library", s)
  record = index["lots"]["a"]
  part = seg.verified(DRIVERS[kind], tmp_path / "library", record)
  task = next(iter(record["tasks"]))
  choice = part / "batch/release/harbor/primary/tasks" / task / "solution/design.json"
  ok, n = operate(tmp_path, kind, "score", expect=s, label="a", folder="a", task=task, candidate=choice)
  assert not n and ok["status"] == "pass" and not ok["decision"]["product_release"]
  file = tmp_path / "bad"
  file.write_text('{"plan":[],"reward":1}')
  no, n = operate(tmp_path, kind, "score", expect=s, label="a", folder="a", task=task, candidate=file)
  assert n and no["status"] == "fail" and not no["efficiency"]["quality_available"]
  same, _ = operate(tmp_path, kind, "replace", expect=s, label="a", folder="a")
  assert same["reused"] and same["content"] == s
  release = tmp_path / "published"
  combined, n = operate(tmp_path, kind, "publish", expect=s, out=release)
  assert not n
  with source(kind, tmp_path / "inputs") as (driver, root):
    cold = tmp_path / "cold"
    baseline = raw.build(driver, root, cold)
    assert baseline["classes"] == combined["counts"]["classes"]
    assert (
      identity(cold / "batch/release/harbor/primary")
      == identity(release / "harbor/primary")
      == combined["delivery"]["content"]
    )


def test_changed_sensor_lot_with_old_receipt(tmp_path):
  kind = "cycle"
  begin = operate(tmp_path, kind, "start")[0]["content"]
  path = source_file(tmp_path, "series", "load", cycle())
  pin = operate(tmp_path, kind, "add", expect=begin, label="one")[0]["content"]
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "add", expect=pin, label="one")
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "add", expect=pin, label="two")
  with pytest.raises(ValueError):
    operate(tmp_path, "meter", "show", expect=pin)
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "show", expect="sha256:" + "0" * 64)
  entry = operate(tmp_path, kind, "show", expect=pin)[0]["lots"]["one"]
  path.write_bytes(cycle().replace(b"gf,mm", b"gf,cm"))
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "verify", expect=pin)
  with pytest.raises(ValueError):
    operate(
      tmp_path, kind, "score", expect=pin, label="one", task=next(iter(entry["tasks"])), candidate=tmp_path / "missing"
    )
  delta, _ = operate(tmp_path, kind, "replace", expect=pin, label="one")
  assert delta["content"] != pin and not delta["reused"] and delta["delta"]["classes"] == -1
  verdict, n = operate(tmp_path, kind, "publish", expect=delta["content"], out=tmp_path / "release")
  assert n == 3 and verdict["delivery"] is None
  path.write_bytes(cycle())
  assert operate(tmp_path, kind, "verify", expect=pin)[0]["verified"]
  forged = tmp_path / "library/history" / (seg.code(pin) + ".json")
  forged.write_text(forged.read_text().replace("one", "two"))
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "show", expect=pin)


def test_corruption_never_attested_by_an_unrelated_update(tmp_path):
  src = source_file(tmp_path, "a", "raw", cycle())
  library = tmp_path / "library"
  kind = "cycle"
  begin = operate(tmp_path, kind, "start")[0]["content"]
  first = operate(tmp_path, kind, "add", expect=begin, label="a", folder="a")[0]
  before = first["content"]
  path = library / "pieces" / seg.code(first["unit"]) / "batch/release/summary.json"
  path.write_text("{}")
  source_file(tmp_path, "b", "raw", cycle(580))
  info, _ = operate(tmp_path, kind, "add", expect=before, label="b", folder="b")
  assert info["validated_scope"] == "incoming"
  pin = info["content"]
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "publish", expect=pin, out=tmp_path / "released")
  assert not (tmp_path / "released").exists()
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "verify", expect=pin)
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "replace", expect=pin, label="a", folder="a")
  src.unlink()
  src.symlink_to(tmp_path / "inputs/b/raw")
  with pytest.raises(ValueError):
    operate(tmp_path, kind, "replace", expect=pin, label="a", folder="a")


def test_conflicting_names_and_boundary(tmp_path):
  with pytest.raises(ValueError):
    seg.union({"x": dict(observations=2, inputs={"A": dict(bytes=4), "a/file": dict(bytes=1)})})
  with pytest.raises(ValueError):
    seg.union({"x": dict(observations=4097, inputs={})})
  with pytest.raises(ValueError):
    seg.code("../else")
  for p in ("..", "nested/dir", "", str(tmp_path)):
    with pytest.raises(ValueError):
      with source("cycle", tmp_path, p):
        pass
