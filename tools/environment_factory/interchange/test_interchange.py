"""Adversarial and metamorphic checks for a raw-catalogue release, including incremental changes."""

from copy import deepcopy
from pathlib import Path
import sys
from itertools import product

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_release as factory  # noqa:E402
from catalog_study import proof, kernel, lib  # noqa:E402
from catalog_release import study, decode  # noqa:E402
from source_units import records, site, partition  # noqa:E402

DECLARATION = b"""manufacturer: Demo
model: Product X
slug: demo-x
u_height: 1.5
weight: 8.2
weight_unit: lb
is_full_depth: true
"""
HEAD = b"Name,Layout,MinKeys,MaxKeys,Features\r\n"
GALLERY = HEAD + b"Ana 45,ergo,40,45,split\r\n"
PRINT = b"id,name,nKeysMin,nKeysMax,onePiece\nana,Ana-45,40,45,0\n"


def keyboard(lo=40, hi=45, pieces=2):
  return study.recipe("keyboard", dict(small=lo, large=hi, bodies=pieces), {}, study.tables())


def cabinet(mass=9072, limit=1133980, depth=True):
  return study.bind(
    dict(
      rack=dict(height_u=42, rack_width_in=19, limit_g=limit, tare_g=43545),
      device=dict(through=depth, parts_half_u=2, gross_g=mass),
    ),
    study.tables(),
  )


def judge(rule, plan):
  return all(c["status"] == "pass" for c in kernel.assess(rule, plan)[0])


def test_multiline():
  text = b'Name,Note\r\nP,"word, word\r\nline"\r\nQ,"2"'
  a, b = list(records(text))
  assert a[:3] == (2, 3, b'Name,Note\r\nP,"word, word\r\nline"\r\n')
  assert b[:3] == (4, 4, b'Name,Note\r\nQ,"2"')
  assert site("HTTPS://github.com/One/project") == site("https://github.com/one/other") == "github.com/one"
  assert site("javascript:unsafe") == ""


def test_grouping():
  data = {k: dict(join=s.split(), location=[k]) for k, s in zip("abcd", ["x", "x y", "y", "z"])}
  result = partition(data, "test")
  assert result["a"] == result["b"] == result["c"]
  assert result["a"][1] != result["d"][1]
  assert result == partition(dict(reversed(data.items())), "test")


def test_two_sources():
  good = decode.decode({"primary": DECLARATION, "one": PRINT, "two": GALLERY})
  assert good["primary"]["facts"] == dict(parts_half_u=3, gross_g=3720, through=True)
  assert good["one"]["facts"] == good["two"]["facts"] == dict(small=40, large=45, bodies=2)
  assert good["one"]["support"] == good["two"]["support"] and good["one"]["peer_count"] == 2
  assert all(t["status"] == "pass" for t in good.values())
  for field in [b"50,split", b"45,split single", b"45,single", b",split"]:
    disputed = decode.decode({"one": PRINT, "two": GALLERY.replace(b"45,split", field)})
    assert {d["status"] for d in disputed.values()} == {"indeterminate"}
    assert disputed["one"]["support"] != good["one"]["support"]


@pytest.mark.parametrize(
  "bad",
  [
    b"",
    b"\0",
    DECLARATION + b"weight: 4\n",
    DECLARATION + b"annotate: &x [a]\nkey: *x",
    DECLARATION.replace(b"lb", b"stone"),
    DECLARATION.replace(b"1.5", b"1.25"),
    DECLARATION.replace(b"1.5", b"0"),
    DECLARATION.replace(b"8.2", b".inf"),
    DECLARATION.replace(b"true", b"1"),
    DECLARATION.replace(b"true", b"on"),
    DECLARATION + b"---\nn: 1",
    DECLARATION.replace(b"lb", b""),
    DECLARATION.replace(b"8.2", b"0"),
    DECLARATION + b"unused: !!python/tuple [1,2]\n",
    GALLERY.replace(b"split", b"split,more"),
    PRINT.replace(b"40", b"0"),
  ],
)
def test_fail_closed(bad):
  assert decode.decode({"sample": bad})["sample"]["status"] == "indeterminate"


def test_second_reader(monkeypatch):
  saved = decode.yaml_replay

  def changed(texts, fields):
    data = saved(texts, fields)
    data[0]["u_height"] = 2
    return data

  monkeypatch.setattr(decode, "yaml_replay", changed)
  assert decode.decode({"sample": DECLARATION})["sample"]["issues"] == ["yaml_divergence"]


def test_units():
  assert decode.quantity(dict(x=decode.Decimal(1), u="oz"), ["mass_down", "x", "u"]) == 28
  assert decode.quantity(dict(x=decode.Decimal(1), u="oz"), ["mass_up", "x", "u"]) == 29
  changed = deepcopy(cabinet())
  changed["study"]["form"]["units"]["mass"] = "half_U"
  with pytest.raises(lib.Outside):
    kernel.validate(changed)
  with pytest.raises(ValueError):
    proof.describe(changed)
  with pytest.raises(lib.Outside):
    keyboard(40, 30)
  with pytest.raises(lib.Outside):
    study.eligible("rack", dict(rack_width_in=23))


def test_address_and_wiretime():
  r = keyboard(42, 42, 1)
  assert judge(r, [0, 0, 2, 0, 0, 0])
  assert not judge(r, [0, 0, 0, 0, 0, 2])
  assert not judge(r, [0, 2, 2, 0, 0, 0])
  assert not judge(r, [0, 2, 0, 0, 0, 0])
  assert not judge(keyboard(), [0, 0, 2, 0, 0, 0])
  assert judge(keyboard(), [0, 0, 1, 0, 0, 1])
  assert not judge(keyboard(40, 49), [0, 0, 1, 0, 0, 1])
  for n, possible in enumerate((proof.addresses(0), proof.addresses(1))):
    for v in possible.values():
      assert len({p[0] for p in v["parts"]}) == len(v["parts"])
      assert v["cycles"] <= [205, 225][n]
  for p in product(range(6), repeat=3):
    for side in (0, 1):
      values = p + ((0, 0, 0)) if side == 0 else (0, 0, 0) + p
      checks, _ = kernel.assess(r, list(values))
      assert (p in proof.addresses(side)) == all(
        c["status"] == "pass" for c in checks if c["id"].split("/")[0] not in {"channels", "local"}
      )


def test_rollout():
  p = [5] * 6
  assert judge(cabinet(), p)
  assert judge(cabinet(mass=10145), p)
  assert not judge(cabinet(mass=10146), p)
  assert judge(cabinet(limit=164265), p)
  assert not judge(cabinet(limit=164264), p)
  assert not judge(cabinet(), [10, 3, 2, 0, 7, 8])
  with pytest.raises(lib.Outside):
    study.solve(cabinet(mass=500000))
  side = deepcopy(cabinet())
  side["observed"]["device"]["parts_half_u"] = 6
  depth = study.bind(side["observed"], study.tables())
  side["observed"]["device"]["through"] = False
  front = study.bind(side["observed"], study.tables())
  assert not judge(depth, p) and judge(front, p)


@pytest.mark.parametrize("rule", [cabinet(), keyboard(), keyboard(50, 50, 1)])
def test_certificate_and_all_actions(rule):
  model = study.formulation(rule)
  stats, ticket, controls = study.solve(rule)
  assert stats["feasible"] == ticket["feasible"] > 1
  assert ticket["maximum"] > ticket["minimum"] == proof.prove(rule, ticket)
  assert all(model.admits(c) for c in proof.alternatives(proof.describe(rule)))
  for k in ("alternative", "conservation", "reference"):
    assert proof.calculate(rule, controls[k]) == kernel.assess(rule, controls[k]["plan"])[1]["value"]
  with pytest.raises(ValueError):
    proof.prove(rule, dict(ticket, minimum=0))
  for k in ("invalid", "short", "boolean", "fraction", "claim", "missing", "absent", "initial"):
    assert proof.calculate(rule, controls[k]) is None


def test_end_to_end(tmp_path):
  src = tmp_path / "input"
  src.mkdir()
  page = src / "unlabelled"
  page.write_bytes(GALLERY + b"Bee,ortho,42,42,single\r\n")
  first = tmp_path / "a"
  a = factory.build([src], first)
  assert a["records"] == 2 and a["stages"]["keyboard"]["tasks"] == 2
  name = "directbanks"
  run = factory.trusted(first, a["pin"], [src])
  tier = run / "products" / name / "release/harbor/primary/tasks"
  task = next(tier.iterdir())
  ok = factory.score([src], first, a["pin"], name, task.name, task / "solution/design.json")
  assert ok["status"] == "pass"
  (src / "untitled").write_bytes(PRINT.replace(b"45,0", b"58,0"))
  with pytest.raises(ValueError):
    factory.trusted(first, a["pin"], [src])
  two = factory.build([src], tmp_path / "b", prior=(first, a["pin"]))
  fresh = factory.build([src], tmp_path / "c")
  assert two["semantic"] == fresh["semantic"] != a["semantic"]
  assert two["stages"]["keyboard"]["admission"] == {"pass": 1, "indeterminate": 2}
  (task / "solution/design.json").write_text("{}")
  with pytest.raises(ValueError):
    factory.trusted(first, a["pin"])
