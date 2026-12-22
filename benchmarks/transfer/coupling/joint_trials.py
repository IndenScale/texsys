"""Apply the established paired model protocol to every distinct joint demand."""

from fractions import Fraction as F
from math import ceil
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import joined_issue as issue  # noqa:E402
import issued_trials  # noqa:E402

DEV = "sha256:a5afc7f995b380d8b103ee8b09f4312ce3855c23776f97c2d0a9783d623bea72"
ISSUER = "sha256:bfc34730764117e7afd1fae4998fb58ef6316e765cd11f86b2e7b0cf43a66963"
PHASES = ("dev",)
VERSION = "39-auxiliary"
SAMPLE = None


def directory(home):
  return home / "release"


def sources():
  return [Path(issue.__file__), HERE / "trials.md"]


def reopen(home, phase, token):
  issue.check(phase == "dev", "Wrong phase")
  group, record, _ = issue.reopen(home, ISSUER, token)
  return group, record["group"]


def fixed(rule, design):
  f = rule["observed"]
  t = rule["study"]
  load = f["stress_w"]
  rows = f["coolers"]
  mass0, cold0 = f["reference"]
  cold = min(range(1, len(rows) + 1), key=lambda j: rows[j - 1][-1])

  def equal(indices, protect):
    choices = []
    for j in indices:
      p, c = rows[j - 1][-2:]
      if not protect:
        p = 0
      target = max(F(load + p, 2), F(2 * load, 5) + p)
      for i, (va, w, g) in enumerate(t["options"], 1):
        useful = min(F(19 * va, 20), w)
        if useful < p:
          continue
        n = ceil(target / useful)
        if n <= 48:
          choices.append((3 * n * (g // 1000) * cold0 + c * mass0, j, i, n))
    _, row, m, cnt = min(choices, default=(0, 1, 4, 48))
    return dict(plan=[row, 1, *([m, cnt] * 3)])

  return dict(
    constant=design,
    maximum=dict(plan=[1, 1, *([4, 48] * 3)]),
    ignore=equal([cold], False),
    cool_first=equal([cold], True),
    balanced=equal(range(1, len(rows) + 1), True),
  )


if __name__ == "__main__":
  issued_trials.run(sys.modules[__name__])
