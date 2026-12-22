"""Adversarial metering, lossless schedule reduction and real source-to-delivery replay."""

from __future__ import annotations
from datetime import datetime, timedelta
import json
from itertools import product
from pathlib import Path
import random
import sys

import pytest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import electric as drv  # noqa:E402
from electric import kernel, proof, project, meters, grouped, Outside  # noqa:E402


def samples(size=75, channels=False, extra=0):
  t = datetime(2024, 2, 29, 23, 59, 43)
  rows = []
  for i in range(size):
    val = (i % 5) + 5 + extra
    p = 20 * val
    at = (t + timedelta(milliseconds=1000 * i + i % 3)).strftime("%m-%d-%Y %H:%M:%S.%f")[:-3]
    base = f"Time,{at},Watts,{p}.000000,Volts,20,Amps,{val},PF,1,Mark,ok"
    if channels:
      cell = f",Watts,{p}.000000,Volts,20,Amps,{val},PF,1"
      base = f"Time,{at},Watts,{p * 2}.000000,Volts,20,Amps,{val},PF,1,Mark,ok,Ch1" + cell + ",Ch2" + cell
    rows.append(base)
  return ("\r\n".join(rows) + "\r\n").encode()


def event_list(n=80):
  start = 1700000000000

  def event(t, key, val, kind="POINT_IN_TIME"):
    return ":::MLLOG " + json.dumps(dict(namespace="", key=key, time_ms=t, value=val, event_type=kind, metadata=""))

  lines = [event(start, "power_measurement_start", None, "INTERVAL_START"), event(start, "conversion_eff", 0.96)]
  lines.extend(event(start + 1000 * (k + 1), "power_reading", 100.123456 + k) for k in range(n))
  lines.append(event(start + 1000 * n, "power_measurement_stop", None, "INTERVAL_END"))
  return ("\n".join(lines) + "\n").encode()


def setup(root, main=None):
  group = root / "group"
  run = group / "run"
  run.mkdir(parents=True)
  (group / "system.json").write_text(json.dumps(dict(system_name="meter", number_of_nodes=1)))
  path = run / ("node_0.txt" if main else "spl.txt")
  path.write_bytes(main or samples())
  return path


def docs(root):
  _, groups = grouped.index(root)
  return [grouped.Document(k, v["seal"], v["bytes"], root / "group" / k) for k, v in groups["group"].items()]


def test_clock_integer():
  m = meters.spl(samples(channels=True))
  assert sum(m.ticks) == 74002 and m.features["upward_nj"] == 0 and m.features["channels"] == 2
  x = meters.mllog(event_list())
  assert x.features["energy_nj"] == sum((100123456 + i * 10**6) * 1000 for i in range(1, 80))
  assert x.features["upward_nj"] == 79 * 544000
  assert x.mw[0] == 100124
  assert meters.number("0.000001", "p") == 1
  assert meters.elapsed("01-01-2025 00:00:00.000") - meters.elapsed("12-31-2024 23:59:59.999") == 1


@pytest.mark.parametrize(
  "before,after",
  [
    (b"200.000000", b"199.9"),
    (b"02-29-2024", b"02-29-2023"),
    (b"23:59:44.001", b"23:59:43.000"),
    (b"23:59:44.001", b"23:59:48.000"),
    (b"Volts,20", b"Volts,21"),
    (b"Ch1", b"Ch2"),
    (b"PF,1", b"PF,0"),
    (b"Mark,ok", b"Mark,reset"),
    (b"100.000000", b"0.000000"),
    (b"100.000000", b"1e2"),
    (b"Watts,", b"watts,"),
    (b"100.000000", b"100.0000001"),
    (b"100.000000", b"-100.000000"),
    (b"200.000000", b"NaN"),
    (b"\r\n", b"\x00\r\n"),
  ],
)
def test_spl_faults(before, after):
  src = samples(channels=True)
  assert before in src
  with pytest.raises(Outside):
    meters.spl(src.replace(before, after, 1))


@pytest.mark.parametrize(
  "before,after",
  [
    (b'"value": null', b'"value": 0'),
    (b'"key":', b'"key": "power", "key":'),
    (b"1700000080000", b"1700000089000"),
    (b"100.123456", b"NaN"),
    (b"100.123456", b"0.0000001"),
    (b"100.123456", b"true"),
    (b"100.123456", b"999e999999"),
    (b"100.123456", b"-2"),
    (b"1700000002000", b"1700000001000"),
    (b"power_reading", b"interconnect_power_est"),
    (b"power_measurement_stop", b"power_measurement_start"),
    (b"INTERVAL_START", b"POINT_IN_TIME"),
    (b"0.96", b"1.2"),
    (b'"metadata": ""', b'"metadata": {"switch_id": "node"}'),
  ],
)
def test_event_faults(before, after):
  src = event_list()
  assert before in src
  with pytest.raises(Outside):
    meters.mllog(src.replace(before, after, 1))


def test_groups_closed(tmp_path):
  orig = setup(tmp_path, event_list())
  written = docs(tmp_path)
  assert len(drv.extract_set(written)[1]) == 1
  orig.write_bytes(orig.read_bytes()[:-1])
  with pytest.raises(ValueError, match="Member changed"):
    drv.extract_set(written)
  fn = orig.parent
  (fn / "sw_0.txt").write_bytes(event_list())
  assert "ambiguous_link" in drv.extract_set(docs(tmp_path))[0]["blockers"]
  (fn / "sw_0.txt").unlink()
  (fn / "node_1.txt").write_bytes(event_list(88))
  assert drv.extract_set(docs(tmp_path))[0]["blocker"] == "incomplete_node_population"
  (fn / "node_1.txt").unlink()
  (fn / "spl.txt").write_bytes(samples())
  assert drv.extract_set(docs(tmp_path))[0]["blocker"] == "mixed_meter_boundary"
  (fn / "spl.txt").unlink()
  (fn / "extra.json").write_text("{}")
  assert drv.extract_set(docs(tmp_path))[0]["blocker"] == "unknown_meter_role"
  (fn.parent / "system.json").unlink()
  with pytest.raises(Outside, match="missing_system"):
    drv.extract_set(docs(tmp_path))


def literal(dt, values, p, seconds, first=True):
  """Independent event sweep. Never uses the published phase transform or the separator."""
  n, b, *hours = np.asarray(list(product(range(3, 10), range(9), *([range(2)] * 6))), dtype=np.int64).T
  level = np.zeros(4032, dtype=np.int64)
  good = np.ones_like(level, dtype=bool)
  flow = p * b // 2
  if first:
    good &= values[0] <= (n - 2 + hours[0]) * p + flow
  edges = np.cumsum([0, *[int(x) * 6 for x in dt]])
  span = sum(dt)
  boundaries = sorted(set(map(int, edges)) | {h * span for h in range(7)})
  for _ in range(2):
    saved = level.copy()
    for left, right in zip(boundaries, boundaries[1:]):
      h = left // span
      load = values[int(np.searchsorted(edges, right))]
      gap = load - (n - 2 + hours[h]) * p
      good &= gap <= flow
      level += np.where(gap > 0, gap * 10, -9 * np.minimum(-gap, flow)) * (right - left)
      level = np.maximum(level, 0)
      good &= level <= b * 60000 * seconds * p
  return good & (saved == level)


def full(r, expected):
  k = 0
  best = 100000
  for plan in product(range(3, 10), range(9), *([range(2)] * 6)):
    _, cost = kernel.assess(r, list(plan))
    value = proof.calculate(r, dict(plan=list(plan)))
    assert (cost is not None) == bool(expected[k]) == (value is not None)
    if cost:
      assert cost["value"] == value
      best = min(best, value)
    k += 1
  summary, cert, _ = drv.solve(r)
  assert summary["value"] == best
  assert summary["feasible"] == int(sum(expected)) and cert["masks"] == project.mask(expected)


@pytest.mark.parametrize("seed", [5, 98, 136])
def test_meter_vs_uncompressed(seed):
  rng = random.Random(seed)
  waves = {}
  for n in (65, 91, 133, 317):
    times = [0]
    for _ in range(n):
      times.append(times[-1] + rng.randrange(840, 1220))
    power = [rng.randrange(50000, 261000) * 1000 + rng.randrange(10) for _ in times]
    x = meters.complete(times, power, "node", {})
    waves[x.shift] = x
  data, info = project.session(waves)
  r = drv.recipe(data)
  expected = np.logical_and.reduce([literal(x.ticks, x.mw, r["study"]["rating_mw"], 30) for x in waves.values()])
  assert info["masks"] == project.mask(expected)
  full(r, expected)
  assert project.session(dict(reversed(list(waves.items())))) == (data, info)


def test_six_hour_vs_uncompressed():
  x = np.asarray([111 + (j * j + 53 * j) % 96 for j in range(75)], dtype=np.int64)
  starts = [0, 6, 12, 18, 24]
  study = kernel.parameters(int(max(x[:60])) * 1000, "six_hours")
  arrays = project.grid(x, starts, 600, study)
  facts, info = project.reduce_set(*arrays, study, starts, [21600000] * len(starts), "six_hours", "incident_heat")
  r = drv.recipe(facts)
  expected = np.logical_and.reduce(
    [literal((600000,) * 36, [0, *map(int, x[j : j + 36] * 1000)], study["rating_mw"], 900, False) for j in starts]
  )
  assert info["masks"] == project.mask(expected)
  full(r, expected)


def test_constant_capacity_and_peak():
  # The first instantaneous reading contributes zero energy, yet must meet the power limit.
  base = meters.complete(range(0, 61000, 1000), [80000000] * 61, "sut", {})
  raised = meters.complete(range(0, 61000, 1000), [240000000] + [80000000] * 60, "sut", {})
  a = drv.recipe(project.session({"a": raised})[0])
  b = drv.recipe(project.session({"b": base})[0])
  assert a["study"]["rating_mw"] == 50000 and b["study"]["rating_mw"] == 10000
  checks, grade = kernel.assess(a, [4, 0] + [0] * 6)
  assert grade is None and [it["rule"] for it in checks if it["status"] == "fail"] == ["instantaneous"]
  assert proof.calculate(b, dict(plan=[9, 0] + [1] * 6)) == 1102
  assert proof.calculate(b, dict(plan=[9, 1] + [0] * 6)) is None
  assert proof.calculate(b, dict(plan=[9, True] + [1] * 6)) is None
  ticket, plan = proof.solve(a)
  ticket["feasible"] += 1
  with pytest.raises(ValueError):
    proof.prove(a, ticket)
  assert proof.calculate(a, dict(plan=plan["plan"], reward=1)) is None


def test_rebuild_and_score(tmp_path):
  root = tmp_path / "in"
  path = setup(root)
  out = tmp_path / "first"
  receipt = grouped.build(drv, root, out)
  assert receipt["classes"] == 1
  packet = json.loads(next((out / "batch/release/parts").glob("*/packet.json")).read_bytes())
  x = tmp_path / "proposal.json"

  def grade():
    return grouped.score(drv, root, out, receipt["content"], packet["name"], x)

  assert grade()["status"] == "indeterminate"
  x.write_text("[]")
  assert grade()["status"] == "error"
  x.write_text(json.dumps(packet["choices"]["initial"]))
  assert grade()["status"] == "fail"
  x.write_text(json.dumps(packet["choices"]["reference"]))
  assert grade()["efficiency"]["rewards"]["at_bound"] == 1
  x.write_text(json.dumps(dict(packet["choices"]["reference"], quality=True)))
  assert grade()["status"] == "fail"
  old = path.read_bytes()
  path.write_bytes(samples(extra=4))
  with pytest.raises(ValueError, match="collection changed"):
    grade()
  current = grouped.build(drv, root, tmp_path / "updated", reuse=(out, receipt["content"]))
  assert current["cached"] == 0 and current["content"] != receipt["content"]
  path.write_bytes(old)
  again = grouped.build(drv, root, tmp_path / "again", reuse=(out, receipt["content"]))
  assert again["cached"] == 1 and again["content"] == receipt["content"]
  (out / "projection/engine.json").write_text("{}")
  with pytest.raises(ValueError, match="drift"):
    grade()
