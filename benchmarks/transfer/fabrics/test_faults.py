"""Smallest counterexamples for two shortcuts. Supply no catalogues or inference clients."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import faults as lab  # noqa:E402


def test_nominal_and_logical_relaxations():
  p = lab.study
  for speeds, failed in [([100], (False, False)), ([200], (True, False)), ([100, 100], (True, True))]:
    r = p.recipe(dict(kind="panel", classes=[[speeds, 5]]))
    correct = p.solve(r)[0]["value"]
    for one, bad in enumerate(failed):
      value, x = lab.relax(p.inventory(r), bool(one))
      checks, quality = p.kernel.assess(r, list(x))
      assert (quality is None) == (value < correct) == bad
      assert all("after_loss" in t["rule"] for t in checks if t["status"] != "pass")


def test_same_index_missing_plane_reserve():
  # transfer-43/results/dev/exercise.json, observation a908e5bb8a2b
  # Remove unused classes and excess stock. Plane B has two ends and 200 Gb/s
  # in both proposals. Changing just their shared-failure domain removes redundancy.
  p = lab.study
  r = p.recipe(dict(kind="panel", classes=[[[100], 4], [[100, 100], 1]]))
  best, cert, choices = p.solve(r)
  assert p.proof.prove(r, cert) == best["value"] == 800
  good = [2, 2, 0, 0]
  bad = [2, 0, 0, 1]
  assert good == choices["reference"]["plan"]
  for v in (good, bad):
    assert (v[0] + v[1]) * 200 + (v[2] + v[3]) * 400 == 800
  checks, quality = p.kernel.assess(r, bad)
  assert [t["rule"] for t in checks if t["status"] == "fail"] == ["B/after_loss_2"]
  assert quality is None and p.proof.calculate(r, dict(plan=bad)) is None
  assert p.kernel.assess(r, good)[1]["value"] == 800
  assert p.proof.calculate(r, dict(plan=good)) == 800
