from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cut_trials as ct  # noqa:E402


def test_blind_exhaustion_against_closed_form_sheets():
  data = {}
  for size in (15, 16):
    f = dict(
      frame=[size, size],
      inset_um=[1100, 1100],
      forbidden=[[[1 - size, size - 1, 1 - size, size - 1]] for _ in range(4)],
    )
    value = ct.study.proof.solve(ct.study.recipe(f))[0]["value"]
    data[size] = (f, value)
  test = ct.blind(data)
  assert test["support"] == test["classes"] == 2
  assert test["optimal"] == 1 and test["choice"] == dict(plan=[0, -16, 0, 172, 92])
  rule = ct.study.recipe(data[16][0])
  baseline = ct.fixed(rule, None, test["choice"])
  assert ct.study.proof.calculate(rule, baseline["envelope"]) == 172 * 92
  assert ct.study.proof.calculate(rule, baseline["parallel"]) == 172 * 92
  assert ct.blind(dict(reversed(list(data.items())))) == test
