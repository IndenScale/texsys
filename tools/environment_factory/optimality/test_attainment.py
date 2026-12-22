"""Cross-check the lower bounds without consulting any withheld source."""

from __future__ import annotations
from copy import deepcopy
from itertools import combinations, combinations_with_replacement, product
from pathlib import Path
import sys
import os

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "src")]
import dual  # noqa:E402
from attainment import assess, digest, issue, encode  # noqa:E402
from texsys.environments.contracts import compile_contract, Outside  # noqa:E402
from texsys.environments.verify import evaluate  # noqa:E402
from texsys.environments.diagnostics import compose  # noqa:E402
from objective_cli import read  # noqa:E402


def fixture_data(reverse=False):
  cells = [[0, 0], [0, 1], [1, 1], [1, 2], [2, 0], [2, 2], [2, 3]]
  if reverse:
    cells.reverse()
  facts = dict(
    matrix=dict(
      rows=3,
      columns=4,
      sites=cells,
      layout="test",
      variant="stock",
      scan="grid",
      split=False,
      direction="ROW2COL",
      pins=dict(rows=["A", "B", "C"], cols=["P", "Q", "R", "S"]),
    )
  )
  context = dict(
    origin="unit-test", seal=digest(cells), facts=digest(facts), evidence=digest("source"), extractor="test"
  )
  return facts, context, dict(plan=([0, 1, 2, 0, 1, 2, 0][::-1] if reverse else [0, 1, 2, 0, 1, 2, 0]))


def case(reverse=False):
  f, src, design = fixture_data(reverse)
  return compile_contract("fixture", f, src), design


def test_witness_and_other_forms():
  p, w = case()
  cert = issue(p, w)
  assert cert and cert["lower"] == 3
  for order in ([0, 1, 2], [2, 0, 1], [4, 3, 1]):
    candidate = dict(plan=[order[x] for x in w["plan"]])
    hard, q = assess(p, cert, encode(candidate))
    assert hard == evaluate(p, encode(candidate)) and q["rewards"] == dict(reward=1, efficiency=1.0, at_bound=1)
  alternative = deepcopy(w)
  alternative["plan"][1] = 4
  assert issue(p, alternative) is None
  hard, q = assess(p, cert, encode(alternative))
  assert hard["status"] == "pass" and q["exact_ratio"] == [3, 4] and q["gap"] == 1
  assert q["rewards"] == dict(reward=1, efficiency=0.75, at_bound=0)


@pytest.mark.parametrize(
  ("raw", "expected"),
  [
    (None, "indeterminate"),
    (b"", "indeterminate"),
    (b"{}", "indeterminate"),
    (b'{"plan":[]}', "fail"),
    (b'{"plan":[0,0,0,0,0,0,0]}', "fail"),
    (b'{"plan":[0,1,2,0,2,1,8]}', "fail"),
    (b'{"plan":[0,1,2,0,2,1,true]}', "fail"),
    (b'{"plan":[0,1,2,0,2,1,2],"reward":1}', "fail"),
    (b'{"plan":[0],"plan":[1]}', "error"),
    (b'{"plan":[NaN]}', "error"),
    (b"!", "error"),
  ],
)
def test_status_preservation(raw, expected):
  contract, design = case()
  hard, quality = assess(contract, issue(contract, design), raw)
  assert hard == evaluate(contract, raw) and hard["status"] == expected
  assert quality["value"] is None and quality["quality_available"] is False
  assert not any(quality["rewards"].values())


def test_corrupt_or_changed_basis():
  contract, w = case()
  signed = issue(contract, w)
  for k, v in (
    ("lower", 2),
    ("direction", "max"),
    ("metric", "latency"),
    ("proof", {}),
    ("engine", digest(False)),
    ("witness", dict(plan=[0] * 7)),
    ("lower", 3.0),
    ("value", 3),
    ("decision", "forged"),
  ):
    bad = dict(signed)
    bad[k] = v
    bad["digest"] = digest({a: b for a, b in bad.items() if a != "digest"})
    with pytest.raises(ValueError):
      assess(contract, bad, encode(w))
  other, rev = case(True)
  with pytest.raises(ValueError):
    assess(other, signed, encode(rev))
  assert (
    issue(other, rev)["digest"] != signed["digest"]
    and assess(other, issue(other, rev), encode(rev))[1]["rewards"]["at_bound"] == 1
  )
  changed = deepcopy(contract)
  changed["recipe"]["study"]["frame_limit"] += 1
  with pytest.raises(Outside):
    issue(changed, w)


def test_small_full_matrix_solution():
  for mask in range(1, 512):
    sites = [(i // 3, i % 3) for i in range(9) if mask >> i & 1]
    minimum = dual.terminals({"sites": sites})["value"]
    assigned = [set() for _ in range(6)]

    def color(k):
      if k == len(sites):
        return True
      row, col = sites[k]
      left, right = assigned[row], assigned[col + 3]
      for i in range(minimum):
        if i in left or i in right:
          continue
        left.add(i)
        right.add(i)
        if color(k + 1):
          return True
        left.remove(i)
        right.remove(i)
      return False

    assert color(0)


def test_all_simple_probe_graphs():
  # The bit signatures of the full graph give a direct feasibility test.
  # Subset minimization then considers every possible probe design.
  studied = tight = 0
  for n in range(3, 7):
    pairs = list(combinations(range(n), 2))
    best = [len(pairs) + 1] * (1 << len(pairs))
    for mask in range(1, len(best)):
      incident = [0] * n
      edges = []
      for k, (a, b) in enumerate(pairs):
        if not mask >> k & 1:
          continue
        incident[a] |= 1 << k
        incident[b] |= 1 << k
        edges.append((a, b))
        best[mask] = min(best[mask], best[mask ^ (1 << k)])
      if 0 in incident or len(set(incident)) < n:
        assert best[mask] > len(pairs)
        continue
      best[mask] = min(best[mask], len(edges))
      study = dict(endpoints=list(range(n)), probes=edges)
      answer = dual.components(study)["value"]
      assert answer <= best[mask]
      studied += 1
      tight += answer == best[mask]
    print("graph-size", n, "through", studied, "exact", tight)
  assert studied == tight == 27634


def test_composed_and_parallel_probes():
  facts, src, ans = fixture_data()
  contract = compose("fixture", facts, src, ans)
  allowed = contract["recipe"]["study"]
  lower = dual.components(allowed)["value"]
  for size in range(1, len(allowed["probes"]) + 1):
    solutions = [
      list(u)
      for u in combinations(range(len(allowed["probes"])), size)
      if evaluate(contract, encode(dict(plan=u)))["reward"]
    ]
    if solutions:
      break
  assert solutions and size >= lower
  doubled = dict(allowed, probes=allowed["probes"] * 2)
  assert dual.components(doubled) == dual.components(allowed)
  with pytest.raises(ValueError):
    dual.components(dict(endpoints=["a", "b"], probes=[[0, 1], [0, 1]]))


def test_loss_quantization_against_all_assignments():
  checked = 0
  for size in range(1, 6):
    for weights in combinations_with_replacement(range(1, 6), size):
      for capacity in (2, 3):
        target = min(
          max(sum(q for i, q in enumerate(weights) if bins[i] == c) for c in range(capacity))
          for bins in product(range(capacity), repeat=size)
        )
        assigned = dict(
          active=capacity, reserve=1, it_kw=sum(weights), distribution=[dict(count=1, kw=k) for k in weights]
        )
        assert dual.loss(assigned)["value"] <= target
        checked += 1
  print("whole racks", checked)
  assert checked == 502


def test_thermal_outages():
  for rates, cost in [((20, 45, 75), (4, 8, 12)), ((50, 100, 160), (8, 13, 22))]:
    for target in (25, 2001, 7050, 10000, 22000):
      brute = []
      for n in range(2, 6):
        for sizes in combinations_with_replacement(range(3), n):
          if all(sum(rates[k] for t, k in enumerate(sizes) if t != lost) * 100 >= target for lost in range(n)):
            brute.append(sum(cost[k] for k in sizes))
      assert dual.bank(target, rates, cost, 5) == (min(brute), len(brute))


def test_pod_relaxation_independent():
  # Unbounded size DP, first choose the spine count. Includes periodic cases.
  examples = collapsed = 0
  for ports in (4, 7, 10, 16):
    for width in range(1, ports + 1):
      best = {}
      for leaf in range(width, ports + 1):
        for spine in range(2, ports):
          for n in range(1, leaf * min(ports - spine, spine - 1) // width + 1):
            if leaf > n * width:
              continue
            price = 100 * (spine + leaf) + leaf * spine + n * width
            best[n] = min(price, best.get(n, price))
      dp = [0]
      for qty in range(1, 251):
        dp.append(min(cost + dp[qty - n] for n, cost in best.items() if n <= qty))
      for qty in (1, 2, 9, 24, 73, 174, 250):
        value, _, _, period = dual.partition(qty, width, ports, 1, 100, 1)
        assert value == dp[qty]
        collapsed += bool(period)
        examples += 1
  print("pod cases", examples, "periodic", collapsed)
  assert collapsed > 0


def test_no_indirect_or_oversized_inputs(tmp_path):
  p = tmp_path / "candidate"
  assert read(p, 10) is None
  p.write_bytes(b"{" * 12)
  assert len(read(p, 10)) == 11
  link = tmp_path / "alias"
  link.symlink_to(p)
  assert read(link, 10) is None
  os.link(p, tmp_path / "shared")
  assert read(p, 10) is None
  fifo = tmp_path / "pipe"
  os.mkfifo(fifo)
  assert read(fifo, 10) is None
