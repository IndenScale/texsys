"""Property tests on declared roles, not product-specific branches."""

from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import named  # noqa: E402
from test_dossiers import sample, emit, assemble, discover, canonical  # noqa: E402
from connectors import project, symbol, table  # noqa: E402


def read(root, docs):
  emit(root, docs)
  view, info = project(discover(root)[0])
  return assemble(view), info


def rename(docs, names):
  for i in range(6):
    docs[i]["pdu"][0]["port"] = names[i]
  for source in docs[6:9]:
    source["ports"] = {str(names[int(k)]): v for k, v in source["ports"].items()}
  return docs


@pytest.mark.parametrize(
  "value",
  [
    True,
    False,
    -1,
    1.0,
    None,
    [],
    {},
    1000001,
    "1000001",
    " 2",
    "A2 ",
    "A\n2",
    "1.0",
    "0x1",
    "1e3",
    "-1",
    "+1",
    "Ａ1",
    "A\u200b1",
    "tbd",
    "x" * 48 + "1",
  ],
)
def test_invalid(value):
  assert symbol(value) is None


def test_randomized_keys():
  rng = Random(72133)
  keys = {1000000, 0, 999999, 1, "01", "001", "A1", "a1", "A01", "A-1"}
  for _ in range(1000):
    labels = {rng.choice(["A", "B", "p:", "slot/", "port_"]) + str(rng.randrange(10000)) for i in range(80)}
    values = [*keys, *labels]
    pool = {symbol(k) for k in values}
    assert set(values) == pool
    mapping = table(pool)
    assert set(mapping.values()).isdisjoint(x for x in pool if type(x) is int)
    assert len(mapping) == len(set(mapping.values()))
    assert table(set(reversed(values))) == mapping
  assert symbol("1") == symbol(1) and symbol("0") == symbol(0)


def test_renaming(tmp_path):
  rng = Random(97)
  rule = dict(capacity=3200000, windows=5, unit="mW")
  (original, _, (a, _)), old = read(tmp_path / "base", sample())
  assert old["edits"] == 0
  for k in range(70):
    labels = [1, "01", "A1", "a1", "B1", "B01", "A01", 1000000, 999999]
    rng.shuffle(labels)
    docs = rename(sample(), labels[:6])
    (new, _, (b, _)), info = read(tmp_path / str(k), docs)
    assert original == new
    assert canonical(a, rule) == canonical(b, rule)
    assert info["edits"] == 2 * sum(type(x) is str for x in labels[:6])


@pytest.mark.parametrize("other", ["A01", "a1", "01", "b1", 1, "1", 1000000, True])
def test_no_alias(tmp_path, other):
  docs = rename(sample(), ["A1", "B1", "C2", "C3", "X7", "X8"])
  docs[0]["pdu"][0]["port"] = other
  (stats, _, (f, _)), _ = read(tmp_path, docs)
  # A malformed load also leaves its meter co-owner unresolved.
  expected = 4 if type(other) is bool else 5
  assert stats["matched_with_ratings"] == len(f["weights"]) == expected
  assert stats["issues"]["extra_inverse_claim"]


def test_duplicate_and_roles(tmp_path):
  docs = rename(sample(), ["A1", "B1", "C2", "C3", "X7", "X8"])
  docs[0]["pdu"].append(dict(uid="branch0", port="A1"))
  (stats, _, _), _ = read(tmp_path / "dupe", docs)
  assert stats["issues"]["duplicate_input"] == 1
  docs[0]["pdu"].pop()
  docs[0]["pdu"][0]["kind"] = "wattmetre-only"
  (stats, _, (f, _)), _ = read(tmp_path / "mixed", docs)
  assert stats["connections"]["mixed_sources"] == 1 and len(f["weights"]) == 4
  docs[6]["ports"]["A1"] = ["case0", "case0"]
  (stats, _, blocked), _ = read(tmp_path / "ambiguous", docs)
  assert blocked is None and stats["roles_rejected"]["duplicate_output"]


def test_change(tmp_path):
  src = tmp_path / "docs"
  dest = tmp_path / "out"
  docs = rename(sample(), ["A1", "B1", "C2", "C3", "X7", "X8"])
  emit(src, docs)
  x = named.build(src, dest)
  assert x["scheduled"] == 1
  named.verify(src, dest, x["content"])
  projected, _ = project(discover(src)[0])
  docs[0]["pdu"][0]["port"] = "X7"
  emit(src, docs)
  with pytest.raises(ValueError, match="Changed sources"):
    named.trusted(src, dest, x["content"])
  with pytest.raises(ValueError, match="Source changed"):
    next(u for u in projected.values() if u.source.original.path.name == "0").source.read()
  stats, groups, relation = assemble(projected)
  assert stats["tainted"] and groups == [] and relation is None
  fresh = named.build(src, tmp_path / "new")
  assert fresh["content"] != x["content"]
  with pytest.raises(ValueError, match="Changed compiler"):
    named.build(src, tmp_path / "third", False, "wrong")
