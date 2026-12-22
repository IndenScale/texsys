"""File-only, content-addressed batches of verified design problems. Input bytes cannot select the evaluator."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from texsys.environments.contracts import Outside, require
from texsys.strict_json import load
from texsys.status import status_exit_code
from intake import file_sha, write
from material import discover, separate
import delivery
import qualified
from pipeline import fingerprint, identity, milliseconds, valid_out, ROOT

VERSION = "texsys.design.batch/1"
REPORT_LIMIT = 128 * 1024**2


def check(ok, why):
  if not ok:
    raise ValueError(why)


def freeze(driver):
  paths = [
    Path(__file__),
    Path(qualified.__file__),
    Path(delivery.__file__),
    Path(driver.__file__),
    Path(driver.kernel.__file__),
    Path(driver.proof.__file__),
  ]
  return dict(
    version=VERSION,
    dependencies=driver.dependencies(),
    modules={str(p.relative_to(ROOT)): file_sha(p) for p in paths},
    scope=driver.SCOPE,
  )


def trusted(driver, out, pin):
  check(
    pin
    and out.is_dir()
    and not out.is_symlink()
    and {p.name for p in out.iterdir()} == {"release", "receipt.json", "timing.json"},
    "Expected an externally pinned run",
  )
  folder = out / "release"
  policy = freeze(driver)
  receipt = load(out / "receipt.json")
  check(
    receipt["format"] == VERSION
    and receipt["content"] == pin
    and receipt["engine"] == fingerprint(policy)
    and receipt["timing"] == file_sha(out / "timing.json")
    and load(folder / "engine.json") == policy
    and identity(folder) == pin,
    "Policy, input, or delivery changed",
  )
  return folder


def one(driver, unit, target, engine):
  t = perf_counter()
  row = dict(source=unit.signature, stage="input", admission="indeterminate", product_release=False)
  timer = {}
  try:
    require(unit.log is None, "unmodelled_companion")
    observed, trace = driver.observe(unit.source.read())
    facts = fingerprint(observed)
    check(trace["source"] == unit.source.seal and trace["facts"] == facts, "Observation receipt mismatch")
    write(target / "observation.json", dict(facts=observed, trace=trace))
    row.update(stage="observed", observation=facts, digest=fingerprint(trace))
    timer["observation_ms"] = milliseconds(t)
    start = perf_counter()
    rule = driver.recipe(observed)
    driver.kernel.validate(rule)
    check(fingerprint(rule["observed"]) == facts and rule["family"] == driver.SCOPE["family"], "Unbound facts")
    row.update(stage="compiled")
    timer["compile_ms"] = milliseconds(start)
    start = perf_counter()
    measurement, certificate, choices = driver.solve(rule)
    row.update(stage="solved", metrics=measurement)
    timer["solution_ms"] = milliseconds(start)
    require(certificate and choices, "no_nontrivial_exercise")
    start = perf_counter()
    source = dict(
      origin="urn:" + unit.source.seal, seal=unit.source.seal, facts=facts, evidence=row["digest"], extractor=engine
    )
    packet = driver.packet(unit.key, rule, source, certificate, choices)
    contract = qualified.bind(rule, source, driver.kernel)
    check(
      packet["profile"] == contract and packet["record"]["contract"] == contract["digest"], "Incorrect task binding"
    )
    check(packet["certificate"] == qualified.certificate(contract, certificate, driver.proof), "Proof drift")
    controls = packet["controls"]
    expect = dict(
      reference="pass",
      initial="fail",
      absent="indeterminate",
      missing="indeterminate",
      invalid="error",
      claim="fail",
      alternative="pass",
    )
    check(
      all(controls[k]["status"] == v for k, v in expect.items())
      and packet["grades"]["reference"]["rewards"]["at_bound"] == 1
      and 0 < packet["grades"]["alternative"]["rewards"]["efficiency"] < 1,
      "Insufficient task controls",
    )
    form = driver.equivalence(rule, measurement, certificate)
    write(target / "packet.json", packet)
    row.update(
      stage="verified",
      admission="pass",
      task=packet["name"],
      contract=contract["digest"],
      form=form,
      controls=len(controls),
    )
    timer["audit_ms"] = milliseconds(start)
  except Outside as exc:
    row.update(blocker=str(exc)[:150])
  except Exception as exc:
    row.update(admission="error", blocker=type(exc).__name__ + ":" + str(exc)[:150])
  timer["total_ms"] = milliseconds(t)
  return row, timer


def assess(driver, units, prior, output, engine):
  rows = {}
  times = {}
  cached = []
  representatives = {}
  packets = []
  tasks = {}
  old = load(prior / "report.json", max_bytes=REPORT_LIMIT)["subjects"] if prior else {}
  for code, unit in units.items():
    target = output / "parts" / code
    if code in old and old[code]["admission"] != "error" and old[code]["source"] == unit.signature:
      start = perf_counter()
      row = old[code]
      if (prior / "parts" / code).exists():
        shutil.copytree(prior / "parts" / code, target)
      cached.append(code)
      times[code] = dict(copy_ms=milliseconds(start))
    else:
      row, times[code] = one(driver, unit, target, engine)
    rows[code] = row
    if row["admission"] != "pass":
      continue
    packet = load(target / "packet.json")
    task = row["task"]
    check(
      task not in tasks and packet["name"] == task and packet["profile"]["digest"] == row["contract"],
      "Task identity changed",
    )
    rep = representatives.setdefault(row["form"], task)
    tasks[task] = dict(source=code, form=row["form"], representative=rep, contract=row["contract"])
    if task == rep:
      packets.append(packet)
  result = dict(format=VERSION, engine=engine, subjects=rows, tasks=tasks)
  write(output / "report.json", result)
  start = perf_counter()
  issued = delivery.bundle(
    output / "harbor/primary",
    packets,
    engine,
    project=driver.SCOPE["project"],
    version=driver.SCOPE["version"],
    title=driver.SCOPE["title"],
    kernel=driver.kernel,
    checker=driver.proof,
    instruction=driver.prompt,
  )
  return result, issued, dict(cached=cached, measurements=times, harbor_ms=milliseconds(start))


def build(driver, src, out, version=None, prior=None):
  start = perf_counter()
  separate(src, out)
  valid_out(out)
  policy = freeze(driver)
  engine = fingerprint(policy)
  check(not version or engine == version, "Unexpected compiler identity")
  units, index = discover(src)
  scan = milliseconds(start)
  old = None
  if prior:
    separate(src, prior[0])
    separate(prior[0], out)
    old = trusted(driver, *prior)
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "new"
    dest = stage / "release"
    write(dest / "engine.json", policy)
    write(dest / "inputs.json", index)
    result, issue, timer = assess(driver, units, old, dest, engine)
    rows = result["subjects"]
    stats = dict(
      format=VERSION,
      engine=engine,
      materials=len(rows),
      documents=index["documents"],
      files=index["files"],
      stages=dict(Counter(v["stage"] for v in rows.values())),
      admission=dict(Counter(v["admission"] for v in rows.values())),
      blockers=dict(Counter(v["blocker"] for v in rows.values() if "blocker" in v)),
      records=len(result["tasks"]),
      classes=issue["classes"] if issue else 0,
      delivery=issue,
      product_releases=0,
    )
    write(dest / "summary.json", stats)
    check(policy == freeze(driver) and index == discover(src)[1], "Unstable build")
    if prior:
      trusted(driver, *prior)
    content = identity(dest)
    timer.update(scan_ms=scan, total_ms=milliseconds(start))
    write(stage / "timing.json", timer)
    write(
      stage / "receipt.json",
      dict(format=VERSION, content=content, engine=engine, timing=file_sha(stage / "timing.json")),
    )
    stage.rename(out)
  return dict(stats, content=content, cached=len(timer["cached"]), elapsed_ms=timer["total_ms"])


def score(driver, source, out, pin, task, design):
  root = trusted(driver, out, pin)
  check(discover(source)[1] == load(root / "inputs.json"), "Changed source")
  tasks = load(root / "report.json", max_bytes=REPORT_LIMIT)["tasks"]
  check(task in tasks, "Unknown or unverified task")
  packet = load(root / "parts" / tasks[task]["source"] / "packet.json")
  profile = packet["profile"]
  check(packet["name"] == task and tasks[task]["contract"] == profile["digest"], "Incorrect binding")
  hard = qualified.judge(profile, driver.kernel, qualified.candidate(design))
  merit = qualified.earned(profile, hard, packet["certificate"], driver.proof)
  trusted(driver, out, pin)
  check(discover(source)[1] == load(root / "inputs.json"), "Changed during evaluation")
  return dict(status=hard["status"], decision=hard, efficiency=merit)


def cli(driver):
  p = ArgumentParser(description=driver.__doc__)
  sub = p.add_subparsers(dest="mode", required=True)
  sub.add_parser("freeze")
  for name in ("build", "verify", "score"):
    task = sub.add_parser(name)
    task.add_argument("source", type=Path)
    task.add_argument("out", type=Path)
    task.add_argument("--expect", required=name != "build")
    if name == "build":
      task.add_argument("--engine")
      task.add_argument("--reuse", type=Path)
    if name == "score":
      task.add_argument("task")
      task.add_argument("candidate", type=Path)
  opt = p.parse_args()
  if opt.mode == "freeze":
    print(fingerprint(freeze(driver)))
    return 0
  src, out = opt.source.absolute(), opt.out.absolute()
  if opt.mode == "score":
    result = score(driver, src, out, opt.expect, opt.task, opt.candidate)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return status_exit_code(result["status"])
  if opt.mode == "build":
    if bool(opt.reuse) != bool(opt.expect):
      p.error("--reuse and --expect must be specified together")
    result = build(driver, src, out, opt.engine, (opt.reuse, opt.expect) if opt.reuse else None)
  else:
    trusted(driver, out, opt.expect)
    with TemporaryDirectory(dir=out.parent) as tmp:
      result = build(driver, src, Path(tmp) / "new")
    check(result["content"] == opt.expect, "Cold reconstruction mismatch")
    trusted(driver, out, opt.expect)
  print(json.dumps(result, sort_keys=True, allow_nan=False))
  if result["admission"].get("error"):
    return 2
  return 0 if result["classes"] else 3
