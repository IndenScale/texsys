"""Semantics of cross-source matching, mechanical tests and cycle budgets."""

from copy import deepcopy
from itertools import combinations, product
from pathlib import Path
import sys
import random

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import indexed as trial  # noqa:E402
import correspondence as corr  # noqa:E402
from indexed import kernel, proof, press, local  # noqa:E402
from paired_input import compress  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402


def material():
  code = 0x12340002
  matrix = {"rows": 2, "cols": 3}
  via = []
  kle = []
  layout = []
  for i in range(6):
    r, c = divmod(i, 3)
    via.append(dict(row=r, col=c, x=c + 4, y=r))
    kle.append(dict(labels=[f"{r},{c}"], x=c, y=r + 1, decal=False))
    layout.append(dict(matrix=[r, c], x=c, y=r))
  raw = dict(
    address=dict(value=code),
    kle=dict(value=kle),
    via=dict(value=dict(vendorProductId=code, matrix=matrix, layouts=dict(keys=via))),
  )
  firmware = dict(
    key=code, metadata=dict(matrix_size=dict(matrix), parse_errors=0, layouts=dict(A=dict(layout=layout)))
  )
  return dict(metadata=raw, key=code), firmware


def test_identity_requires_agreement():
  a, b = material()
  audit, rows = corr.reconcile(a, [b])
  assert audit["logical"] == audit["confirmed"] == 1
  assert compress(rows, audit["dimensions"])["variants"][0][-1] == [1, 2, 20, 12, 8, 8]
  for cases, reason in (
    ([], "missing_firmware"),
    ([b, b], "multiple_firmware"),
    ([dict(b, key=b["key"] + 1)], "firmware_identity"),
  ):
    assert corr.reconcile(a, cases)[0]["blocker"] == reason
  b["metadata"]["layouts"]["A"]["layout"][0]["x"] = 1
  b["metadata"]["layouts"]["A"]["layout"][1]["x"] = 0
  log, rows = corr.reconcile(a, [b])
  assert not rows and log["logical"] == 1 and log["conflicts"] == {"address_position_swap": 1}


def test_same_centers_wrong_span_and_independent_conflict():
  a, b = material()
  a["metadata"]["kle"]["value"][2]["x"] = 3
  audit, rows = corr.reconcile(a, [b])
  assert not rows and audit["blocker"] == "independent_layout_disagrees"
  a["metadata"]["via"]["value"]["layouts"]["keys"][0].update(w=0.5, x=4.25)
  audit, rows = corr.reconcile(a, [b])
  assert not rows and audit["conflicts"]["size_difference"] == 1


def test_alternatives_are_conditional_and_budgeted(monkeypatch):
  a, b = material()
  ref = a["metadata"]
  layout = ref["via"]["value"]["layouts"]
  last = layout["keys"].pop()
  layout.update(labels=["shift"], optionKeys={"0": {"0": [last], "1": [dict(last, w=2)]}})
  last_raw = ref["kle"]["value"][-1]
  last_raw.update(labels=["1,2"] + [None] * 7 + ["0,0"], rotation_angle=0, x2=0, y2=0)
  ref["kle"]["value"].append(dict(last_raw, labels=["1,2"] + [None] * 7 + ["0,1"], x=7, y=5, width=2))
  macro = b["metadata"]["layouts"]
  macro["B"] = deepcopy(macro["A"])
  macro["B"]["layout"][-1]["w"] = 2
  audit, rows = corr.reconcile(a, [b])
  assert len(rows) == 2 and audit["logical"] == 4 and audit["confirmed"] == 2
  assert audit["bindings"] == {"0": [dict(macro="A", options=[0])], "1": [dict(macro="B", options=[1])]}
  monkeypatch.setattr(corr, "BUDGET", 1)
  audit, rows = corr.reconcile(a, [b])
  assert audit["blocker"] == "configuration_budget" and not rows


@pytest.mark.parametrize("bad", [False, True, "1", 0.000001, 1e20, -257, float("nan"), None])
def test_no_approximate_materials(bad):
  with pytest.raises(corr.Missing):
    corr.coord(bad)


def fixture(shifts=(0, 0, 0), cols=4):
  keys = [[i, j, x + 8 * j + 4, 8 * i + 4, 8, 8] for i, x in enumerate(shifts) for j in range(cols)]
  return trial.recipe(dict(matrix=[len(shifts), cols], ticks_per_u=8, variants=[keys]))


@pytest.mark.parametrize(
  ("i", "value"), [(0, -1), (1, 4), (1, False), (2, 0), (2, 5), (3, 4.0), (4, 9), (5, 3), (5, 100)]
)
def test_physical_limits(i, value):
  r = fixture()
  r["observed"]["variants"][0][0][i] = value
  with pytest.raises(local.Outside):
    kernel.validate(r)


def test_order_switch_cost_and_invalid_budget():
  r = fixture(cols=6)
  keys = r["observed"]["variants"][0]
  # Three disjoint triples. Move the single alternate stroke into the middle to exceed the cycle limit.
  plan = [8, 8, 8, [0, 14, 6, 20, 18, 3]]
  trace, n, codes = kernel.execute(keys, 8, plan[:3], plan[-1])
  assert n == 1 and len(set(codes)) == 18 and len(trace) == 15
  assert proof.calculate(r, dict(plan=plan)) == 16
  shuffled = [*plan[:3], [0, 3, 14, 6, 20, 18]]
  assert kernel.assess(r, shuffled)[0][-1]["status"] == "fail"
  assert proof.calculate(r, dict(plan=shuffled)) is None
  assert kernel.assess(r, plan)[1]["value"] == 16


@pytest.mark.parametrize("command", [[0, 0], [0, -1], [True], [2.0], [1], [33], None, [[1]]])
def test_reject_disallowed_command(command):
  rule = fixture()
  plan = [8, 8, 0, command]
  assert proof.calculate(rule, dict(plan=plan)) is None
  with pytest.raises(Rejected):
    kernel.assess(rule, plan)


def fault_table(n, strokes):
  base = [tuple(sorted(part)) for part in strokes]
  fingerprints = {tuple(base)}
  for a in range(n):
    fingerprints.add(tuple(tuple(k for k in part if k != a) for part in base))
    for b in range(a):
      fingerprints.add(tuple(tuple(sorted(a if k == b else b if k == a else k for k in part)) for part in base))
  return len(fingerprints) == 1 + n + n * (n - 1) // 2


def test_defect_survives_all_keys_touched():
  r = fixture(cols=6)
  metrics, ticket, samples = trial.solve(r)
  for label, ok in [("reference", True), ("permutation", True), ("alternative", True), ("alias", False)]:
    plan = samples[label]["plan"]
    trace, _, _ = kernel.execute(r["observed"]["variants"][0], 8, plan[:3], plan[3])
    strokes = [(i, j) if j is not None else (i,) for _, i, j in trace]
    assert set().union(*strokes) == set(range(18))
    assert fault_table(18, strokes) == ok
  assert metrics["value"] == ticket["value"]
  with pytest.raises(ValueError):
    proof.prove(r, dict(ticket, value=ticket["value"] + 1))
  assert press.solve(press.recipe(r["observed"]))[0]["value"] >= metrics["value"]


def brute(keys, base):
  # Enumerate all command subsets without triple reduction. Sorting by mode minimizes changes.
  dx, dy, step = base
  commands = []
  for (i, (r, c, x, y, *_)), (j, (a, b, u, v, *_)) in product(enumerate(keys), repeat=2):
    for k in range(2 if step else 1):
      if a != r and b != c and u - x == dx + k * step and v - y == dy:
        commands.append((k, i, j))
  best = 0
  for n in range(2, len(commands) + 1):
    for strokes in combinations(commands, n):
      touched = {v for _, i, j in strokes for v in (i, j)}
      benefit = len(touched) - n - int(len({k for k, _, _ in strokes}) == 2)
      if benefit <= best:
        continue
      signatures = {tuple(t for t, (_, i, j) in enumerate(strokes) if v in (i, j)) for v in touched}
      if len(signatures) == len(touched):
        best = benefit
  return best


def test_independent_optimization():
  rng = random.Random(187)
  for _ in range(65):
    keys = [[i, i, x, y, 8, 8] for i, (x, y) in enumerate(rng.sample(list(product(range(4, 29, 8), repeat=2)), 8))]
    bank = proof.graph(keys, 8)
    for mount in [(8, 0, 8), (-8, 8, 8), (8, 8, 0), (0, 8, 8)]:
      expected = brute(keys, mount)
      one, two = proof.pair(bank, mount)
      assert expected == max(proof.components(one), proof.components(two), proof.pack(one + two) - 1)
      assert trial.optimizer(keys, 8, mount)[0] == expected


def test_global_small_lot_minimum():
  for shifts in [(0, 0, 0), (0, 2, 0), (0, 2, 6)]:
    r = fixture(shifts, 3)
    groups = r["observed"]["variants"]
    kernel.validate(r)
    best = max(brute(groups[0], setting) for setting in proof.SETTINGS)
    expected = 9 - best if best else 0
    assert proof.certificate(r)["value"] == expected


def test_datum_change_and_no_hypothetical_singles():
  r = fixture()
  t = proof.certificate(r)
  r2 = fixture((0, 3, 6))
  r2["observed"]["variants"].extend(r["observed"]["variants"])
  kernel.validate(r2)
  with pytest.raises(ValueError):
    proof.prove(r2, t)
  with pytest.raises(local.Outside):
    trial.solve(fixture((0,), 3))
