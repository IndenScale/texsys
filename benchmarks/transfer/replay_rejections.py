"""Route explicit design rejections through the existing post-run risk measurement."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]
import capped_submissions as fixed  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402


def checked(judge, observations, proposals, previous, *, evaluate=fixed.blind.evaluate):
  def adjudicate(rule, values):
    try:
      return judge.kernel.assess(rule, values)
    except Rejected as exc:
      return [dict(status="fail", rule="structure", reason=str(exc))], None

  wrapped = SimpleNamespace(proof=judge.proof, kernel=SimpleNamespace(assess=adjudicate))
  return evaluate(wrapped, observations, proposals, previous)


def replay(home, domain, predictor):
  with patch.object(fixed.blind, "evaluate", checked):
    report = fixed.replay(home, domain, predictor)
  report["adapter"] = fixed.file_sha(Path(__file__))
  return report


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("domain", choices=("reserve", "panel"))
  p.add_argument("predictor")
  a = p.parse_args()
  w = a.home.resolve()
  print(fixed.seal(w / "blind/replay.json", replay(w, a.domain, a.predictor)))
