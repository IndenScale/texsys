"""One lot-to-Harbor protocol for grouped equipment dossiers across engineering families."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "tools/environment_factory/catalogue")]
import segments  # noqa: E402
from catalog_paths import raw, lib, partition, check, identity  # noqa:E402
import material_sets as lots  # noqa:E402
import scored_runs  # noqa:E402
from enriched import verify_controls, engine  # noqa:E402
from review_metrics import summary, comparison  # noqa:E402

sys.path.append(str(HERE / "intake"))
from shipment import pack  # noqa:E402

write = lib.write
seal = lib.file_sha
fingerprint = lib.fingerprint
load = lib.load
MODEL = dict(id="Qwen4-35B-A3B-oQ8e", max_tokens=3072, max_turns=3, temperature=0)


def programs(driver, methods):
  files = [
    Path(__file__),
    HERE / "scored_runs.py",
    HERE / "review_metrics.py",
    HERE / "paired_actions.py",
    HERE / "intake/shipment.py",
    HERE / "program.py",
    HERE / "compute/Containerfile",
    HERE.parent / "engineering/evaluate_model.py",
    *methods,
  ]
  check(len(files) == len(set(files)), "Duplicate measurement code")
  return dict(
    material=raw.freeze(driver),
    incremental=segments.fingerprint_of(driver),
    harbor=engine(),
    policy=MODEL,
    scripts={f.relative_to(lib.ROOT).as_posix(): seal(f) for f in files},
  )


def check_pins(home, record):
  for rel, sha in record.items():
    check(seal(home / rel) == sha, "Stale evidence " + rel)


def material(driver, home, fold, name, pin):
  root = lots.trusted(driver, home / "originals" / fold, home / name, pin)
  facts = load(root / "report.json", max_bytes=segments.LIMIT)
  check(not facts["decisions"].get("error"), "Unresolved execution error")
  release = home / name / "batch/release"
  keys = load(release / "report.json", max_bytes=lib.batches.REPORT_LIMIT)["tasks"] if release.exists() else {}
  packets = {
    k: load(release / "parts" / d["source"] / "packet.json") for k, d in keys.items() if k == d["representative"]
  }
  check(len(packets) == facts["classes"] and len(keys) == facts["tasks"], "Partial task set")
  return facts, release, packets


def matched_source(registry, downloads, snapshot):
  recorded = {}
  ms = 0
  for label in registry:
    for rel, r in downloads[label].items():
      ms += r["ms"]
      if r["state"] == "received":
        recorded[label + "/" + rel] = dict(seal=r["sha"], bytes=r["size"])
      else:
        check(r["state"] == "unavailable", "Unknown retrieval result")
  check(recorded == snapshot["entries"], "Omitted or changed material")
  return dict(files=len(recorded), bytes=sum(d["bytes"] for d in recorded.values()), attempt_ms=round(ms, 3))


def measured(driver, home, fold, record, sources, prior, *, growth=True):
  label, pin = record
  src = home / "originals" / fold
  root = home / label
  snap = partition.inventory(src)
  intake = matched_source(sources, load(home / "downloads.json")["files"], snap)
  report, release, packets = material(driver, home, fold, label, pin)
  classes = {o["form"] for s in report["sources"].values() for o in s["objects"] if o["admission"] == "pass"}
  check(len(classes) == len(packets), "Not all decision classes represented")
  before = load(home / ("baseline-" + fold + ".json"))
  check(before["registered"] == sources, "Former denominator changed")
  outcomes = {}
  admitted = Counter()
  problems = Counter()
  scopes = Counter()
  code = set()
  slots = {}
  for key, group in sources.items():
    selected = [n for n in snap["entries"] if n.startswith(key + "/")]
    row = report["sources"][lots.name(key)]
    verified = [v for v in row["objects"] if v["admission"] == "pass"]
    check((row["status"] == "pass") == bool(verified), "Object stage vs file stage")
    found = [v["task"] for v in verified]
    flags = dict(
      registrations=1,
      received=int(bool(selected)),
      baseline=int(key in before["facilities"]),
      projected=int(row["admission"] == "pass"),
      executable=int(bool(found)),
      tasks=len(found),
      with_new_form=int(any(v["form"] not in prior for v in verified)),
    )
    blockers = [v["blocker"] for v in row["objects"] if v["blocker"]]
    if row["blocker"]:
      blockers.append(row["blocker"])
    problems.update(blockers)
    admitted.update(flags)
    slots.setdefault(group, Counter()).update(flags)
    decisions = {}
    for v in verified:
      task = load(release / "parts" / v["subject"] / "packet.json")
      code.add(task["profile"]["runtime"])
      decisions[v["task"]] = dict(
        form=v["form"],
        inputs=task["profile"]["recipe"]["observed"],
        metrics=load(release / "report.json", max_bytes=lib.batches.REPORT_LIMIT)["subjects"][v["subject"]]["metrics"],
        contract=task["profile"]["digest"],
      )
      scopes[task["profile"]["recipe"]["observed"].get("boundary", "unspecified")] += 1
    outcomes[key] = dict(group=group, files=len(selected), status=row["status"], reasons=blockers, work=decisions)
  check(
    len(outcomes) == report["files"] and len(code) <= 1 and admitted["tasks"] == report["tasks"],
    "Lost schedule or changed verifier",
  )
  result = dict(
    origin=pin,
    cohort=fold,
    acquisition=intake,
    counts=dict(admitted),
    groups={k: dict(v) for k, v in slots.items()},
    boundaries=dict(scopes),
    blockers=dict(problems),
    records=outcomes,
    classes=sorted(classes),
    novel=sorted(classes - prior),
    runtime=sorted(code),
    template_reuse=admitted["executable"],
    individual_implementations=0,
    human_s=None,
    cold_ms=load(root / "timing.json")["total_ms"],
  )
  if growth:
    result["growth"] = increments(driver, src, root, report, home)
  check(partition.inventory(src) == snap, "Materials changed")
  return result


def increments(driver, src, root, baseline, home):
  data = {}
  with TemporaryDirectory(dir=home) as tmp:
    target = Path(tmp) / "store"
    build = perf_counter()
    pin = segments.start(driver, target)
    start_ms = segments.elapsed(build)
    for branch in sorted(src.iterdir()):
      start = perf_counter()
      with TemporaryDirectory(dir=home) as run:
        snap = partition.inventory(branch)
        for rel, value in snap["entries"].items():
          check(partition.stream(branch / rel, Path(run) / branch.name / rel) == value, "Changed received bytes")
        with lots.view(driver, Path(run)) as (adapted, view):
          event = segments.add(adapted, view, target, pin, branch.name)
      wall = segments.elapsed(start)
      folder = target / "pieces" / segments.code(event["unit"])
      documents = load(folder / "projection/report.json")["sources"]
      tag = lots.name(branch.name)
      check(documents == {tag: baseline["sources"][tag]}, "Isolated admission disagrees with full run")
      for q in documents[tag]["objects"]:
        if q["admission"] == "pass":
          filename = Path("batch/release/parts") / q["subject"] / "packet.json"
          check(seal(folder / filename) == seal(root / filename), "Isolated evaluation drift")
      data[branch.name] = dict(
        delta=event["delta"], unit=event["unit"], compile_ms=event["compile_ms"], add_ms=event["ms"], wall_ms=wall
      )
      pin = event["content"]
    start = perf_counter()
    out = Path(tmp) / "published"
    with lots.view(driver, src) as (adapted, view):
      release = segments.assemble(adapted, view, target, pin, out)
    wall = segments.elapsed(start)
    if baseline["classes"]:
      check(
        release["delivery"]["content"]
        == identity(root / "batch/release/harbor/primary")
        == identity(out / "harbor/primary"),
        "Harbor release drift",
      )
    else:
      check(release["delivery"] is None, "Spurious tasks")
    check(
      release["counts"]["classes"] == baseline["classes"] and release["counts"]["tasks"] == baseline["tasks"],
      "Changed class count",
    )
  samples = [r["wall_ms"] for r in data.values()]
  success = [r["wall_ms"] for r in data.values() if r["delta"]["tasks"]]
  return dict(
    order=list(data),
    steps=data,
    initialize_ms=start_ms,
    insertion_ms=round(sum(samples), 4),
    median_ms=median(samples),
    with_new_tasks_median_ms=median(success) if success else None,
    publish_ms=wall,
    content=release["delivery"],
  )


def campaign(driver, home, study, dest, script, groups, alternatives, registration, edition):
  check(not dest.exists(), "New run directory needed")
  bundles = {}
  scores = {}
  queue = []
  for fold, (folder, pin) in groups.items():
    _, release, packets = material(driver, home, fold, folder, pin)
    if not packets:
      continue
    record, probes = scored_runs.cohort(
      home / "agent",
      dest,
      fold,
      release / "harbor/primary",
      MODEL,
      packets,
      driver.judge,
      lambda rule: alternatives(rule, study["policy"]),
      dict(rule=study["policy"], freeze=registration),
    )
    before = load(home / "agent" / (fold + "-code") / "independent.json")
    check(
      before["adapter"] == seal(script)
      and before["checker"] == seal(Path(driver.proof.__file__))
      and before["runner"] == seal(HERE / "paired_actions.py")
      and record["parents"]["program"]["instrument"] == seal(HERE / "compute/Containerfile"),
      "Program interface changed",
    )
    scores[fold] = dict(metrics=summary(record["actions"]), paired=comparison(record["actions"], "direct", "program"))
    bundles[fold] = record
    queue.extend(probes)
    print(fold, {k: (x["n"], x["passed"], x["optimal"]) for k, x in scores[fold]["metrics"].items()}, flush=True)
  check(bundles, "No exercise to regrade")
  tested = verify_controls(queue)
  check(sum(sum(x.values()) for x in tested.values()) == len(queue), "Partial local checker executions")
  tasks = pack(dest / "harbor", dest / f"texsys-harbor-v{edition}.tar.gz")
  trace = pack(home / "agent", dest / f"transfer{edition}-model.tar.gz")
  return dict(
    format="texsys.grouped.campaign/1",
    engine=engine(),
    registration=registration,
    inputs=groups,
    groups=bundles,
    summaries=scores,
    standalone=tested,
    archives=dict(delivery=tasks, model=trace),
  )
