"""Optimize constant submissions only after model testing. Preserve development and unseen populations."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from itertools import product
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trials  # noqa:E402
from trials import compiler, check, read, seal, file_sha  # noqa:E402
import open_loop  # noqa:E402
import capped_submissions as frozen  # noqa:E402
import replay_rejections  # noqa:E402


def power_options(study, reps):
  unconditioned = defaultdict(int)
  best = defaultdict(int)
  counts = 0
  # For any fixed model tuple, increasing all counts to the smallest supported ceiling among the tasks
  # already passed cannot lose any of those passes. Include every possible ceiling.
  maxima = {r["rule"]["study"]["maximum_per_zone"] for r in reps}
  for i, r in enumerate(reps):
    rule = r["rule"]
    rates, mass, _, _, n = study.proof.params(rule)
    counts += r["count"]
    for types in product(range(1, len(rates) + 1), repeat=3):
      for limit in maxima:
        p = tuple(z for unit in types for z in (unit, limit))
        if study.proof.calculate(rule, {"plan": list(p)}) is not None:
          unconditioned[p] |= 1 << i
    # All positive masses. Once the first two counts and third model are fixed, at most one final count can tie.
    entries = [(a, q, q * m) for a, m in enumerate(mass, 1) for q in range(1, n + 1) if q * m < r["value"]]
    ties = 0
    for (a, q, x), (b, y, z) in product(entries, repeat=2):
      residual = r["value"] - x - z
      if residual <= 0:
        continue
      for c, g in enumerate(mass, 1):
        last, rem = divmod(residual, g)
        if rem or not 1 <= last <= n:
          continue
        proposal = (a, q, b, y, c, last)
        if study.proof.calculate(rule, dict(plan=list(proposal))) == r["value"]:
          best[proposal] |= 1 << i
          ties += 1
    check(ties == r["ties"], "Optimal designs lost")
  return unconditioned, best, dict(legal=counts, cofinal=len(unconditioned), optimal=len(best))


def items(w, p, name, pin, policy):
  group, stamp = compiler.sources(w, p, name, pin, policy)
  root = group.restored(stamp)
  records = []
  for e in stamp["entries"].values():
    if e.get("task"):
      packet = read(root / "parts" / e["subject"] / "packet.json")
      check(packet["profile"]["digest"] == e["contract"], "Missing provenance")
      records.append(
        dict(
          form=e["form"], rule=packet["profile"]["recipe"], **{k: e["metrics"][k] for k in ("value", "count", "ties")}
        )
      )
  checked = None
  if records:
    ref = group.home.parent / ("trial-" + p) / "audit/review.json"
    journal = read(ref)
    check(
      journal["protocol"] == policy and len(journal["groups"][p]["actions"]) == stamp["summary"]["classes"],
      "Model evaluation missing",
    )
    checked = file_sha(ref)
  return group.study, records, checked


def fit(w, name, policy):
  version = trials.control(w, policy)["studies"][name]
  study, data, review = items(w, "dev", name, version["development"], policy)
  results = open_loop.build(study, data, power_options if name == "dualfeed" else frozen.cooling_options)
  return dict(
    format="texsys.duty.blind/1", domain=name, training=version["development"], model=review, policy=policy, **results
  )


def verify(w, name, policy, fit_pin, first, second):
  version = trials.control(w, policy)["studies"][name]
  ref = w / "release" / name / "constant.json"
  check(file_sha(ref) == fit_pin, "Changed predictor")
  model = read(ref)
  check(
    model["domain"] == name and model["training"] == version["development"] and model["policy"] == policy,
    "Changed fit source",
  )
  prior = set()
  out = {}
  for p, pin in zip(compiler.PHASES, [version["development"], first, second], strict=True):
    method, data, review = items(w, p, name, pin, policy)
    results = replay_rejections.checked(method, data, model, prior)
    if p == "dev":
      check(review == model["model"], "Earlier model evidence changed")
      for goal, column in [("pass", "passed"), ("optimal", "optimal")]:
        for j, k in zip(results[goal], model["goals"][goal]["choices"], strict=True):
          check(
            j["records"][column] == k["records"] and j["all_classes"][column] == k["classes"], "Training discrepancy"
          )
    out[p] = dict(release=pin, model=review, results=results)
    prior.update(x["form"] for x in data)
  return dict(format="texsys.duty.blind.transfer/1", policy=policy, domain=name, plans=fit_pin, stages=out)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("study", choices=compiler.STUDIES)
  p.add_argument("policy")
  p.add_argument("--after", nargs=3)
  a = p.parse_args()
  w = a.home.resolve()
  out = verify(w, a.study, a.policy, *a.after) if a.after else fit(w, a.study, a.policy)
  print(seal(w / "release" / a.study / ("replay.json" if a.after else "constant.json"), out), flush=True)
