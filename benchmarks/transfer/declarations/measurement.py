"""Preserve page, project, physical evidence and distinct optimization denominators."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LAB = HERE.parent
HOME = ROOT / "tools/environment_factory/sizing"
sys.path.insert(0, str(HOME))
import sizing  # noqa: E402
from binding import fingerprint, file_sha  # noqa: E402
from intake import write  # noqa: E402
from publish import require, load  # noqa: E402
from material import discover  # noqa: E402
from comparison import calculate  # noqa: E402
from assessment import evaluate  # noqa: E402
from intake import encode  # noqa: E402

sys.path.insert(0, str(LAB / "grid"))
from closed import run as trial  # noqa: E402
from shipment import pack  # noqa: E402

PAGES = "sha256:311aa8d5fa5581ff79fb8951771389bc88e2e42df29d2c8abda0a1f16608806f"
SHEET = "sha256:a161bf0c925ed97d18e6f23e0496e764fa476a2d4c8585edc901d28c2529295d"
BASELINE = "sha256:7e6747d82a4379939309a46300282dd045f827f5d249c15ff623ba3c5f0c73d2"


def freeze(work):
  fixed = [
    HERE / k
    for k in "protocol.md criteria.md adverse.md public.tsv sample.py chrome.mjs snapshot.py reconcile.mjs measurement.py stress.py".split()
  ]
  fixed.extend([HOME / "test_capacity.py", LAB / "grid/closed.py", LAB / "intake/shipment.py"])
  model = sizing.freeze()
  require(
    file_sha(work / "indexed/snapshot.json") == PAGES
    and file_sha(work / "catalog/SL-70808.pdf") == SHEET
    and file_sha(work / "start/selection.json") == BASELINE,
    "Preassignment drift",
  )
  return dict(
    version=model,
    engine=fingerprint(model),
    sources=PAGES,
    equipment=SHEET,
    selection=BASELINE,
    methods={str(f.relative_to(ROOT)): file_sha(f) for f in fixed},
    legacy=fingerprint(sizing.pipeline.freeze()),
  )


def frozen(work, receipt):
  declaration = load(work / "freeze.json")
  require(file_sha(work / "freeze.json") == receipt and declaration == freeze(work), "Changed study or toolchain")
  return declaration


def verify_cases(root):
  manifest = load(root / "summary.json")
  tasks = []
  for lane in sorted((root / "harbor").glob("*")):
    for key, item in load(lane / "qa.json")["results"].items():
      tasks.append((lane / "tasks" / key, item))
  with ThreadPoolExecutor(max_workers=4) as pool:
    checks = dict(pool.map(trial, tasks))
  require(manifest["classes"] == len(tasks) == len(checks), "Incomplete isolated local test")
  return dict(entries=checks, totals=dict(sum((Counter(v) for v in checks.values()), Counter())))


def qualify(raw, samples, old, first, comparison, prior, scope):
  before = load(old / "summary.json")
  after = load(first / "summary.json")
  source = load(first / "inputs.json")["inputs"]
  previous = load(old / "inputs.json")
  require(previous == source == discover(raw)[1], "Input byte mismatch")
  oldrows = load(old / "compiled/report.json")["subjects"]
  compiled = load(first / "catalog.json")
  tasks = compiled["tasks"]
  current = compiled["subjects"]
  require(
    source["documents"] == len(samples) == len(comparison["rows"]) and set(samples) == set(comparison["rows"]),
    "Missing project material",
  )
  units = {}
  families = defaultdict(list)
  problems = defaultdict(list)
  identities = {}
  for k, entry in sorted(samples.items()):
    detail = comparison["rows"][k]
    name = detail["subject"]
    info = source["entries"][k + ".raw"]
    require(info["subject"] == name and info["seal"] == entry["digest"], "Unbound raw file")
    project = entry["project"]
    families[project].append(k)
    if detail["problems"]:
      problems[k].extend(detail["problems"])
    oldcase = oldrows[name]
    row = current[name]
    count = {
      "read": row["read"] == "pass",
      "facts": bool(detail["admitted"]),
      "available": bool(row["tasks"]),
      "solved": any(v["solver"] == "pass" for v in row["tasks"].values() if "solver" in v),
      "scored": row["admission"] == "pass",
      "verified": row["admission"] == "pass" and not detail["problems"],
    }
    require(count["available"] == count["facts"], "Unbound assessment")
    output = {}
    errors = []
    for family, claim in row["claims"].items():
      question = row["tasks"].get(family, {})
      if question.get("status") != "pass":
        errors.append(family + "/" + question.get("reason", claim.get("reason", "unknown")))
        continue
      path = first / "parts" / name / family
      job, contract, record, design, cases = load(path / "job.json")
      cert = load(path / "basis.json")
      require(
        contract["source"]["seal"] == entry["digest"]
        and question["contract"] == tasks[job]["contract"] == record["contract"]
        and question["equivalence"] == cert["proof"]["key"],
        "Broken task provenance",
      )
      for proposal, value in [(design, cert["value"]), (dict(plan=cert["alternative"]), cert["other_value"])]:
        verdict = evaluate(contract, encode(proposal))
        require(
          verdict["reward"] == 1 and verdict["quality"]["value"] == value == calculate(contract["recipe"], proposal),
          "Quality differs",
        )
      proof = cert["proof"]
      item = dict(
        name=job,
        track=family,
        contract=question["contract"],
        identity=question["equivalence"],
        class_name=tasks[job]["representative"],
        bound=proof,
        value=cert["value"],
        other_value=cert["other_value"],
        attained=cert["at_bound"],
        checks=question["controls"],
        scope=record["observed"],
      )
      output[family] = item
      identities[job] = item
    if row.get("reason"):
      errors.append(row["reason"])
    units[k] = dict(
      project=project,
      ai_label=bool(re.search("智算|人工智能|智能算力|推理算力", entry["title"])),
      location=entry["url"],
      source=entry["digest"],
      before=bool(oldcase["tasks"]),
      legacy_issues=oldcase["blockers"],
      after=row["admission"],
      independent=detail["problems"],
      tasks=output,
      blockers=errors,
      **count,
    )
  for task, i in sorted(identities.items()):
    group = (i["track"], i["identity"])
    anchor = scope + "/" + task
    i["first_seen"] = prior.setdefault(group, anchor)
    i["novel"] = prior[group] == anchor
    require(not i["novel"] or i["class_name"] == task, "Nonrepresentative selected")
  projects = {}
  for project, keys in sorted(families.items()):
    rows = [units[k] for k in keys]
    state = {
      k: any(v[k] for v in rows)
      for k in ("ai_label", "before", "read", "facts", "available", "solved", "scored", "verified")
    }
    state.update(
      records=keys,
      all_verified=all(r["verified"] for r in rows),
      kinds=sorted({family for row in rows for family in row["tasks"]}),
      blocks=sorted({z for row in rows for z in row["blockers"] if not row["verified"]}),
    )
    projects[project] = state

  def summarize(selection):
    return dict(
      projects=len(selection),
      **{
        k: sum(x[k] for x in selection)
        for k in ("before", "read", "facts", "available", "solved", "scored", "verified", "all_verified")
      },
      families=dict(Counter(f for x in selection for f in x["kinds"])),
    )

  figures = summarize(list(projects.values()))
  figures.update(
    distinct=after["classes"],
    novel=sum(v["novel"] for v in identities.values()),
    pages=len(samples),
    instances=len(identities),
    same_validator=len(identities),
    product_specific=0,
    human_hours=None,
  )
  require(
    after["variants"] == len(identities) and after["classes"] == len({v["class_name"] for v in identities.values()}),
    "Class denominator drift",
  )
  return dict(
    summary=figures,
    ai_named=summarize([v for v in projects.values() if v["ai_label"]]),
    other=summarize([v for v in projects.values() if not v["ai_label"]]),
    projects=projects,
    records=units,
    independent_conflicts=dict(problems),
    initial=before,
    first=after,
  )


def assess(work, scope, run, prior, lock):
  src = work / "indexed" / scope
  samples = {k: v for k, v in load(work / "indexed/snapshot.json")["records"].items() if v["split"] == scope}
  prior_log = load(work / ("baseline-" + scope + ".log"))
  legacy = sizing.pipeline.read_receipt(work / ("baseline-" + scope), prior_log["content"])
  release = load(work / (run + ".json"))
  compare = load(work / ("check-" + run + ".json"))
  require(
    compare["engine"] == lock["methods"][str((HERE / "reconcile.mjs").relative_to(ROOT))]
    and compare["snapshot"] == PAGES
    and compare["content"] == release["content"]
    and release["engine"] == lock["engine"]
    and prior_log["engine"] == lock["legacy"],
    "Unknown adjudication",
  )
  target = work / run
  root = sizing.checked(src, target, release["content"], work / "catalog/SL-70808.pdf", SHEET)
  result = qualify(src, samples, legacy, root, compare, prior, scope)
  clocks = load(target / "timing.json")
  result.update(
    legacy=prior_log["content"],
    content=release["content"],
    certificate=file_sha(work / ("check-" + run + ".json")),
    time=clocks,
    controls=verify_cases(root),
  )
  print(scope, result["summary"], result["independent_conflicts"], result["controls"]["totals"], flush=True)
  return result


def main(work, pin, which):
  if which == "freeze":
    doc = freeze(work)
    dest = work / "freeze.json"
    require(not dest.exists(), "Use a new study")
    write(dest, doc)
    print(doc["engine"], file_sha(dest))
    return
  lock = frozen(work, pin)
  prior = {}
  rows = {}
  for name, run in [("dev", "dev"), ("reserve", "first")]:
    if name == "reserve" and which == "dev":
      break
    rows[name] = assess(work, name, run, prior, lock)
  result = dict(format="texsys.capacity.study/1", frozen=pin, stages=rows, classes=len(prior))
  dest = work / ("measure.json" if which == "all" else "measure-dev.json")
  require(not dest.exists(), "Keep original ruling")
  frozen(work, pin)
  write(dest, result)
  print(file_sha(dest))


def shipment(work, pin):
  frozen(work, pin)
  record = load(work / "measure.json")
  require(record["frozen"] == pin, "Stale evaluation")
  result = {}
  for name, run, suffix in [("dev", "dev", "-dev"), ("reserve", "first", "")]:
    stage = record["stages"][name]
    require(not stage["independent_conflicts"] and not stage["first"]["admission"].get("error"), "Quarantined inputs")
    require(load(work / ("repeat-" + run + ".json"))["content"] == stage["content"], "Cold build drift")
    root = sizing.checked(work / "indexed" / name, work / run, stage["content"], work / "catalog/SL-70808.pdf", SHEET)
    if not stage["first"]["classes"]:
      continue
    packed = pack(root / "harbor", work / ("texsys-harbor-v9" + suffix + ".tar.gz"))
    result[name] = dict(
      packed,
      classes=stage["first"]["classes"],
      content=stage["content"],
      manifest=file_sha(root / "harbor/primary/dataset.toml"),
    )
  write(work / "dataset.json", dict(measure=file_sha(work / "measure.json"), archives=result))
  print(result)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("mode", choices=("freeze", "dev", "all", "ship"))
  p.add_argument("work", type=Path)
  p.add_argument("--pin")
  a = p.parse_args()
  if a.mode == "ship":
    shipment(a.work.resolve(), a.pin)
  else:
    main(a.work.resolve(), a.pin, a.mode)
