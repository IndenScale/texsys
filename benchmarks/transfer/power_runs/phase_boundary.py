"""Check entry inventories as well as sample endpoints. Preserve and quantify every old checker disagreement."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import separators as original  # noqa:E402
from separators import driver, check, seal, save, fingerprint, read, RATING  # noqa:E402

# The frozen insertion harness has no plug-in argument for its diagnostic.
# Only substitute the independent diagnostic during this single-threaded re-execution.
# Both product judges, the compiler, the old waveform scan and the archived outcomes remain unchanged.
legacy_scan = original.scan


def compute(t, w, rate, plan):
  n, b, *schedule = plan
  capacity = 60000 * 30 * rate * b
  delta = b * rate // 2
  power = w[0] <= (n - 2 + schedule[0]) * rate + delta
  span = t[-1]
  state = 0
  for _ in range(2):
    start = state
    rows = []
    right = 1
    old_peak = 0
    for phase, bit in enumerate(schedule):
      supply = (n - 2 + bit) * rate
      current = span * phase
      end = current + span
      begin = highest = state
      while current < end:
        limit = min(6 * t[right], end)
        amount = w[right] - supply
        if amount > delta:
          power = False
        increment = 10 * amount if amount > 0 else -9 * min(delta, -amount)
        state = max(0, state + increment * (limit - current))
        highest = max(highest, state)
        if phase == 0:
          old_peak = max(old_peak, state)
        if limit == t[right] * 6:
          right += 1
        current = limit
      rows.append((begin, state, highest))
    check(right == len(t), "Time accounting")
  good = power and state == start and all(r[2] <= capacity for r in rows)
  return good, rows, old_peak, capacity


def diagnose(t, w, rate, plan, prefix, changes, counts):
  decision, series, before, capacity = compute(t, w, rate, plan)
  check(legacy_scan(t, w, rate, plan, None) == decision, "Prior and revised raw verdicts differ")
  counts["verdict_checks"] += 1
  if prefix is None:
    return decision
  scale = prefix["scale"]
  expected = [(d["begin"] * scale, d["end"] * scale, d["high"] * scale) for d in prefix["path"]]
  check(series == expected and capacity == prefix["capacity"] * scale, "Sample-by-sample balance disagreement")
  counts["phase_checks"] += 6
  try:
    check(legacy_scan(t, w, rate, plan, prefix) == decision, "Changed diagnostic result")
  except ValueError as e:
    check(
      str(e) == "Instantaneous and contracted inventories disagree" and before < series[0][0] == series[0][2],
      "Unknown prior disagreement",
    )
    counts["prior_peak_disagreements"] += 1
    changes.append(
      dict(
        wave=fingerprint([[b - a for a, b in zip(t, t[1:])], w]),
        proposal=plan,
        rating_mw=rate,
        prior_endpoint_maximum=before,
        actual_peak=series[0][2],
        entry=series[0][0],
        exit_level=series[0][1],
        verdict=decision,
      )
    )
  else:
    check(before == series[0][2], "Undetected boundary disagreement")
  return decision


def test():
  # Last phase creates inventory. The first sample of the next cycle drains it immediately.
  times = list(range(0, 61000, 1000))
  mw = [30000] * 51 + [45000] * 10
  plan = [6, 1] + [0] * 6
  settings = dict(rating_mw=10000, capacity_s=30)
  wave = driver.meters.complete(times, [1000 * v for v in mw], "sut", {})
  tables, peaks, q = driver.project.blocks(wave, 10000, 18000000000)
  facts = dict(
    span_ms=60000, quantum=q, phases=[driver.project.pack(row, value) for row, value in zip(tables, peaks, strict=True)]
  )
  target = driver.kernel.profile(settings, plan, facts)
  changes = []
  check(diagnose(times, mw, 10000, plan, target, changes, Counter()), "Closed schedule rejected")
  check(
    len(changes) == 1 and changes[0]["entry"] == 3000000000 and changes[0]["prior_endpoint_maximum"] == 2730000000,
    "Boundary regression",
  )
  zero = driver.kernel.profile(settings, [6, 0] + [0] * 6, facts)
  check(not diagnose(times, mw, 10000, [6, 0] + [0] * 6, zero, [], Counter()), "Invalid buffer accepted")
  return changes[0]


def main(work, source, pin, out, engine=driver, version=RATING):
  baseline = test()
  counts = Counter()
  changes = []

  def check_inventory(t, w, rate, plan, prefix):
    return diagnose(t, w, rate, plan, prefix, changes, counts)

  with TemporaryDirectory(dir=work) as folder:
    path = Path(folder) / "append.json"
    with patch.object(original, "scan", check_inventory):
      original.main(work, source, pin, path, engine, version)
    result = read(path)
  check(legacy_scan is original.scan, "Prior replay changed")
  result.update(
    format="texsys.power.insertion/2",
    revision=seal(Path(__file__)),
    reproduced=baseline,
    comparisons=dict(counts),
    differences=changes,
    changed_verdicts=0,
  )
  print(save(out, result), dict(counts))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("folder")
  p.add_argument("pin")
  p.add_argument("outfile")
  a = p.parse_args()
  home = a.work.resolve()
  main(home, home / a.folder, a.pin, home / a.outfile)
