"""Bind the two mechanical studies and held-out controls before reading any new engineering decisions."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import projection as p  # noqa:E402
from projection import old, Collection, grouped, source_batch, press, ledger, check, save, file_sha, fingerprint  # noqa:E402
import indexed  # noqa:E402

sys.path[:0] = [str(HERE.parent), str(HERE.parent / "telemetry")]
import paired_quality as paired  # noqa:E402

RIGID = "sha256:73c72b34937ddc2697afc15cac501060b8f82689a6bc4573439bf85801b268e4"
INDEXED = "sha256:e05baa04dc52f803433eccfbee3806273ed84c07feb7f2acaacfce40b89b5e3f"
ADJUSTABLE = "sha256:12ab7f4c753bab64ff4a32fdf470491c76890c3095a92c563f2853daba20b6c4"
ENGINES = {"rigid": (press, p.RIGID), "indexed": (indexed, ADJUSTABLE)}
DEVELOPMENT = {"rigid": RIGID, "indexed": INDEXED}


def snapshot(home, step, kind, pin, policy=None):
  tool, engine = ENGINES[kind]
  root = home / (kind + "-" + step)
  path = root / "study.json"
  check(pin and file_sha(path) == pin, "Unfamiliar cohort")
  report = ledger(path)
  groups = report["groups"]
  check(
    report["engine"] == engine
    and report["pool"] == old.PANEL
    and report["split"] == step
    and report["initial"] == p.PREVIOUS[step]
    and report["method"] == file_sha(Path(p.__file__))
    and report["registry"] == policy
    and report["summary"] == p.count(list(groups.values())),
    "Unexpected registration",
  )
  pool, batches, pins = p.roster(home, step)
  wrapper = Collection(tool, home, old.PANEL)
  check(fingerprint(source_batch.freeze(wrapper)) == engine, "Changed equipment")
  for name, subjects in batches.items():
    location = root / name
    record = report["shards"][name]
    check(record["cold_match"] and file_sha(location / "receipt.json") == record["seal"], "Unattested content")
    grouped.trusted(wrapper, home / "raw" / name, location, record["content"])
    before = p.earlier(home, name, pool, subjects, pins[name])
    records, timing = p.breakdown(location, subjects, before, pool, engine)
    check({k: groups[k] for k in subjects} == records and timing == record["timing"], "Unbound decisions")
  check(set(groups) == set().union(*(set(items) for items in batches.values())), "Unregistered sources")
  return report


def packets(home, study):
  step = study["split"]
  root = home / ("indexed-" + step)
  batches = old.collections(old.bound(home), step)
  for name, items in sorted(batches.items()):
    for group in sorted(items):
      row = study["groups"][group]
      if "task" in row:
        path = root / name / "batch/release/parts" / row["source_id"] / "packet.json"
        item = ledger(path)
        check(
          item["name"] == row["task"]
          and item["profile"]["digest"] == row["contract"]
          and item["profile"]["source"]["facts"] == row["coordinates"],
          "Detached task",
        )
        yield group, row, item


def constant(home):
  report = snapshot(home, "dev", "indexed", INDEXED)
  by_code = {}
  plans = Counter()
  mounts = Counter()
  for _, row, task in packets(home, report):
    plan = task["choices"]["reference"]["plan"]
    check(
      indexed.proof.calculate(task["profile"]["recipe"], dict(plan=plan)) == row["metrics"]["value"],
      "Unqualified control",
    )
    key = fingerprint(plan)
    by_code[key] = plan
    plans[key] += 1
    mounts[tuple(plan[:3])] += 1
  dominant = min(plans, key=lambda k: (-plans[k], k))
  popular = min(mounts, key=lambda k: (-mounts[k], k))
  return dict(
    count=sum(plans.values()),
    plan=by_code[dominant],
    mount=list(popular),
    matches=plans[dominant],
    uses=mounts[popular],
  )


def greedy(rule, base):
  o = rule["observed"]
  plan = list(base)
  for keys in o["variants"]:
    used = set()
    triples = []
    for sites, commands in indexed.paths(keys, o["ticks_per_u"], base):
      if used.isdisjoint(sites):
        used.update(sites)
        triples.append(commands)
    plan.append(indexed.ordered(triples))
  return dict(plan=plan)


def baselines(rule, prior):
  o = rule["observed"]
  fixed = greedy(rule, prior["mount"])
  options = []
  for v in press.proof.VECTORS:
    trial = press.design(o, v)
    if trial:
      value, plan = trial
      options.append((value, plan[:2] + [0] + [[2 * i for i in row] for row in plan[2:]]))
  for_rigid = min(options)[1] if options else [8, 0, 0, *([] for _ in o["variants"])]
  attempts = []
  for base in indexed.proof.SETTINGS:
    candidate = greedy(rule, base)
    score = indexed.proof.calculate(rule, candidate)
    if score is not None:
      attempts.append((score, candidate["plan"]))
  best = dict(plan=min(attempts)[1]) if attempts else fixed
  return dict(constant=dict(plan=prior["plan"]), common=fixed, greedy=best, rigid=dict(plan=for_rigid))


def registration(home):
  check(file_sha(home / "pool.json") == old.PANEL, "Changed panel")
  old.panel.verified(home)
  for k, (tool, expected) in ENGINES.items():
    check(fingerprint(source_batch.freeze(Collection(tool, home, old.PANEL))) == expected, "Evaluation change " + k)
  methods = [Path(__file__), HERE / "indexed.md", Path(p.__file__), Path(old.__file__), Path(old.panel.__file__)]
  return dict(
    format="texsys.dual.study/1",
    pool=old.PANEL,
    old=p.PREVIOUS,
    development=DEVELOPMENT,
    engines={k: e for k, (_, e) in ENGINES.items()},
    methods={s.name: file_sha(s) for s in methods},
    controls=paired.settings(indexed.proof),
  )


def verify(home, stamp):
  path = home / "index-policy.json"
  check(stamp and file_sha(path) == stamp, "Changed conditions")
  doc = ledger(path)
  check(doc["protocol"] == registration(home), "Changed evaluation")
  return doc


def begin(home):
  info = registration(home)
  snapshot(home, "dev", "rigid", RIGID)
  prior = constant(home)
  result = dict(protocol=info, prior=prior)
  print(save(home / "index-policy.json", result), {k: v for k, v in prior.items() if k != "plan"}, flush=True)


def held(home, stage, stamp):
  verify(home, stamp)
  studies = {}
  for kind, (tool, expected) in ENGINES.items():
    loc = home / (kind + "-" + stage)
    p.build(home, stage, loc, tool, expected, stamp)
    studies[kind] = file_sha(loc / "study.json")
    snapshot(home, stage, kind, studies[kind], stamp)
  verify(home, stamp)
  print(save(home / (stage + "-pair.json"), dict(version=stamp, split=stage, studies=studies)), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("operation", choices=("register", "first", "second"))
  parser.add_argument("--pin")
  args = parser.parse_args()
  if args.operation == "register":
    begin(args.home.resolve())
  else:
    held(args.home.resolve(), args.operation, args.pin)
