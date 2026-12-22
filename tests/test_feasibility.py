"""The domain must justify every feasibility decision, including reduced constraint sets."""
import json

import pytest

from texsys.feasibility import Decision, diagnose
from texsys.solver import Assertion, Solution, Stimulus, TestCase as Case, run_test


def capacity_problem(limit, uncertain=()):
  loads = {"rack_a": 3, "rack_b": 3, "aux": 1}

  def decide(keys):
    if keys in uncertain:
      return Decision("indeterminate", {"reason": "budget"})
    demand = sum(loads[k] for k in keys)
    if demand > limit:
      return Decision("infeasible", {"deficit_mw": demand-limit})
    return Decision("feasible", {"spare_mw": limit-demand})

  def verify(keys, decision):
    return decision == decide(keys)

  return decide, verify


def test_irreducibility_needs_each_deletion_witness():
  result = diagnose(("rack_a", "aux", "rack_b"), *capacity_problem(5))
  doc = result.as_dict()
  assert doc["decision"]["evidence"] == {"deficit_mw": 2}
  core = doc["conflict"]
  assert core["constraints"] == ["rack_a", "rack_b"]
  assert core["decision"]["evidence"] == {"deficit_mw": 1}
  assert core["irreducible"] is True
  assert set(core["without"]) == {"rack_a", "rack_b"}
  assert all(r["evidence"] == {"spare_mw": 2} for r in core["without"].values())
  assert json.loads(json.dumps(doc)) == doc


def test_indeterminate_recheck_keeps_failure_without_minimality_claim():
  result = diagnose(("rack_a", "rack_b"), *capacity_problem(5, [("rack_b",)]))
  core = result.as_dict()["conflict"]
  assert result.status == "fail" and core["irreducible"] is False
  assert core["without"]["rack_a"]["verdict"] == "indeterminate"


def test_full_budget_exhaustion_is_not_infeasibility():
  result = diagnose(("rack_a", "rack_b"), *capacity_problem(5, [("rack_a","rack_b")]))
  assert result.status == "indeterminate" and result.as_dict()["conflict"] is None


def test_feasible_problem_keeps_witness_and_no_conflict():
  result = diagnose(("rack_a", "rack_b"), *capacity_problem(6))
  assert result.status == "pass" and result.as_dict()["conflict"] is None
  assert result.decision.evidence["spare_mw"] == 0


@pytest.mark.parametrize("names", [("x", "x"), ("",), (None,), (" ",)])
def test_ids_are_unambiguous(names):
  with pytest.raises(ValueError):
    diagnose(names, *capacity_problem(5))


@pytest.mark.parametrize("bad", [("illegal", {"ok": True}), ("feasible", {}), ("infeasible", {"bad": float("inf")})])
def test_decision_needs_serializable_evidence(bad):
  with pytest.raises(ValueError):
    Decision(*bad)


@pytest.mark.parametrize("reject", [("rack_a", "rack_b"), ("rack_b",)])
def test_reject_bad_proof_and_bad_reduced_witness(reject):
  decide, verify = capacity_problem(5)
  with pytest.raises(ValueError, match="verification"):
    diagnose(("rack_a", "rack_b"), decide, lambda keys, d: keys != reject and verify(keys, d))


def test_empty_conflict_is_not_a_design_diagnosis():
  with pytest.raises(ValueError, match="background"):
    diagnose(("a",), lambda _: Decision("infeasible", {"cause":"background"}), lambda *_: True)


@pytest.mark.parametrize("cap, expected", [(5,"fail"), (6,"pass")])
def test_solution_round_trip_and_status_precedence(cap, expected):
  class Model:
    def solve(self, stimulus):
      diagnosis = diagnose(("rack_a", "rack_b"), *capacity_problem(cap))
      return Solution("solved", {"other": 1}, "fixture", "version", feasibility=diagnosis)

  independent = Assertion("other", ">=", 0, "separate gate")
  result = run_test(Case("trial", Stimulus(None), Model(), (independent,)))
  assert result.status == expected
  assert result.as_dict()["solution"]["feasibility"]["constraints"] == ["rack_a", "rack_b"]


def test_legacy_results_keep_original_shape():
  class Model:
    def solve(self, stimulus):
      return Solution("solved", {}, "fixture", "version")

  assert "feasibility" not in run_test(Case("trial", Stimulus(None), Model(), ())).as_dict()["solution"]


def test_replay_uses_no_search_and_visits_all_certificates():
  from texsys.feasibility import replay

  keys = ("rack_a", "rack_b", "aux")
  decide, verify = capacity_problem(5)
  document = diagnose(keys, decide, verify).as_dict()
  seen = []

  def audit(active, decision):
    seen.append(active)
    return verify(active, decision)

  checked = replay(keys, document, audit)
  assert checked.as_dict() == document
  assert seen == [keys, ("rack_a", "rack_b"), ("rack_b",), ("rack_a",)]


@pytest.mark.parametrize("tamper", ["full", "proof", "missing", "drop", "irreducible", "scope", "extra"])
def test_replay_fails_closed_on_substituted_evidence(tamper):
  from texsys.feasibility import replay

  keys = ("rack_a", "rack_b", "aux")
  decide, verify = capacity_problem(5)
  doc = diagnose(keys, decide, verify).as_dict()
  core = doc["conflict"]
  if tamper == "full":
    doc["decision"]["evidence"]["deficit_mw"] = 9
  elif tamper == "proof":
    core["decision"] = doc["decision"]
  elif tamper == "missing":
    del core["without"]["rack_a"]
  elif tamper == "drop":
    core["without"]["rack_a"]["evidence"]["spare_mw"] = 8
  elif tamper == "irreducible":
    core["irreducible"] = False
  elif tamper == "scope":
    doc["constraints"].remove("aux")
  else:
    core["without"]["extra"] = doc["decision"]
  with pytest.raises(ValueError):
    replay(keys, doc, verify)


def test_indeterminate_diagnosis_propagates_even_when_other_assertions_pass():
  class Uncertain:
    def solve(self, stimulus):
      keys = ("rack_a", "rack_b")
      partial = diagnose(keys, *capacity_problem(5, [keys]))
      return Solution("solved", {"x":1}, "fixture", "v1", feasibility=partial)

  for threshold, status in [(1, "indeterminate"), (2, "fail")]:
    case = Case("cutoff", Stimulus(None), Uncertain(), (Assertion("x", ">=", threshold, "independent"),))
    assert run_test(case).status == status


def test_finite_choices_explains_joint_exclusion_and_audits_each_removal():
  from texsys.feasibility import finite_choices

  routes = ("northern", "southern", "western")
  blockers = {"distance": ["western"], "capacity": ["northern", "western"], "fire": ["southern"]}
  proof = finite_choices(routes, blockers)
  assert proof.core == ("capacity", "fire")
  data = proof.as_dict()
  assert set(data["conflict"]["decision"]["evidence"]["excluded_by"]) == set(routes)
  assert [r.evidence["choice"] for r in proof.without] == ["northern", "southern"]
  assert finite_choices(routes, blockers, receipt=data).as_dict() == data
  data["conflict"]["decision"]["evidence"]["excluded_by"]["northern"] = "fire"
  with pytest.raises(ValueError, match="verification"):
    finite_choices(routes, blockers, receipt=data)


def test_finite_choices_feasible_and_stale_proof():
  from texsys.feasibility import finite_choices

  routes = ("north", "south")
  result = finite_choices(routes, {"access": ["north"]})
  assert result.decision.evidence == {"choice": "south"}
  with pytest.raises(ValueError, match="verification"):
    finite_choices(routes, {"access": ["north", "south"]}, receipt=result.as_dict())
  assert finite_choices(routes, {}).decision.evidence == {"choice": "north"}


@pytest.mark.parametrize("choices", [(), ("",), ("same", "same"), ("abc", None)])
def test_finite_choices_requires_an_explicit_domain(choices):
  from texsys.feasibility import finite_choices

  with pytest.raises(ValueError):
    finite_choices(choices, {})


def test_finite_choices_rejects_stale_ids_or_partial_coverage():
  from texsys.feasibility import finite_choices

  with pytest.raises(ValueError, match="outside"):
    finite_choices(["a"], {"rule": ["x"]})
  data = finite_choices(["a"], {"rule": ["a"]}).as_dict()
  with pytest.raises(ValueError, match="verification"):
    finite_choices(["a", "b"], {"rule": ["a"]}, receipt=data)
