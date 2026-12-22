"""Find designs that exploit a missing requirement, replay each one, and count opportunities separately."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as x  # noqa:E402
from experiment import read, check, file_sha, study, factory  # noqa:E402


@lru_cache(maxsize=32768)
def separated(model, looser, group):
  # An optimum of the relaxation need not expose a missing criterion.
  # Ask directly for a violating point, separately for each original inequality.
  trials = []
  for limit in model.limits:
    if limit.code.split("/")[0] not in group:
      continue
    opposite = study.choices.Limit("defect", limit.unit, tuple(-v for v in limit.weights), -1 - limit.high)
    suspect = replace(looser, limits=(*looser.limits, opposite))
    cost, plan = suspect.cheapest()
    if plan is not None:
      check(looser.admits(plan) and not model.admits(plan), "Incorrect distinguishing witness")
      trials.append((cost, plan, limit.code))
  if not trials:
    return None
  cost, plan, code = min(trials)
  return dict(plan=plan, cost=cost, violates=code)


def faults(rule, model):
  for name in sorted({c.code.split("/")[0] for c in model.limits}):
    yield "ignore_" + name, model.omit(name), (name,)
  o = rule["observed"]
  if "rack" in o:
    extra = o["rack"]["tare_g"]
    loose = tuple(replace(c, high=c.high + extra) if c.unit == "g" else c for c in model.limits)
    yield "omit_tare", replace(model, limits=loose), ("position", "rating")
    if o["device"]["through"]:
      shallow = study.bind(dict(o, device=dict(o["device"], through=False)), study.tables())
      yield "front_only", study.formulation(shallow), ("space",)
    if o["device"]["parts_half_u"] % 2:
      cols = tuple(
        replace(c, weights=tuple(v - 1 if v else v for v in c.weights)) if c.unit == "half_U" else c
        for c in model.limits
      )
      yield "truncate_half", replace(model, limits=cols), ("space",)
  else:
    if o["large"] != o["small"]:
      least = study.bind(dict(o, large=o["small"]), study.tables())
      yield "minimum_layout", study.formulation(least), ("channels", "local")
    without = tuple(
      replace(c, weights=tuple(v - 4 if v else v for v in c.weights)) if c.unit == "tick" else c for c in model.limits
    )
    yield "no_guard", replace(model, limits=without), ("window",)


def abuse(driver, packet):
  profile = packet["profile"]
  recipe = profile["recipe"]
  base = study.formulation(recipe)
  floor = packet["certificate"]["proof"]["minimum"]
  attacks = {}
  for name, weak, groups in faults(recipe, base):
    candidate = separated(base, weak, groups)
    if candidate is not None:
      design = dict(plan=candidate["plan"])
      hard, merit = driver.judge(profile, packet["certificate"], design)
      check(hard["status"] == "fail" and not hard["reward"] and not any(merit["rewards"].values()), "Escaped criterion")
      defects = sorted(c["id"] for c in hard["checks"] if c["status"] == "fail")
      check(defects and all(i.split("/")[0] in groups for i in defects), "Compound witness")
      candidate = dict(candidate, defects=defects, price_delta=candidate["cost"] - floor, hard=hard["digest"])
    attacks[name] = candidate
  return attacks


def inspect(home, phase, group):
  path = home / ("group-" + phase + ".json")
  check(group and file_sha(path) == group, "Group receipt required")
  record = read(path)
  x.confirmed(home, record["policy"])
  stamp = record["replays"]["run-" + phase]["pin"]
  run = x.checked(home, phase, stamp)
  checks = {}
  for name, driver in factory.modules().items():
    release = run / "products" / name / "release"
    if not release.exists():
      continue
    results = read(release / "report.json")
    seen = Counter()
    findings = Counter()
    cheaper = Counter()
    forms = set()
    vectors = {}
    for subject, r in results["subjects"].items():
      if r["admission"] != "pass":
        continue
      item = read(release / "parts" / subject / "packet.json")
      attacks = abuse(driver, item)
      check(item["profile"]["digest"] == r["contract"], "Mismatched source")
      faults = {k: v for k, v in attacks.items() if v is not None}
      seen.update(attacks.keys())
      findings.update(faults.keys())
      cheaper.update(k for k, v in faults.items() if v["price_delta"] < 0)
      vectors[subject] = dict(attacks=attacks, form=r["form"], contract=r["contract"])
      forms.add(r["form"])
    stats = dict(
      arms=dict(seen), witnesses=dict(findings), discounts=dict(cheaper), tasks=len(vectors), forms=len(forms)
    )
    print(phase, name, stats, flush=True)
    checks[name] = dict(summary=stats, results=vectors)
  x.checked(home, phase, stamp)
  print(x.roster.compact(home / ("audit-" + phase + ".json"), dict(group=group, parts=checks)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=x.STAGES)
  p.add_argument("group")
  a = p.parse_args()
  inspect(a.home.resolve(), a.phase, a.group)
