"""Boundary, mutation and finite-exhaustion checks for physically scoped cable counts."""

from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
from itertools import product
from pathlib import Path
import random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corridors as c  # noqa:E402
import book_tables as tables  # noqa:E402
from fabric_tables import Outside, fields, quantities, project  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402


def document():
  names = [
    "SU Count",
    "Node Count",
    "GPU Count",
    "Leaf Switch Count",
    "Spine Switch Count",
    "Compute + UFM Node Cable Count",
    "Leaf-Spine Cable Count",
  ]
  head = "".join("<th>" + a + "</th>" for a in names)
  records = [
    "".join(f"<td>{q}</td>" for q in row) for row in [[1, 16, 128, 4, 2, 130, 128], [2, 32, 256, 8, 4, 258, 256]]
  ]
  rows = "".join("<tr>" + row + "</tr>" for row in records)
  return (
    "<html><body><article><table><thead><tr>"
    + head
    + "</tr></thead><tbody>"
    + rows
    + "</tbody></table></article></body></html>"
  ).encode()


def grid():
  return tables.html(document())[0][0]


def fixture(counts=(252, 256)):
  scale = dict(units=1, nodes=31, gpus=248, leaves=8, spines=4)
  tiers = ["compute_ufm", "leaf_spine", "spine_core"]
  if len(counts) == 3:
    scale["cores"] = 3
  return c.recipe(dict(scale=scale, populations=[[tiers[i], n] for i, n in enumerate(counts)]))


def test_matrix_coverage_and_changed_view():
  g = grid()
  assert fields(g)[-2:] == ["compute_ufm", "leaf_spine"]
  assert quantities(g)[1]["gpus"] == 256
  token = dict(match=True, shape=g.shape)
  entries = {"doc": [g]}
  assert len(project(entries, {"doc": {g.source: token}})[2]) == 2
  other = tables.html(document().replace(b">256</td>", b">264</td>"))[0][0]
  assert not project({"doc": [other]}, {"doc": {g.source: token}})[2]
  assert not project(entries, {})[2]
  second = replace(g, source="table/1", rows=((*(g.rows[0][:-1]), "200"), g.rows[1]))
  items, blocked, usable = project({"doc": [g, second]}, {"doc": {g.source: token, second.source: token}})
  assert len(usable) == 1 and blocked["competing_configurations"] == 1
  assert items["doc/table/1"]["conflicts"] == [0]


@pytest.mark.parametrize(
  ("find", "insert"),
  [
    (b"<table>", b"<table style='display:none'>"),
    (b"<article>", b"<article hidden>"),
    (b"<td>16", b"<td aria-hidden='true'>16"),
    (b">16</td>", b"><del>16</del></td>"),
    (b"<td>16", b"<td colspan='0'>16"),
    (b"<td>128", b"<td rowspan='3'>128"),
    (b"<td>4", b"<td colspan='2'>4"),
    (b"<td>16", b"<td onclick='no'>16"),
    (b"<th>Node", b"<th class='invisible'>Node"),
  ],
)
def test_screening(find, insert):
  raw = document().replace(find, insert)
  assert raw != document()
  try:
    results, reasons, _ = tables.html(raw)
  except Outside:
    return
  assert not results and reasons


@pytest.mark.parametrize(
  ("old", "new"),
  [
    (b"Node Count", b"GPU Count"),
    (b"GPU Count", b"GPU Count per host"),
    (b"Leaf-Spine Cable Count", b"Leaf-Spine Cable Count (k)"),
    (b">128</td>", b">128.00</td>"),
    (b">128</td>", b">128 (estimated)</td>"),
    (b">128</td>", b">0</td>"),
    (b">128</td>", b">1,28</td>"),
    (b">16</td>", b">16<sup>a</sup></td>"),
    (b">16</td>", b">15</td>"),
    (b">8</td>", b">7</td>"),
    (b">2</td>", b">1</td>"),
  ],
)
def test_no_header_or_denominator_guess(old, new):
  raw = document().replace(old, new)
  assert raw != document()
  with pytest.raises(Outside):
    quantities(tables.html(raw)[0][0])


def test_multilevel_and_incomplete_core():
  g = grid()
  head = (
    g.columns[:3]
    + tuple(("Switch Counts", role) for role in ("Leaf", "Spine", "Core"))
    + tuple(("Cable Counts", tier) for tier in ("Node-Leaf", "Leaf-Spine", "Spine-Core"))
  )
  raw = replace(g, columns=head, rows=(("1", "16", "128", "4", "2", "–", "128", "128", "–"),))
  assert quantities(raw)[0]["cores"] is None
  with pytest.raises(Outside, match="core_cable_mismatch"):
    quantities(replace(raw, rows=(raw.rows[0][:-1] + ("128",),)))


def test_assigned_counts_and_loss_are_local():
  rule = fixture()
  r = c.solve(rule)
  for item, ok in r[2].items():
    score = c.proof.calculate(rule, ok)
    if type(ok) is not dict or "plan" not in ok or len(ok) > 1:
      assert score is None
      continue
    try:
      observations, metric = c.kernel.assess(rule, ok["plan"])
    except Rejected:
      assert score is None
      continue
    assert (metric is None) == (score is None)
    assert all(x["status"] == "pass" for x in observations) == (score is not None)
  assert r[0]["value"] == 9504 and r[0]["ablations"]["nominal"]["rejected"]
  case = deepcopy(r[2]["reference"])
  case["plan"][1][0] += 1
  case["plan"][1][1] -= 1
  case["plan"][2][0] -= 1
  case["plan"][2][1] += 1
  # Same inventory and same tray totals, different failure exposure by class.
  hard, metric = c.kernel.assess(rule, case["plan"])
  assert metric is None
  assert {x["rule"] for x in hard if x["status"] == "fail"} == {"retained_after_loss"}


def test_each_rating_is_discrete():
  study = c.kernel.STUDY
  for idx, (actual, fee) in enumerate(c.proof.choices(study)):
    at = c.kernel.bank(study, idx, actual)
    assert at["area"] <= at["allowable"] and at["mass"] <= at["payload"] and fee == at["fee"]
    over = c.kernel.bank(study, idx, actual + 1)
    assert over["mass"] > over["payload"] or over["area"] > over["allowable"]


def test_exact_cut_on_odd_tiers():
  rng = random.Random(238)
  lengths = [3, 1, 2]
  for qty in ((2, 3), (7, 7), (3, 5, 3), (4, 6, 5), (7, 4, 6)):
    splits = [[v for v in product(range(q // 2 + 1), repeat=3) if sum(v) == q] for q in qty]
    plans = {tuple(map(sum, zip(*a, strict=True))) for a in product(*splits)}
    for _ in range(64):
      limits = [rng.randrange(0, sum(qty)) for _ in range(3)]
      feasible = [
        sum(a * b for a, b in zip(p, lengths, strict=True))
        for p in plans
        if all(x <= n for x, n in zip(p, limits, strict=True))
      ]
      assert c.proof.cheapest(qty, limits, lengths, 1) == min(feasible, default=None)


@pytest.mark.parametrize("amount", [True, 0, -1, 1, 256.0, "128", 100001, None])
def test_input_abstention(amount):
  r = fixture((amount, 512))
  with pytest.raises(Outside):
    c.kernel.validate(r)


def test_counts_and_kit_revision_retract_certificate():
  r = fixture()
  old = c.proof.certificate(r)
  newer = fixture((238, 259, 351))
  with pytest.raises(ValueError):
    c.proof.prove(newer, old)
  assert c.proof.certificate(newer)["value"] == c.minimum(newer)[1]
  changed = deepcopy(r)
  changed["study"]["diameter_tolerance_um"] = 0
  with pytest.raises(Outside):
    c.kernel.validate(changed)
  with pytest.raises(Outside, match="outside_catalog"):
    c.solve(fixture((100000, 100000)))
