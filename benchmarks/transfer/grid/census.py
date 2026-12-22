"""Independent batch evaluation. No raw station or network identifiers in the resulting research ledger."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = HERE.parents[2]
HOME = ROOT / "tools/environment_factory/assemblies"
sys.path.insert(0, str(HOME))
import dossier  # noqa: E402
from controls_window import canonical, oracle  # noqa: E402
from intake import write, file_sha, encode  # noqa: E402
from publish import require  # noqa: E402
from window import evaluate, fingerprint  # noqa: E402

sys.path.insert(0, str(LAB / "intake"))
from novel import load, prior  # noqa: E402
from scope_set import PIN  # noqa: E402


def seal():
  previous = LAB / "evidence/transfer-7"
  audit = [
    HERE / k
    for k in [
      "protocol.md",
      "conditions.md",
      "scope_set.py",
      "reconcile.mjs",
      "census.py",
      "reduction.py",
      "marginal.py",
      "acquire.py",
      "closed.py",
    ]
  ]
  audit.extend(
    [
      HOME / "test_dossiers.py",
      LAB / "intake/novel.py",
      LAB / "intake/panel.py",
      LAB / "evidence/delivery/products.json",
      previous / "measure.json",
      previous / "freeze.json",
    ]
  )
  version = dossier.freeze()
  return dict(
    version=version,
    engine=fingerprint(version),
    baseline=fingerprint(dossier.pipeline.freeze()),
    data=PIN,
    methods={str(f.relative_to(ROOT)): file_sha(f) for f in audit},
  )


def history(root):
  pack = prior(root / "packets2")
  stage = load(LAB / "evidence/transfer-7/measure.json")["stages"]
  for split, sub in [("dev", "dev-03"), ("blind", "trial-1")]:
    older = stage[split]
    require(len(pack.problems) == older["prior"], "Unknown task history")
    source = dossier.pipeline.read_receipt(root / "intake7" / sub, older["content"])
    for name in sorted(older["issues"]):
      v = load(source / "compiled" / name / "contract.json")
      pack.add("v7/" + split + "/" + name, v["recipe"])
    require(len(pack.problems) == older["cumulative"], "Old task count mismatch")
  return pack, {}


def read_baseline(work, split, comparison, engine):
  path = work / ("baseline-" + split)
  log = load(work / ("baseline-" + split + ".log"))
  release = dossier.pipeline.read_receipt(path, log["content"])
  require(log["engine"] == engine and log["documents"] == log["files"], "Changed control treatment")
  summary = load(release / "summary.json")
  for k, v in summary.items():
    require(log[k] == v, "Inconsistent baseline")
  names = load(release / "inputs.json")["entries"]
  subjects = load(release / "compiled/report.json")["subjects"]
  require(
    len(names) == sum(t["counts"]["nodes"] + t["counts"]["feeders"] for t in comparison["cases"].values()),
    "Missing documents",
  )
  present = {}
  for site in comparison["cases"]:
    subset = [subjects[t["subject"]] for name, t in names.items() if name.startswith(site + "/")]
    require(subset, "Omitted site")
    present[site] = dict(
      records=len(subset),
      eligible=sum(bool(s["tasks"]) for s in subset),
      variants=sum(len(s["tasks"]) for s in subset),
      classes=summary["classes"] if len(comparison["cases"]) == 1 else None,
      issues=dict(Counter(i for s in subset for i in s["blockers"])),
    )
  return dict(receipt=log["content"], summary=summary, prior_by_site=present)


def attribution(job, prev, key):
  groups, batches = prev
  profile = job[1]
  family = profile["recipe"]["family"]
  recipe = profile["recipe"]
  if family != "batch":
    return groups.add(key, recipe)
  f, p = recipe["observed"], recipe["study"]
  prop = job[3]
  own = evaluate(profile, encode(prop))
  state, cost = oracle(f, p, prop)
  require(
    state == own["status"] == "pass" and cost[0] == own["quality"]["value"] and cost[1] == own["metrics"]["peak"],
    "Trial drift",
  )
  return batches.setdefault(canonical(f, p), key)


def assess(work, split, run, content, other, prev, pinned):
  binder = load(other)
  require(
    binder["split"] == split and binder["content"] == content and binder["engine"] == file_sha(HERE / "reconcile.mjs"),
    "Independent reference drift",
  )
  baseline = read_baseline(work, split, binder, pinned["baseline"])
  result, index = dossier.check(work / split, run, content)
  summary = load(result / "summary.json")
  data = load(result / "catalog.json")
  times = load(run / "timing.json")
  require(file_sha(run / "timing.json") == load(run / "receipt.json")["timing"], "Timing drift")
  require(data["engine"] == summary["engine"] == pinned["engine"], "Generator mismatch")
  require(
    set(data["groups"]) == {v["scope"] for v in binder["cases"].values()}
    and summary["scopes"] == summary["distinct"] == len(binder["cases"]),
    "Unmatched dossier",
  )
  sites = {}
  tasks = {}

  def cumulative():
    return len(prev[0].problems) + len(prev[1])

  start = cumulative()
  for site, audit in sorted(binder["cases"].items()):
    key = audit["scope"]
    row = data["groups"][key]
    st = row["stats"]
    base = baseline["prior_by_site"][site]
    reference = audit["counts"]
    discrepancies = dict(
      issues=audit["issues"],
      counts=audit["countDifferences"],
      fields=audit["disagreements"],
      missed_groups=reference["skippedGroups"],
      missed_jobs=reference["potential"] - reference["joined"],
    )
    require(st["files"] == base["records"] and index["seals"][key] == row["seal"], "Per-site drift")
    growth = Counter()
    repeated = Counter()
    scheduled = {}
    kinds = Counter()
    for name, desc in sorted(row["index"].items()):
      job = load(result / "parts" / key / "jobs" / (name + ".json"))
      require(job[1]["digest"] == desc["contract"] and job[1]["source"]["seal"] == row["seal"], "Unbound source")
      meta = data["tasks"][name]
      family = desc["family"]
      kinds[family] += 1
      if family == "batch":
        scheduled = dict(statement=job[1]["digest"], witness=len(job[1]["witness"]), status=row["schedule"])
      identity = split + "/" + name
      alias = attribution(job, prev, identity)
      rep = meta["representative"]
      check = load(result / "harbor" / meta["track"] / "tasks" / rep / "tests/contract.json")
      require(check["digest"] == data["tasks"][rep]["contract"], "Harbor task drift")
      if alias == identity:
        growth[family] += 1
      else:
        repeated[alias.split("/")[0]] += 1
      tasks[name] = dict(site=site, alias=alias, representative=rep, kind=family, contract=desc["contract"])
    sites[site] = dict(
      files=st["files"],
      devices=st["devices"],
      resources=st["resources"],
      observations=st,
      confirmed=reference,
      controls=row["controls"],
      deviations=discrepancies,
      schedule=row["schedule"],
      certificate=scheduled,
      variants=dict(kinds),
      net_new=dict(growth),
      previous=dict(repeated),
      executable=bool(kinds),
      scope=key,
      ledger=row["seal"],
      timings=times["entries"][key],
    )
  require(len(tasks) == len(data["tasks"]) == summary["variants"], "Missing variant")
  require(len({x["representative"] for x in tasks.values()}) == summary["classes"], "Missing class")
  admitted = sum(v["executable"] for v in sites.values())
  old = sum(bool(x["eligible"]) for x in baseline["prior_by_site"].values())
  total = Counter(k for item in sites.values() for k, n in item["net_new"].items() for _ in range(n))
  require(start + sum(total.values()) == cumulative(), "New problem union")
  totals = dict(
    files=summary["files"],
    sites=len(sites),
    before=old,
    distinct_scopes=len(data["groups"]),
    with_modules=sum(v["observations"]["with_modules"] > 0 for v in sites.values()),
    eligible_compute=sum(v["observations"]["populations"] > 0 for v in sites.values()),
    matched=sum(v["observations"]["matched_with_ratings"] > 0 for v in sites.values()),
    scheduled=sum(v["schedule"]["status"] == "pass" for v in sites.values()),
    admitted=admitted,
    equipment=sum(v["devices"] for v in sites.values()),
    resources=sum(v["resources"] for v in sites.values()),
    gpu_nodes=sum(v["observations"]["with_modules"] for v in sites.values()),
    with_matches=sum(v["observations"]["matched_with_ratings"] for v in sites.values()),
    variants=len(tasks),
    families=summary["families"],
    classes=summary["classes"],
    before_classes=start,
    new=dict(total),
    previous_verifier=sum(v["kind"] != "batch" for v in tasks.values()),
    group_sizes=summary["sizes"],
    cumulative=cumulative(),
    bespoke_for_admitted=0,
    human_hours=None,
  )
  return dict(
    sites=sites,
    baseline=baseline,
    totals=totals,
    links=tasks,
    totals_ms=times["total_ms"],
    content=content,
    crosscheck=file_sha(other),
  )


def main():
  cli = ArgumentParser(description=__doc__)
  act = cli.add_subparsers(dest="action", required=True)
  sub = act.add_parser("freeze")
  sub.add_argument("out", type=Path)
  sub = act.add_parser("compare")
  sub.add_argument("work", type=Path)
  sub.add_argument("pin", type=Path)
  sub.add_argument("out", type=Path)
  sub.add_argument("--dev", required=True, nargs=3, metavar=("RUN", "CONTENT", "AUDIT"))
  sub.add_argument("--reserve", nargs=3, metavar=("RUN", "CONTENT", "AUDIT"))
  x = cli.parse_args()
  pinned = seal()
  if x.action == "freeze":
    write(x.out, pinned)
    print(file_sha(x.out), pinned["engine"])
    return
  require(pinned == load(x.pin) and file_sha(x.work / "batch.json") == pinned["data"], "Unsealed protocol")
  series = history(x.work.resolve().parent)
  results = {}
  for phase, arg in [("dev", x.dev), ("reserve", x.reserve)]:
    if not arg:
      continue
    results[phase] = assess(x.work, phase, Path(arg[0]), arg[1], Path(arg[2]), series, pinned)
    print(phase, results[phase]["totals"])
  write(x.out, dict(format="texsys.scope.transfer/1", stages=results, freeze=file_sha(x.pin)))
  print(file_sha(x.out))


if __name__ == "__main__":
  main()
