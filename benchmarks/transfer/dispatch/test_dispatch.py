"""Test routing, immutable inputs, cache invalidation and delivery with tiny materials."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/dispatch")]
import isolation  # noqa:E402
import intake_studies as engine  # noqa:E402
import triage  # noqa:E402
import qmk_documents as qmk  # noqa:E402


def obj(v):
  return json.dumps(v, sort_keys=True).encode()


K = obj(isolation.grid())
P = obj(isolation.template())
B = obj(isolation.matrix())


@pytest.mark.parametrize(
  "files,ordered,scope,reason",
  [
    ([K], False, "declared", None),
    ([B, K], True, "declared", None),
    ([P], False, "planes", None),
    ([P, K], False, None, "ambiguous_domains"),
    ([K, B], False, None, "unknown_precedence"),
    ([K, K], True, None, "duplicate_member"),
    ([obj({**isolation.grid(), **isolation.template()})], False, None, "ambiguous_domains"),
    ([b'manufacturer: X\nmodel: S\n"layouts": {}\ninterfaces: []\n'], False, None, "ambiguous_domains"),
    ([b'{"layouts":{},"layouts":{}}'], False, None, "repeated_key"),
    ([P, B], True, None, "ambiguous_domains"),
    ([P, b"\xff"], False, None, "text_encoding"),
    ([], False, None, "file_count"),
  ],
)
def test_roles(files, ordered, scope, reason):
  assert triage.choose(files, False, ordered) == (scope, reason)
  assert triage.choose(files, True, ordered) == (None, "missing_member")


def test_hierarchy_identity(tmp_path):
  paths = tmp_path / "raw" / "one"
  paths.mkdir(parents=True)
  (paths / "z").write_bytes(K)
  (paths / "a").write_bytes(B)

  def group(seq=None, missing=False):
    key = "t/one"
    rows, parts = triage.snapshot({"t": paths.parent}, [key] if missing else [], {} if seq is None else {key: seq})
    return rows[key]["source"], next(iter(parts.values()))[0]

  a, b = group(["z", "a"])
  assert b == [K, B]
  assert len({a, group(["a", "z"])[0], group()[0], group(["z", "a"], True)[0]}) == 4
  for seq in (["z"], ["a", "a"], ["z", "x"], "za", ["z", "a", "x"]):
    with pytest.raises(ValueError):
      group(seq)
  (paths / "a").rename(paths / "x")
  assert group(["z", "x"])[0] == a
  (paths / "x").write_bytes(obj(isolation.matrix(2)))
  assert group(["z", "x"])[0] != a


def test_relative():
  start = isolation.grid()
  other = deepcopy(start)
  for i, k in enumerate(other["layouts"]["LAYOUT"]["layout"]):
    k["x"] = (i % 6 * 100 - 175) / 100
    k["y"] = (i // 6 * 100 - 55) / 100
  assert qmk.relative_frame([other]) == [1.75, 0.55]
  assert other == start
  bad = deepcopy(start)
  bad["layouts"]["LAYOUT"]["layout"][0].update(x=-1, r=15)
  with pytest.raises(qmk.Unsupported, match="rotated"):
    qmk.relative_frame([bad])


@pytest.mark.skipif(not os.environ.get("TEXSYS_DISPATCH_BASE"), reason="Requires the two registered reader archives")
def test_offline(tmp_path):
  base = Path(os.environ["TEXSYS_DISPATCH_BASE"]).resolve()
  archive = base / "corpus/qmk_firmware.tgz"
  code = (base / "planes43/upstream.py.txt").read_bytes()
  method = engine.policy()
  pin = engine.fingerprint(method)
  raw = tmp_path / "raw"
  relations = {"raw/" + k: v for k, v in isolation.prepare(raw).items()}
  args = ({"raw": raw}, [], relations)
  dest = tmp_path / "original"
  h = engine.build(args, dest, archive, code, pin)
  judges, _, links, record = engine.trusted(dest, h, method, args)
  assert record["states"] == {"pass": 3, "indeterminate": 9}
  assert {k for k, v in links.items() if v["task"]} == {"raw/inherited", "raw/complete", "raw/template"}
  for k in ("raw/inherited", "raw/template"):
    link = links[k]
    g, _, _, stamp = judges[link["scope"]]
    name = stamp["entries"][link["source"]]["subject"]
    packet = engine.read(g.restored(stamp) / "parts" / name / "packet.json")
    for trial in ("reference", "missing", "invalid"):
      f = tmp_path / "candidate"
      f.write_bytes(obj(packet["choices"][trial]))
      q = engine.score(args, dest, h, k, f)
      assert ("deliverable" in q) == (q["status"] == "pass") == (trial == "reference")
      if "deliverable" in q:
        d = q["deliverable"]
        assert d["decision"] == q["decision"]["digest"] and d["product_release"] is False
        if link["scope"] == "declared":
          assert all(len(r["commands"]) == r["verification"]["strokes"] for r in d["programs"])
        else:
          assert all(s["remaining_gbps"] >= 100 for s in d["planes"].values())
  with pytest.raises(ValueError):
    engine.score(args, dest, h, "raw/short_bank", f)
  rev = deepcopy(relations)
  rev["raw/inherited"].reverse()
  with pytest.raises(ValueError):
    engine.trusted(dest, h, method, (args[0], [], rev))
  (raw / "inherited" / "f00").write_bytes(obj(isolation.matrix(1)))
  with pytest.raises(ValueError):
    engine.trusted(dest, h, method, args)
  second = tmp_path / "changed"
  p = engine.build(args, second, archive, code, pin, (dest, h))
  _, _, new, rec = engine.trusted(second, p, method, args)
  assert engine.read(second / "clock.json")["read"] == 1
  assert new["raw/inherited"]["reason"] == "matrix_address" and not new["raw/inherited"]["task"]
  fresh = tmp_path / "cold"
  q = engine.build(args, fresh, archive, code, pin)
  assert engine.trusted(fresh, q, method, args)[-1]["identity"] == rec["identity"]
  (second / "data" / "links.json").write_text("{}")
  with pytest.raises(ValueError):
    engine.trusted(second, p, method)
