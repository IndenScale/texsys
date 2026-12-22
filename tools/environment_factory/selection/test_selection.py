"""No sampling decision depends on a task id, answer, imported runtime or model score."""

from dataclasses import replace
from itertools import permutations, product
from pathlib import Path
import random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from membership import Population, Question, fingerprint as h, match  # noqa:E402
from transport import Schedule, Alignment, certify, identify  # noqa:E402

POLICY = h("protocol")
A = Question("a", h("one"), h("view"), h("facts"), h("solver"), h("shape"))
B = replace(A, key="b", contract=h("two"))
C = replace(A, key="c", contract=h("three"), rule=h("exchange"), visible=h("edited"))
D = replace(C, key="d", contract=h("four"), visible=h("changed"), form=h("else"))
FAMILY = Population([A, B, C, D])


def test_three_axes():
  assert FAMILY.describe() == dict(members=4, contracts=4, forms=2, observations=3)
  assert len(FAMILY.assignments("form")) == 4
  assert set(FAMILY.assignments("visible").values()) == {min((A, B), key=Question.order).key, "c", "d"}
  assert len(Population([]).choose()) == 0


def test_disjoint_new():
  previous = Population([B])
  added = Population([A, C, D])
  assert added.classify(previous) == dict(a="identical", c="known_form", d="new_form")
  assert added.unseen(previous, "form").rows == {"d": D}
  assert added.unseen(previous, "visible").rows == {"c": C, "d": D}


def test_signature_order_and_ids():
  expected = FAMILY.visible_set()
  for trial in permutations((A, B, C, D)):
    assert Population(trial).visible_set() == expected
    edits = [replace(q, contract=h(i), key="job-" + str(i)) for i, q in enumerate(trial)]
    assert Population(edits).visible_set() == expected
    first, second = (Population(q).choose() for q in (trial[:2], trial[2:]))
    assert Population([*first.values(), *second.values()]).choose() == FAMILY.choose()


def test_selection_identity():
  active = FAMILY.allocate("form", POLICY)
  assert FAMILY.verify(active, "form", POLICY) == FAMILY.choose()
  for newer in [Population([A, C, D]), Population([A, B, C, replace(D, contract=h(19))])]:
    with pytest.raises(ValueError):
      newer.verify(active, "form", POLICY)
  with pytest.raises(ValueError):
    FAMILY.verify(active, "visible", POLICY)
  with pytest.raises(ValueError):
    FAMILY.verify(active, "form", h("new"))
  active["chosen"]["b"] = "d"
  with pytest.raises(ValueError):
    FAMILY.verify(active, "form", POLICY)


@pytest.mark.parametrize("field", ["rule", "scope", "form"])
def test_hidden_obligation(field):
  altered = replace(B, **{field: h("other")})
  with pytest.raises(ValueError):
    Population([A, altered])
  with pytest.raises(ValueError):
    match(Population([A]), Population([altered]), original=POLICY, current=POLICY)


def test_ambiguous():
  with pytest.raises(ValueError):
    Population([A, A])
  with pytest.raises(ValueError):
    Population([A, replace(C, contract=A.contract)])
  with pytest.raises(ValueError):
    replace(A, rule="")
  with pytest.raises(ValueError):
    replace(A, key="a\nb")
  with pytest.raises(ValueError):
    FAMILY.allocate("pass", POLICY)


def test_pairing_by_visible():
  before, after = Population([A, D]), Population([B, C])
  paired = match(before, after, original=POLICY, current=POLICY)
  assert paired == dict(links={"a": "b"}, withdrawn=["d"], added=["c"])
  with pytest.raises(ValueError):
    match(before, after, original=POLICY, current=h("new"))


def test_packet():
  recipe = dict(study={"unit": "task"}, observed=[1, 2])
  profile = dict(runtime=h("run"), recipe=recipe)
  token = h(profile)
  packet = dict(
    record=dict(**recipe, contract=token),
    certificate=dict(contract=token),
    profile=dict(profile, digest=token),
    choices={"reference": {}},
  )

  def make():
    return Question.from_packet("active", dict(scope={}, proof=h("evidence")), packet, h("shape"), h("text"))

  first = make()
  packet["choices"]["reference"] = {"plan": ["unused"]}
  assert first == make()
  packet["record"]["study"] = {}
  with pytest.raises(ValueError):
    make()


def feasible(item, plan):
  for window in set(plan):
    loads = 0
    used = []
    for i, k in enumerate(plan):
      if k == window:
        loads += item.loads[i]
        used.extend(item.occupied[i])
    if len(set(used)) != len(used) or loads > item.capacity:
      return False
  return True


def test_enumerate():
  rng = random.Random(5463)
  for size in range(2, 7):
    for _ in range(3):
      before = Schedule(
        "mW",
        3,
        10,
        tuple(rng.randrange(1, 12) for _ in range(size)),
        tuple((i + 20, rng.randrange(5)) for i in range(size)),
      )
      order = rng.sample(range(size), size)
      after = Schedule(
        "mW",
        3,
        70,
        tuple(before.loads[i] * 7 for i in order),
        tuple(tuple(50 - j for j in before.occupied[i]) for i in order),
      )
      pairing = Alignment.between(before, after)
      inverse = pairing.reverse(before, after)
      assert identify(before).problem == identify(after).problem
      for plan in product(range(3), repeat=size):
        sample = {"plan": list(plan)}
        target = pairing.apply(before, after, sample)
        assert feasible(before, plan) == feasible(after, target["plan"])
        assert len(set(plan)) == len(set(target["plan"]))
        assert inverse.apply(after, before, target) == sample


FIXED = Schedule("mW", 3, 10, (4, 4, 4), ((0,), (1,), (2,)))


def test_pairwise_only_is_not_enough():
  assert not feasible(FIXED, [0, 0, 0])
  assert all(not FIXED.conflicts(i, j) for i, j in [(0, 1), (1, 2), (0, 2)])
  light = replace(FIXED, loads=(3, 3, 3))
  assert feasible(light, [0, 0, 0])
  with pytest.raises(ValueError):
    certify(FIXED, light, (0, 1, 2))


@pytest.mark.parametrize(
  "delta",
  [{"horizon": 0}, {"capacity": True}, {"unit": "kWh"}, {"loads": (3, -1, 0)}, {"occupied": ((1,), (1,), (0, 0))}],
)
def test_schedule_rejects(delta):
  with pytest.raises(ValueError):
    replace(FIXED, **delta)


def test_obsolete_alignment():
  linked = Alignment.between(FIXED, FIXED)
  with pytest.raises(ValueError):
    linked.apply(FIXED, replace(FIXED, occupied=((4,), (5,), (6,))), dict(plan=[0, 0, 1]))
  with pytest.raises(ValueError):
    replace(linked, indexes=(0, 2, 1)).apply(FIXED, FIXED, dict(plan=[0, 0, 1]))
  with pytest.raises(ValueError):
    certify(FIXED, FIXED, (0, True, 2))
  with pytest.raises(ValueError):
    certify(FIXED, replace(FIXED, occupied=((0,), (1,), (0,))), (0, 1, 2))
  with pytest.raises(ValueError):
    certify(FIXED, replace(FIXED, unit="frame"), (0, 1, 2))


@pytest.mark.parametrize(
  "candidate", [None, {}, {"plan": [0]}, {"plan": [0, 0, 4]}, {"plan": [1, True, 0]}, {"plan": [1, 0, 0], "reward": 1}]
)
def test_bad_input_is_not_repaired(candidate):
  with pytest.raises(ValueError):
    Alignment.between(FIXED, FIXED).apply(FIXED, FIXED, candidate)
