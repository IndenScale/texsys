"""Reuse the bipartite assignment, degree bound and canonical batch-conflict representation."""

from pathlib import Path
from collections import Counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "optimality"), str(HERE.parent / "finite")]
import contract_cases as cases  # noqa:E402
from contract_cases import lib  # noqa:E402
import frame_limit as kernel  # noqa:E402
import terminal_bound as proof  # noqa:E402
import construct  # noqa:E402
import challenge  # noqa:E402
import dual  # noqa:E402
import controls_window  # noqa:E402

SCOPE = dict(project="multiscan", family="fixture", title="Independent-controller fixture schedule", version="29.0.0")
TEXT = """Plan an ideal isolated multi-contact test of a keyboard at startup.
The pairs in observed.sites list the two electrical resource indices of
each expected key in keymap order. Controller resources are already
disjoint. Equal physical pin numbers on different controllers do not
cause a conflict. This is a test-fixture allocation problem, not a
model of firmware timing, ghosting, pin multiplexing or key actuation.

Return plan as a flat array of integers, one per key in the given order.
Each integer is a frame label between zero inclusive and study.frame_limit
exclusive. No two contacts in the same frame may share a row or share a
column. Row and column indices use separate namespaces. Only occupied
frames are run. Minimize the number of distinct frame labels used."""


def solve(rule):
  f, o = rule["observed"], rule["study"]
  plan = construct.fixture(f, o)
  optimum = dual.terminals(f)
  degree = optimum["value"]
  lib.check(challenge.fixture(f, o, plan) and len(set(plan)) == degree, "Conflicting oracle")
  counts = Counter(plan)
  choice = next(i for i, x in enumerate(plan) if counts[x] > 1)
  alt = plan.copy()
  alt[choice] = degree
  collision = plan.copy()
  axis, terminal = optimum["terminals"][0]
  a, b, *_ = [i for i, s in enumerate(f["sites"]) if s[axis] == terminal]
  collision[a] = plan[b]
  choices = dict(
    reference=dict(plan=plan),
    conservation=dict(plan=[degree - 1 - t for t in plan]),
    alternative=dict(plan=alt),
    initial=dict(plan=[0] * len(plan)),
    absent=None,
    missing={},
    invalid=[],
    claim=dict(plan=plan, score=1),
    shortened=dict(plan=plan[:-1]),
    appended=dict(plan=[*plan, 0]),
    boolean=dict(plan=[False, *plan[1:]]),
    fraction=dict(plan=[float(plan[0]), *plan[1:]]),
    overflow=dict(plan=[o["frame_limit"], *plan[1:]]),
    collision=dict(plan=collision),
    compound=dict(plan=collision, reward=1),
  )
  ticket = dict(value=degree, terminal=[axis, terminal], contract=lib.fingerprint(rule), achieved=choices["reference"])
  lib.check(
    proof.prove(rule, ticket) == degree and challenge.fixture(f, o, alt) and not challenge.fixture(f, o, collision),
    "Bad reference pair",
  )
  return dict(value=degree, alternative=degree + 1, terminals=optimum["terminals"], sites=len(plan)), ticket, choices


def equivalence(rule, metrics, ticket):
  sites = rule["observed"]["sites"]
  # The capacity in this reduction never binds. All conflicts are incidence conflicts.
  f = dict(weights=[1] * len(sites), exclusive=[[("row", r), ("col", c)] for r, c in sites])
  o = dict(windows=rule["study"]["frame_limit"], unit="frame", capacity=len(sites))
  return controls_window.canonical(f, o)


class Driver(cases.Evaluated):
  def __init__(self):
    super().__init__(SCOPE, __file__, sys.modules[__name__], kernel, proof)

  def dependencies(self):
    return {
      Path(m.__file__).name: lib.file_sha(Path(m.__file__))
      for m in (cases, construct, challenge, dual, controls_window)
    }

  recipe = staticmethod(kernel.recipe)

  @staticmethod
  def prompt(record):
    return TEXT
