"""Conservation, discrete attainability, scoped inputs and invalidation on arbitrary new dossiers."""

from __future__ import annotations
from itertools import product, combinations
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import service  # noqa: E402
from service import lots, lib, kernel, proof, design, recipe, judge  # noqa:E402
import nameplates as name  # noqa:E402

PAGE = b"""<html><body><main><dl><dt>Capacity</dt><dd>32 MW</dd></dl><article>
<h2>Project Description</h2>
<section><p>The proposed facility would consist of a total of twelve (12) 3-MW diesel-fired generators
that would be used exclusively to provide up to 32 megawatts of backup emergency generation for a data center.</p>
<p>Ten (10) of the generators would be dedicated to plant loads and two (2) of the generators would be used for auxiliary services.</p></section>
</article><footer>Regulations on facilities between 5 and 400 MW</footer></main></body></html>"""
CELL = "Operation of 13 emergency generators. Total thermal input of 30 MWth. 10 x 2.1 MWth (New MCP) 3 x 3 MWth"
NOTE = "There are 13 standby generators, with a total thermal input of 30 MWth."
MORE = "The total thermal input is 30 MWth."


def test_two_boundaries():
  elec, e = name.electrical(PAGE)
  assert elec == dict(boundary="electrical_output", tiers=[[12, 3000]])
  assert e["declared_limit_kw"] == 32000 and e["nameplate_sum_kw"] == 36000
  thermal, t = name.thermal(CELL, NOTE, MORE)
  assert thermal == dict(boundary="thermal_input", tiers=[[10, 2100], [3, 3000]]) and len(t["entries"]) == 2
  b = design.solve(recipe(elec))
  assert b[0]["value"] == 18000 and b[0]["attained"]


@pytest.mark.parametrize(
  "from_text,to_text",
  [
    (b"32 MW", b"31 MW"),
    (b"3-MW", b"3-MVA"),
    (b"3-MW", b"3-mW"),
    (b"3-MW", b"3-MWth"),
    (b"3-MW", b"3 MW/h"),
    (b"3-MW", b"3.1421 MW"),
    (b"twelve", b"nine"),
    (b"(12)", b"(11)"),
    (b"Ten (10)", b"Nine (9)"),
    (b"would consist", b"would not consist"),
    (b"total of", b"maximum of"),
    (b"<p>The", b"<p>Superseded. The"),
    (b"<section>", b'<section style="display:none">'),
  ],
)
def test_claim_fault(from_text, to_text):
  with pytest.raises(lib.Outside):
    name.electrical(PAGE.replace(from_text, to_text, 1))


@pytest.mark.parametrize(
  "from_text,to_text",
  [
    ("13 emergency", "12 emergency"),
    ("10 x", "~10 x"),
    ("10 x", "at least 10 x"),
    ("10 x", "9 x"),
    ("2.1 MWth", "2.1 MW"),
    ("2.1 MWth", "2.1 mWth"),
    ("2.1 MWth", "2.1 MWh"),
    ("2.1 MWth", "2.1 MWth/h"),
    ("2.1 MWth", "2.2 MWth"),
    ("2.1 MWth", "2.11 MWth"),
    ("Operation", "Historical operation"),
    ("3 x 3 MWth", "3 x 3 MWth or 2 x 4 MWth"),
  ],
)
def test_inexact_schedule(from_text, to_text):
  with pytest.raises(lib.Outside):
    name.thermal(CELL.replace(from_text, to_text), NOTE, MORE)


def test_precision_and_companion():
  assert name.thermal(CELL, NOTE, "Total thermal input of approximately 30 MWth.")[0]["tiers"]
  with pytest.raises(lib.Outside):
    name.thermal(CELL, NOTE, "Total thermal input of 29.9 MWth.")
  with pytest.raises(lib.Outside):
    name.thermal(CELL, NOTE, "The installation comprises 17 standby generators.")
  with pytest.raises(lib.Outside):
    name.thermal(CELL, NOTE, "The rated capacity is invalid.")


def compositions(n):
  for p in combinations(range(n + 5), 5):
    breaks = (-1, *p, n + 5)
    yield [b - a - 1 for a, b in zip(breaks, breaks[1:])]


@pytest.mark.parametrize(
  "tiers", [[[9, 300]], [[2, 1600], [4, 2000]], [[3, 600], [3, 1700]], [[2, 53], [2, 211], [1, 311]]]
)
def test_every_routing_and_no_false_bound(tiers):
  r = recipe(dict(boundary="thermal_input", tiers=tiers))
  matrix = design.layout(r)
  prices = set()
  for rows in product(*(compositions(n) for n, _ in tiers)):
    plan = list(rows)
    answer = kernel.assess(r, plan)[1]
    assert answer == matrix.check(plan)[1]
    cost = proof.calculate(r, dict(plan=plan))
    assert (answer["value"] if answer else None) == cost
    if cost:
      prices.add(cost)
  if prices:
    assert min(prices) >= proof.bound(r)
    with pytest.raises(proof.Inconclusive):
      proof.excluded(tiers, min(prices))
    if len(prices) > 1:
      m, ticket, choices = design.solve(r)
      if ticket:
        assert m["value"] == min(prices) == proof.prove(r, ticket)
  else:
    assert design.solve(r)[1] is None


def test_fixed_assignment_stronger_than_independent_partition():
  # A mixed schedule can balance each surviving pair alone without having a common wiring.
  tiers = [[1, 510], [1, 590], [6, 3340], [9, 3740], [4, 4400]]
  r = recipe(dict(boundary="thermal_input", tiers=tiers))
  m, ticket, choices = design.solve(r)
  assert proof.bound(r) == 36200 < proof.prove(r, ticket) == 36340 and ticket["cut"]["survivor_options"] == 12
  assert m["contrast"] > m["value"]
  with pytest.raises(proof.Inconclusive):
    proof.excluded(tiers, m["value"])
  for k in ["value", "cut", "witness"]:
    bad = deepcopy(ticket)
    bad[k] = None
    with pytest.raises(ValueError):
      proof.prove(r, bad)
  # The threshold for bank 1 cannot be repaired by reoptimising the routing after a loss.
  assert proof.calculate(r, choices["reference"]) == m["value"]
  trial = dict(plan=[[n, 0, 0, 0, 0, 0] for n, _ in tiers])
  assert proof.calculate(r, trial) is None


def test_candidate_attestation():
  r = recipe(dict(boundary="electrical_output", tiers=[[12, 3000]]))
  seal = lib.digest(b"source")
  link = dict(origin="urn:" + seal, seal=seal, extractor=seal, evidence=seal, facts=lib.fingerprint(r["observed"]))
  m, proofs, choices = design.solve(r)
  packet = service.packet("D1", r, link, proofs, choices)
  for key, status in [
    ("reference", "pass"),
    ("alternative", "pass"),
    ("relabel", "pass"),
    ("claim", "fail"),
    ("negative", "fail"),
    ("fraction", "fail"),
    ("boolean", "fail"),
    ("absent", "indeterminate"),
    ("invalid", "error"),
  ]:
    decision, reward = judge(packet["profile"], packet["certificate"], packet["choices"][key])
    assert decision["status"] == status
    assert decision["product_release"] is False and reward["quality_available"] == (status == "pass")
    assert int(key in ["reference", "relabel"]) == reward["rewards"]["at_bound"]
  modified = deepcopy(packet["certificate"])
  modified["proof"]["value"] = 1
  with pytest.raises(ValueError):
    judge(packet["profile"], modified, choices["reference"])


@pytest.mark.parametrize(
  "tiers", [[[True, 2]], [], [[1, 0]], [[12, -2]], [[129, 30]], [[50, 30000]], [[12, 3], [12, 3]]]
)
def test_boundaries(tiers):
  with pytest.raises(lib.Outside):
    design.layout(recipe(dict(boundary="electrical_output", tiers=tiers)))


def test_cold_and_incremental_regeneration(tmp_path):
  src = tmp_path / "raw"
  path = src / "arbitrary title" / "renamed.unknown"
  path.parent.mkdir(parents=True)
  path.write_bytes(PAGE)
  a = tmp_path / "first"
  result = lots.build(service, src, a)
  assert result["classes"] == 1 and result["tasks"] == 1
  pin = result["content"]
  root = a / "batch/release/harbor/primary/tasks"
  task = next(root.iterdir())
  candidate = task / "solution/design.json"
  assert lots.score(service, src, a, pin, task.name, candidate)["status"] == "pass"
  b = tmp_path / "again"
  assert lots.build(service, src, b)["content"] == pin
  path.write_bytes(PAGE.replace(b"3-MW", b"3-MVA"))
  with pytest.raises(ValueError):
    lots.score(service, src, a, pin, task.name, candidate)
  invalid = lots.build(service, src, tmp_path / "next", reuse=(a, pin))
  assert invalid["decisions"] == dict(indeterminate=1) and invalid["cached"] == 0 and invalid["content"] != pin
  path.write_bytes(PAGE)
  candidate.write_text('{"plan":[]}')
  with pytest.raises(ValueError):
    lots.trusted(service, src, a, pin)
