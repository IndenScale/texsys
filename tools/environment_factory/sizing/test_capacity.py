"""Ground truth from explicit enumeration, exact arithmetic and physically scoped input mutations."""

from collections import Counter
from copy import deepcopy
from itertools import product
import os
from pathlib import Path
from random import Random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sizing as factory  # noqa: E402
from binding import ROOT, fingerprint  # noqa: E402
import assessment  # noqa: E402
import comparison  # noqa: E402
import controls  # noqa: E402
import criteria  # noqa: E402
import datasheet  # noqa: E402
import optimizer  # noqa: E402
from intake import encode  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402

sys.path.insert(0, str(ROOT / "benchmarks/transfer/declarations"))
import stress  # noqa: E402


def recipe(name, f):
  return dict(family=name, field="capacity", observed=f, study=deepcopy(factory.CHOICES[name]))


def thermal():
  return recipe(
    "recovery",
    dict(
      target_kj=3_600_000,
      equipment=[
        dict(model=t, kw=w, approach_mk=4000, width_mm=d, height_mm=1500, depth_mm=800)
        for t, w, d in [("X", 1, 300), ("Y", 2, 400)]
      ],
    ),
  )


def electric():
  return recipe(
    "reserve", dict(total_w=80000, racks=[dict(count=2, w=40000, cooling="air")], ups=[dict(count=4, va=50000)])
  )


def contract(r):
  key = "sha256:" + "0" * 64
  return assessment.bind(
    r, dict(seal=key, origin="urn:" + key, evidence="signed", facts=fingerprint(r["observed"]), extractor="v1")
  )


def classify(p, x):
  return assessment.evaluate(p, encode(dict(plan=x)))


def test_polarity_and_context():
  result = stress.run()
  assert result["counts"] == {"pass": 21, "blocked": 120}


def test_operating_point():
  label = "Maker AX2 Specification:"
  rating = "250 kW at 7.2 °F (4.0 °C) Approach Temperature Difference (ATD)"
  shape = "(1500 mm x 800mm x 1000mm)"
  v = datasheet.parse_column(label, rating, shape)
  assert v["width_mm"] * v["depth_mm"] == 800000 and v["kw"] == 250 and v["approach_mk"] == 4000
  for changed in (
    rating.replace("7.2", "7.3"),
    rating.replace("kW", "kWh"),
    rating.replace("4.0", "8.0"),
    rating + " max",
  ):
    with pytest.raises(Outside):
      datasheet.parse_column(label, changed, shape)
  with pytest.raises(Outside):
    datasheet.parse_column(label, rating, shape + shape)


def test_recovered_kj():
  r = thermal()
  r["study"]["concurrent_hours"] = 1000
  p = contract(r)
  a = classify(p, [[2, 0]])
  assert a["status"] == "pass" and a["quality"]["value"] == 480000 and not a["product_release"]
  b = classify(p, [[0, 1]])
  assert b["status"] == "fail" and [v["rule"] for v in b["checks"] if v["status"] != "pass"] == ["single_module_loss"]
  assert classify(p, [[0, 2]])["status"] == "pass"
  r["observed"]["target_kj"] += 1
  updated = contract(r)
  assert updated["digest"] != p["digest"] and classify(updated, [[2, 0]])["status"] == "fail"
  r["observed"]["equipment"][0]["approach_mk"] = 8000
  with pytest.raises(Outside):
    contract(r)


def test_resilience_and_ratings():
  x = [[1, 0], [1, 0], [0, 1], [0, 1]]
  p = contract(electric())
  assert classify(p, x)["quality"]["value"] == 888889
  y = [[1, 1], [1, 0], [0, 1], [0, 0]]
  assert classify(p, y)["status"] == "fail"
  r = electric()
  r["observed"]["racks"][0]["w"] = 20000
  r["observed"]["total_w"] = 40000
  single = classify(contract(r), y)
  assert [c["rule"] for c in single["checks"] if c["status"] == "fail"] == ["physical_separation"]
  for k, name in [("rating_ratio_pct", "active_capacity"), ("load_pf_pct", "apparent_capacity")]:
    r = electric()
    r["study"][k] = 80
    assert classify(contract(r), x)["quality"]["value"] == 1000000
    r["study"][k] = 79
    result = classify(contract(r), x)
    assert result["status"] == "fail" and result["quality"] is None
    assert {v["rule"] for v in result["checks"] if v["status"] == "fail"} == {name}
    assert controls.witnesses(r)["status"] == "fail"


def test_drift_and_missing(tmp_path):
  p = contract(thermal())
  x = dict(plan=[[2, 0]])
  for field, value in [("study", {"concurrent_hours": 3000}), ("observed", {"target_kj": 1})]:
    q = deepcopy(p)
    q["recipe"][field].update(value)
    assert assessment.evaluate(q, encode(x))["status"] == "indeterminate"
  for raw, status in [
    (None, "indeterminate"),
    (b"{}", "indeterminate"),
    (b'{"plan":null}', "indeterminate"),
    (b'{"plan":12,"plan":[[2,0]]}', "error"),
    (b"true", "error"),
    (b"[1]", "error"),
    (b'{"plan":[[0,2]],"pass":true}', "fail"),
  ]:
    report = assessment.evaluate(p, raw)
    assert report["status"] == status and not report["reward"] and report["quality"] is None
  for v in (False, None, 1.0, -1, 33, 10**10, "2"):
    assert classify(p, [[v, 2]])["status"] == "fail"
  a, b, c = tmp_path / "actual", tmp_path / "symlink", tmp_path / "hardlink"
  a.write_bytes(encode(x))
  b.symlink_to(a)
  assert assessment.from_file(p, a)["reward"] == 1
  assert not assessment.from_file(p, b)["reward"]
  os.link(a, c)
  assert not assessment.from_file(p, a)["reward"]


def test_independent_vectors():
  rng = Random(9042)
  for _ in range(60):
    r = electric()
    count = rng.randint(1, 3)
    per = rng.randint(1, 10) * 1000
    rating = rng.randint(1, 19) * 1000
    n = rng.randint(2, 4)
    r["observed"].update(
      total_w=count * per, racks=[dict(count=count, w=per, cooling="air")], ups=[dict(count=n, va=rating)]
    )
    r["study"].update(load_pf_pct=rng.randint(65, 100), rating_ratio_pct=rng.randint(72, 100))
    p = criteria.compile_recipe(r)
    # All bounded nonnegative per-machine assignments to one or neither feed.
    choices = [[0, 0]] + [[i, 0] for i in range(1, count + 1)] + [[0, i] for i in range(1, count + 1)]
    values = []
    for arrangement in product(choices, repeat=n):
      y = list(arrangement)
      truth = comparison.calculate(r, dict(plan=y))
      if all(max(z) <= p.upper[j][0] for j, z in enumerate(y)):
        _, out = p.check(y)
        assert (out["value"] if out else None) == truth
      else:
        assert truth is None
      if truth is not None:
        values.append(truth)
    bound = comparison.limits(r)
    solution = optimizer.solve(p)
    assert bool(values) == (solution["status"] == "pass")
    if values:
      assert bound["lower"] <= min(values) == solution["value"]


def test_multi_type():
  rng = Random(318)
  ranks = Counter()
  for _ in range(80):
    f = dict(
      racks=[dict(count=1, w=rng.randrange(1, 6) * 1000, cooling=t) for t in ["air", "liquid"]],
      ups=[dict(count=1, va=rng.randrange(3, 12) * 1000) for _ in range(4)],
    )
    f["total_w"] = sum(v["w"] for v in f["racks"])
    r = recipe("reserve", f)
    p = criteria.compile_recipe(r)
    values = []
    for locations in product(range(4), repeat=4):
      x = [[int(i == k) for k in locations] for i in range(4)]
      expected = comparison.calculate(r, dict(plan=x))
      _, cost = p.check(x)
      assert (cost["value"] if cost else None) == expected
      if cost:
        values.append(expected)
    result = optimizer.solve(p)
    ranks[result["status"]] += 1
    assert bool(values) == (result["status"] == "pass")
    if values:
      assert min(values) == result["value"] >= comparison.limits(r)["lower"]
  assert set(ranks) == {"pass", "fail"}


def test_exhaustive_heat():
  rng = Random(81341)
  for _ in range(80):
    r = thermal()
    r["observed"]["target_kj"] = rng.randint(1, 100_000_000)
    r["study"].update(concurrent_hours=rng.randint(500, 8400), max_per_type=5)
    p = criteria.compile_recipe(r)
    values = {}
    for choice in product(range(6), repeat=2):
      _, quality = p.check([list(choice)])
      if quality:
        values[choice] = quality["value"]
    assert values == {tuple(k): v for k, v in comparison.frontier(r)}
    sol = optimizer.solve(p)
    if values:
      assert sol["value"] == min(values.values())
    else:
      assert sol["status"] == "fail"


def test_dedup_invalidation(tmp_path):
  a = tmp_path / "src"
  a.mkdir()
  raw = stress.TITLE + stress.POWER
  (a / "a").write_text(raw)
  (a / "b").write_text(raw)
  f = tmp_path / "first"
  old = factory.build(a, f)
  assert (old["documents"], old["distinct"], old["classes"]) == (2, 1, 1)
  (a / "b").write_text(raw.replace("130千瓦", "135千瓦"))
  with pytest.raises(ValueError, match="Inputs changed"):
    factory.checked(a, f, old["content"], None, None)
  b = factory.build(a, tmp_path / "second", prior=(f, old["content"]))
  c = factory.build(a, tmp_path / "third")
  assert b["documents"] == b["distinct"] == 2 and b["reused"] == b["eligible"] == 1
  assert c["content"] == b["content"] != old["content"]
  (a / "a").write_text(stress.TITLE + stress.HEAT)
  incomplete = factory.build(a, tmp_path / "incomplete")
  assert incomplete["eligible"] == 0 and incomplete["facts"] == 1 and incomplete["classes"] == 0
