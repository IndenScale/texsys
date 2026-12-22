"""Transfer contracts: enforce physical units, inventory, independently observed resources and current evidence."""

import copy
import itertools
import json

import pytest

from texsys.environments.contracts import Outside, compile_contract
from texsys.environments.verify import evaluate, from_file
from texsys.evidence import canonical_json_digest


def task(kind, **facts):
  ref = canonical_json_digest(facts)
  return compile_contract(
    kind, facts, dict(facts=ref, origin="urn:fixture:input", seal=ref, evidence=ref, extractor=ref)
  )


def matrix(rows=2, cols=3):
  return task(
    "fixture",
    matrix=dict(
      rows=rows,
      columns=cols,
      sites=[list(s) for s in itertools.product(range(rows), range(cols))],
      layout="grid",
      variant="explicit",
      scan="logical",
    ),
  )


def verify(profile, plan):
  return evaluate(profile, json.dumps(dict(plan=plan)).encode())


@pytest.mark.unit
@pytest.mark.parametrize(
  "raw,expected",
  [
    (b"", "indeterminate"),
    (None, "indeterminate"),
    (b"{}", "indeterminate"),
    (b'{"plan":null}', "indeterminate"),
    (b'{"plan":[]}', "fail"),
    (b'{"status":"pass"}', "fail"),
    (b'{"plan":[0,1,2,1,2,0],"cost":-1}', "fail"),
    (b'{"plan":[false,1,2,1,2,0]}', "fail"),
    (b'{"plan":[0.0,1,2,1,2,0]}', "fail"),
    (b'{"plan":[0,1,2,1,2,0],"plan":[]}', "error"),
    (b'{"plan":[1e3000]}', "error"),
    (b'{"plan":["\xff"]}', "error"),
    (b'{"plan":[NaN]}', "error"),
    (b"{" * 1100, "error"),
  ],
)
def test_rejection(raw, expected):
  result = evaluate(matrix(), raw)
  assert result["status"] == expected
  assert result["product_release"] is False
  assert not result["metrics"] and result["reward"] == 0


@pytest.mark.unit
def test_file_materialization_needs_regular_unlinked_file(tmp_path):
  plan = tmp_path / "input"
  linked = tmp_path / "ref"
  assert from_file(matrix(), plan)["status"] == "indeterminate"
  plan.write_text('{"plan":[0,1,2,1,2,0]}')
  assert from_file(matrix(), plan)["reward"] == 1
  linked.symlink_to(plan)
  assert from_file(matrix(), linked)["status"] == "indeterminate"
  linked.unlink()
  linked.hardlink_to(plan)
  assert from_file(matrix(), plan)["status"] == "indeterminate"


@pytest.mark.unit
def test_all_labelings_and_equivalence():
  profile = matrix(2, 2)
  result = {}
  for plan in itertools.product(range(3), repeat=4):
    allowed = plan[0] != plan[1] and plan[2] != plan[3] and plan[0] != plan[2] and plan[1] != plan[3]
    row = verify(profile, plan)
    assert row["reward"] == allowed
    if allowed:
      result[plan] = row["metrics"]["frames"]
  assert len(result) == 18
  assert set(result.values()) == {2, 3}


@pytest.mark.unit
def test_new_source_changes_obligations_and_invalidates_score():
  controls = [0, 1, 2, 1, 2, 0]
  old = matrix()
  new = matrix(3, 3)
  assert old["digest"] != new["digest"]
  assert verify(old, controls)["status"] == "pass" and verify(new, controls)["status"] == "fail"
  for key in ("recipe", "runtime", "source"):
    wrong = copy.deepcopy(old)
    wrong[key] = {}
    assert verify(wrong, controls)["status"] == "indeterminate"
  wrong = copy.deepcopy(old)
  wrong["recipe"]["study"]["frame_limit"] = 999
  wrong["digest"] = canonical_json_digest({k: v for k, v in wrong.items() if k != "digest"})
  assert verify(wrong, controls)["status"] == "indeterminate"


@pytest.mark.unit
def test_unresolved_source_prevents_compilation():
  with pytest.raises(Outside):
    task("fabric", compute_pool=dict(nodes=8, packages_per_node=2, aggregate_packages=32))
  with pytest.raises(Outside):
    task("thermal", heat_split=dict(it_kw=100, air_pct=48, liquid_pct=64))
  with pytest.raises(Outside):
    task("fixture", matrix=dict(rows=1, columns=4, sites=[[0, 1], [0, 2], [0, 1]]))
  with pytest.raises(Outside):
    task(
      "transfer",
      plant=dict(active=2, reserve=1, it_kw=150, ups_kw=100, distribution=[dict(kw=100, count=2, type="rack")]),
    )


@pytest.mark.unit
def test_links_survive_spine_outage_and_integer_boundaries():
  def fabric(nodes):
    return task("fabric", compute_pool=dict(nodes=nodes, packages_per_node=4, aggregate_packages=4 * nodes))

  plan = [[1, 31, 4, 32]]
  assert verify(fabric(31), plan)["reward"] == 1
  assert verify(fabric(32), plan)["reward"] == 0
  overload = verify(fabric(32), [[1, 32, 4, 32]])
  assert {r["rule"] for r in overload["checks"] if r["status"] == "fail"} == {"surviving_cut"}
  assert verify(fabric(32), [[1, 32, 4, 33]])["reward"] == 0
  assert verify(fabric(32), [[2, 16, 4, 17]])["reward"] == 1
  assert verify(fabric(32), [[1, 32, 3, 32]])["reward"] == 0


@pytest.mark.unit
def test_every_outage_and_cumulative_rack_load():
  profile = task(
    "transfer", plant=dict(active=2, reserve=1, ups_kw=100, it_kw=180, distribution=[dict(count=6, kw=30, type="rack")])
  )
  split = [[i, j] for i, j in itertools.permutations(range(3), 2)]
  good = verify(profile, split)
  assert good["metrics"] == {"peak_kw": 90, "headroom_kw": 10, "states": 4}
  split[1][1] = 1
  bad = verify(profile, split)
  assert {r["case"] for r in bad["checks"] if r["status"] == "fail"} == {"loss 0"}
  assert not bad["metrics"] and bad["reward"] == 0


@pytest.mark.unit
def test_heat_demand_uses_watts_not_floor_kw():
  def bank(it):
    return task("thermal", heat_split=dict(it_kw=it, air_pct=50, liquid_pct=50))

  plan = [[2, 0, 0], [0, 0, 2]]
  result = verify(bank(100), plan)
  assert result["metrics"]["water_flow_kg_s"] == 50000 / (4180 * 5)
  failed = verify(bank(101), plan)
  assert [c["margin"] for c in failed["checks"] if c["status"] == "fail"] == [-500]


def diagnostic_fixture():
  from texsys.environments.diagnostics import compose

  facts = dict(
    matrix=dict(
      rows=2,
      columns=2,
      sites=[[0, 0], [0, 1], [1, 0], [1, 1]],
      layout="reference",
      variant="explicit",
      scan="grid",
      split=False,
      direction="ROW2COL",
      pins=dict(rows=["R0", "R1"], cols=["C0", "C1"]),
    )
  )
  base = task("fixture", **facts)
  return compose("fixture", facts, base["source"], dict(plan=[0, 1, 1, 0]))


@pytest.mark.unit
def test_every_probe_subset_against_pairwise_fault_experiment():
  profile = diagnostic_fixture()
  pairs = profile["recipe"]["study"]["probes"]
  count = 0
  for bits in itertools.product(range(2), repeat=4):
    plan = [i for i, enabled in enumerate(bits) if enabled]
    valid = all(
      any((i in pairs[e]) != (j in pairs[e]) for e in plan) for i, j in itertools.combinations([-1, 0, 1, 2, 3], 2)
    )
    result = verify(profile, plan)
    assert result["reward"] == valid
    if valid:
      assert result["quality"]["lower_bound"] == 3
      assert result["metrics"]["states"] == 5
      count += 1
  assert count == 5
  covered = verify(profile, [0, 3])
  assert {v["rule"] for v in covered["checks"] if v["status"] == "fail"} == {"isolate_loss"}
  assert verify(profile, [1, 1, 2, 3])["status"] == "fail"
  assert verify(profile, [True, 2, 3])["status"] == "fail"
  assert evaluate(profile, b"")["status"] == "indeterminate"


@pytest.mark.unit
def test_parent_seal_and_diagnostic_projection_exact():
  from texsys.environments.diagnostics import compose

  profile = diagnostic_fixture()
  facts = copy.deepcopy(profile["basis"]["facts"])
  with pytest.raises(Outside, match="unqualified_parent"):
    compose("fixture", facts, profile["source"], dict(plan=[0, 0, 0, 0]))
  facts["matrix"]["pins"]["rows"][0] = "C1"
  with pytest.raises(Outside, match="changed facts"):
    compose("fixture", facts, profile["source"], dict(plan=[0, 1, 1, 0]))
  with pytest.raises(Outside, match="gpio_alias"):
    compose("fixture", facts, task("fixture", **facts)["source"], dict(plan=[0, 1, 1, 0]))
  for key in ("policy", "design", "receipt"):
    altered = copy.deepcopy(profile)
    if key == "policy":
      altered["recipe"]["study"]["probes"][0] = [0, 3]
    elif key == "design":
      altered["basis"]["design"]["plan"][0] = 1
    else:
      altered["basis"]["score"] = "not verified"
    altered.pop("digest")
    altered["digest"] = canonical_json_digest(altered)
    assert verify(altered, [0, 1, 2])["status"] == "indeterminate"


@pytest.mark.unit
def test_same_program_projects_switches_and_train_presence():
  from texsys.environments.diagnostics import compose

  plant = dict(plant=dict(active=2, reserve=1, ups_kw=100, it_kw=180, distribution=[dict(count=6, kw=30, type="rack")]))
  pool = dict(compute_pool=dict(nodes=8, packages_per_node=4, aggregate_packages=32))
  a = compose(
    "transfer",
    plant,
    task("transfer", **plant)["source"],
    dict(plan=[[i, j] for i, j in itertools.permutations(range(3), 2)]),
  )
  b = compose("fabric", pool, task("fabric", **pool)["source"], dict(plan=[[1, 8, 4, 9]]))
  assert a["recipe"]["family"] == b["recipe"]["family"] == "diagnose"
  assert verify(a, [0, 1])["reward"] == 1
  assert verify(a, [0, 2])["reward"] == 0
  assert verify(b, list(range(36)))["reward"] == 1
  assert verify(b, [0, 1])["reward"] == 0
  assert verify(b, [36])["reward"] == 0
