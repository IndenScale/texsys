"""Independent station envelopes, signed work and exhaustive decision checks on original raw samples."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/travel"))
import rig  # noqa: E402
from travel_paths import lib, check, source_batch  # noqa: E402

G = Q(980665, 100000000)
load = lib.load
seal = lib.file_sha


def branches(x, y):
  # Sorting paired values together lets the first and last occurrences independently
  # supply each extreme, including all coincident positions on a dwell.
  order = np.lexsort((y, x))
  s = x[order]
  f = y[order]
  first = np.r_[True, s[:-1] != s[1:]]
  last = np.r_[s[:-1] != s[1:], True]
  axis = s[first]
  owner = np.searchsorted(axis, axis - 25, side="right") - 1
  keep = owner >= 0
  return axis, f[first], f[last], owner[keep], keep


def envelope(raw):
  offset = raw.positions.min()
  x = np.r_[offset, raw.positions[0], raw.positions, raw.positions[-1], offset] - offset
  y = np.r_[0, 0, raw.forces.clip(min=0), 0, 0]
  # Integration by parts on the measured path, independent of the forward F dx accumulator.
  dual = np.diff(y) * (x[:-1] + x[1:])
  work = 2 * x * y - np.r_[0, np.cumsum(dual)]
  top = np.flatnonzero(x == x.max())
  a = int(top[0])
  b = int(top[-1])
  legs = [branches(x[: b + 1], y[: b + 1]), branches(x[a:], y[a:])]
  # An origin shift cannot change the energy integral. Use the original, signed coordinate grid.
  delta = np.diff(raw.positions)
  clean = raw.forces.clip(min=0)
  loss = int(sum((clean[:-1] + clean[1:]) * delta))
  previous = int(sum((raw.forces[:-1] + raw.forces[1:]) * delta))
  check(loss == work[-1], "Integration identity")
  return x, y, work, legs, a, loss - previous


def effects(x, y, w, legs, a, b, K):
  z = a * a * K
  probe_sq = b * b
  stroke = int((x * z + y * probe_sq).max())
  worst = int(np.max(np.abs(w))) * z + int(y.max()) ** 2 * probe_sq
  # Promote long, oscillating traces to arbitrary precision rather than permit overflow.
  local = w if worst < 2**63 else w.astype(object)
  peak = int((local * z + y * y * probe_sq).max())
  separation = []
  for axis, minimum, maximum, owner, keep in legs:
    prefix = np.maximum.accumulate(axis * z + maximum * probe_sq)
    gap = (axis[keep] * z + minimum[keep] * probe_sq) - prefix[owner]
    separation.append(Q(int(gap.min()), a * b * K))
  return Q(stroke, K * a * b), Q(peak, z) * G / 2000, separation


def compare(raw, bundle):
  x, y, w, legs, turn, noise = envelope(raw)
  r = bundle["profile"]["recipe"]
  study = r["study"]
  f = r["observed"]
  cert = bundle["certificate"]["proof"]
  masks = [int(s, 16) for s in cert["masks"]]
  zero = Q(0)
  peak = int(max(y))
  maximum = int(x.max())
  loss = int(w[-1])
  check((maximum, peak, loss, 25) == (f["travel_um"], f["peak_mgf"], f["loss_2"], f["gap_um"]), "Different extrema")
  dense = {}
  for a, b, i in product(study["arms_mm"], study["arms_mm"], range(len(study["heads"]))):
    K = study["heads"][i][1]
    dense[a, b, i] = effects(x, y, w, legs, a, b, K)
  risks = Counter()
  winners = {}
  true = []
  count = 0
  feasible = 0
  rules = rig.kernel.RULES
  for a, b, i, j, k in product(
    study["arms_mm"],
    study["arms_mm"],
    range(len(study["heads"])),
    range(len(study["stages"])),
    range(len(study["readout"])),
  ):
    plan = [a, b, i, j, k]
    v = Q(a, b)
    span, K, U, hcost = study["heads"][i]
    travel, thrust, capacity, heat, scost = study["stages"][j]
    pitch, ecost = study["readout"][k]
    charge = Q(11 * peak, 10) / v
    energy = int(w.max()) * G / 2000
    height, stock, gaps = dense[a, b, i]
    # Every released inequality is recomputed without the sparse supports.
    margins = (
      52 - a - b,
      b - Q(maximum, 250),
      span - charge,
      thrust - charge * G,
      1200 - U * v,
      5 - (Q(U, K) + Q(pitch, 2)) / v,
      travel - height,
      capacity - stock,
      heat - loss * G / 2000,
      min(gaps) - pitch - Q(2 * U, K),
    )
    measured, price = rig.kernel.measurements(f, study, plan)
    check(tuple(bound - demand for demand, bound, _ in measured) == margins, "Support changed exact margin")
    check(price == hcost + scost + ecost + 2 * (a + b), "Cost mismatch")
    ok = all(m >= zero for m in margins)
    bit = (masks[count // 64] >> (count % 64)) & 1
    check(bit == int(ok), "Independent mask differs")
    failed = [idx for idx, m in enumerate(margins) if m < zero]
    if not failed:
      feasible += 1
      true.append((price, plan))
    elif len(failed) == 1:
      risks["only_" + rules[failed[0]]] += 1
    # Each shortcut is scored as a separate comparator, never as the actual judge.
    ideal = (
      all(m >= zero for idx, m in enumerate(margins) if idx not in (5, 6, 7, 9))
      and Q(pitch, 2) <= 5 * v
      and maximum * v <= travel
      and energy <= capacity
      and 25 * v >= pitch
    )
    down = all(m >= zero for idx, m in enumerate(margins) if idx not in (8, 9)) and gaps[0] >= pitch + Q(2 * U, K)
    peak_only = not any(t < 6 for t in failed)
    for key, old in (("rigid", ideal), ("without_recovery", down), ("range_only", peak_only)):
      if old:
        risks[key + "_feasible"] += 1
        if not ok:
          risks[key + "_false_pass"] += 1
        if key not in winners or (price, plan) < winners[key][:2]:
          winners[key] = (price, plan, ok)
      elif ok:
        risks[key + "_false_fail"] += 1
    count += 1
  best = min(true)
  check(
    count == 3675
    and feasible == cert["feasible"]
    and best[0] == cert["value"]
    and best[1] == bundle["choices"]["reference"]["plan"],
    "Optimum differs",
  )
  check(sum(p == best[0] for p, _ in true) == cert["optimal"], "Optimum multiplicity")
  return dict(
    contract=bundle["profile"]["digest"],
    series=raw.trace["raw_pairs"],
    samples=len(raw.forces),
    points=count,
    feasible=feasible,
    best=best,
    price_ties=cert["optimal"],
    loss_2=loss,
    turn_2=int(w[turn]),
    clipped_change_2=noise,
    risks=dict(risks),
    counterfactual=winners,
  )


def main(src, dataset, pin, target):
  check(not target.exists(), "New target required")
  root = source_batch.trusted(rig, dataset, pin, src)
  report = load(root / "report.json")
  out = {}
  for name, row in sorted(report["sources"].items()):
    for obj in row["objects"]:
      if obj["admission"] != "pass":
        continue
      raw = rig.reader.read((src / name).read_bytes())
      packet = load(dataset / "batch/release/parts" / obj["subject"] / "packet.json")
      link = load(root / "data" / obj["file"])
      check(
        link["source"] == seal(src / name) == row["raw"]
        and link["body"]["series"] == raw.trace
        and packet["profile"]["source"]["seal"] == seal(root / "data" / obj["file"]),
        "Wrong measurement series",
      )
      check(name not in out, "Repeated cycle")
      out[name] = compare(raw, packet)
      if len(out) % 10 == 0:
        print(len(out), flush=True)
  check(len(out) == report["tasks"], "Incomplete verification")
  source_batch.trusted(rig, dataset, pin, src)
  counts = Counter()
  for val in out.values():
    counts.update(val["risks"])
    counts.update({k + "_invalid_winner": int(not v[2]) for k, v in val["counterfactual"].items()})
    counts.update({k: val[k] for k in ("points", "feasible", "samples")})
  program = seal(Path(__file__))
  doc = dict(format="texsys.force.verification/1", source=pin, program=program, counts=dict(counts), series=out)
  lib.write(target, doc)
  print(doc["counts"], seal(target))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("source", type=Path)
  p.add_argument("dataset", type=Path)
  p.add_argument("pin")
  p.add_argument("target", type=Path)
  a = p.parse_args()
  main(a.source.resolve(), a.dataset.resolve(), a.pin, a.target.resolve())
