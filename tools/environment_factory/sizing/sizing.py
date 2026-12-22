"""Compile a folder of unannotated project notices into traceable, independently scorable tasks."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from binding import dossier, fingerprint, HOME, ROOT, file_sha  # noqa: E402
from intake import write  # noqa: E402
from material import discover, separate, regular  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from texsys.environments.contracts import Outside, require  # noqa: E402
from texsys.status import status_exit_code  # noqa: E402
from questions import public  # noqa: E402
from controls import witnesses, pack_controls, Conflict  # noqa: E402
from shipping import emit  # noqa: E402
import assessment  # noqa: E402
import brief  # noqa: E402
import datasheet  # noqa: E402

pipeline = dossier.pipeline
ms = pipeline.milliseconds
VERSION = "texsys.capacity.generator/1"
CHOICES = tomllib.loads((HOME / "conditions.toml").read_text())


def freeze():
  names = "binding.py sizing.py assessment.py grade.py criteria.py linear.py optimizer.py comparison.py controls.py brief.py datasheet.py shipping.py conditions.toml".split()
  return dict(
    format=VERSION,
    dependencies=dossier.freeze(),
    code={str((HOME / key).relative_to(ROOT)): file_sha(HOME / key) for key in names},
  )


def source_state(src, sheet, revision):
  units, info = discover(src)
  standard = None
  if sheet:
    separate(src, sheet)
    standard = datasheet.ingest(regular(sheet), revision)
  elif revision:
    raise ValueError("No catalogue supplied")
  return units, dict(inputs=info, catalog=standard)


def attempt(unit, folder, key, claim, standard, seal):
  facts = {**claim["observed"]}
  trace = dict(document=unit.source.seal, observations=claim["evidence"])
  if key == "recovery":
    require(standard is not None, "no_pinned_catalog")
    facts.update(equipment=standard["entries"])
    trace.update(sheet=standard["source"], anchors=standard["trace"])
  study = dict(field="capacity", family=key, observed=facts, study=CHOICES[key])
  source = dict(
    origin="urn:" + unit.source.seal,
    seal=unit.source.seal,
    extractor=seal,
    facts=fingerprint(facts),
    evidence=fingerprint(trace),
  )
  profile = assessment.bind(study, source)
  schedule = assessment.current(profile)
  write(folder / "trace.json", trace)
  write(folder / "contract.json", profile)
  write(folder / "program.json", schedule.schema())
  start = perf_counter()
  answer = witnesses(study)
  timer = dict(solve_ms=ms(start))
  write(folder / "basis.json", answer)
  if answer["status"] != "pass":
    return dict(status="indeterminate", reason=answer["basis"], solver=answer["status"]), timer
  start = perf_counter()
  first = dict(plan=schedule.partition([0] * len(schedule.maximum)))
  record = public(profile, first, "Capacity study " + unit.key, unit.key)
  cases, adverse = pack_controls(profile, answer, first)
  name = unit.key.lower() + "-" + key
  write(folder / "tests.json", adverse)
  job = [name, profile, record, dict(plan=answer["plan"]), cases]
  write(folder / "job.json", job)
  timer["check_ms"] = ms(start)
  outcome = dict(
    status="pass",
    name=name,
    contract=profile["digest"],
    equivalence=answer["proof"]["key"],
    lower=answer["proof"]["lower"],
    value=answer["value"],
    other=answer["other_value"],
    controls=adverse["counts"],
    solver="pass",
  )
  return outcome, timer


def one(unit, folder, standard, engine):
  start = perf_counter()
  record = dict(source=unit.signature, claims={}, tasks={})
  try:
    require(not unit.log, "unexpected_observation")
    data = brief.read(unit.source.read())
    if data["source"] != unit.source.seal:
      raise ValueError("Changed material")
    write(folder / "claims.json", data)
  except Outside as exc:
    return dict(record, read="indeterminate", admission="indeterminate", reason=str(exc)), dict(read_ms=ms(start))
  cost = dict(read_ms=ms(start))
  record["read"] = "pass"
  for key, v in sorted(data["claims"].items()):
    if v["status"] != "pass":
      record["claims"][key] = v
      continue
    record["claims"][key] = dict(status="pass", identity=fingerprint(v))
    try:
      result, timing = attempt(unit, folder / key, key, v, standard, engine)
      cost[key] = timing
    except Outside as exc:
      result = dict(status="indeterminate", reason=str(exc))
    except Conflict as exc:
      result = dict(status="error", reason=str(exc))
    record["tasks"][key] = result
  statuses = {x["status"] for x in record["tasks"].values()}
  record["admission"] = "error" if "error" in statuses else "pass" if "pass" in statuses else "indeterminate"
  return record, cost


def trusted(out, pin, conditions):
  root = out / "release"
  if not pin or out.is_symlink() or pin != pipeline.identity(root):
    raise ValueError("Wrong or stale exported files")
  data = load(out / "receipt.json")
  if (
    data["content"] != pin
    or data["timing"] != file_sha(out / "timing.json")
    or load(root / "engine.json") != freeze()
    or load(root / "inputs.json")["catalog"] != conditions
  ):
    raise ValueError("Unpinned compiler, clock or equipment")
  return root


def build(src, out, *, sheet=None, revision=None, expected=None, prior=None):
  start = perf_counter()
  separate(src, out)
  if sheet:
    separate(sheet, out)
  pipeline.valid_out(out)
  version = freeze()
  engine = fingerprint(version)
  if expected and expected != engine:
    raise ValueError("Compiler drift")
  units, index = source_state(src, sheet, revision)
  standard = index["catalog"]
  old = None
  if prior:
    separate(src, prior[0])
    separate(out, prior[0])
    old = trusted(*prior, standard)
  times = dict(inventory_ms=ms(start), entries={})
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "artifact"
    root = stage / "release"
    write(root / "engine.json", version)
    write(root / "inputs.json", index)
    subjects = {}
    representatives = {}
    tasks = {}
    jobs = []
    signature = fingerprint(dict(engine=engine, catalog=standard))
    for key, unit in sorted(units.items()):
      t = perf_counter()
      folder = root / "parts" / key
      previous = old / "parts" / key if old else None
      reused = bool(previous and previous.is_dir())
      if reused:
        shutil.copytree(previous, folder)
        record = load(folder / "result.json")
        costs = {}
      else:
        record, costs = one(unit, folder, standard, signature)
        write(folder / "result.json", record)
      if record["source"] != unit.signature:
        raise ValueError("Wrong dossier")
      subjects[key] = record
      times["entries"][key] = dict(**costs, reused=reused, total_ms=ms(t))
      if record["admission"] != "pass":
        continue
      for family, model in record["tasks"].items():
        if model["status"] != "pass":
          continue
        job = load(folder / family / "job.json")
        name, profile, material, ref, cases = job
        assessment.current(profile)
        if (
          name != model["name"]
          or profile["digest"] != model["contract"]
          or profile["source"]["extractor"] != signature
          or material["contract"] != profile["digest"]
          or name in tasks
          or material["code"] != unit.key
        ):
          raise ValueError("Undeclared exercise")
        rep = representatives.setdefault((family, model["equivalence"]), name)
        tasks[name] = dict(
          subject=key, family=family, contract=model["contract"], representative=rep, identity=model["equivalence"]
        )
        if rep == name:
          jobs.append(job)
    plan = dict(format=VERSION, configuration=signature, subjects=subjects, tasks=tasks)
    write(root / "catalog.json", plan)
    now = perf_counter()
    n, cached = emit(root / "harbor/primary", jobs, fingerprint(plan), old / "harbor/primary" if old else None)
    if n != len(representatives):
      raise ValueError("Packaging failure")
    times["export_ms"] = ms(now)
    summary = dict(
      format=VERSION,
      engine=engine,
      files=index["inputs"]["files"],
      documents=index["inputs"]["documents"],
      distinct=len(units),
      read=sum(v["read"] == "pass" for v in subjects.values()),
      facts=sum(any(x["status"] == "pass" for x in v["claims"].values()) for v in subjects.values()),
      eligible=sum(v["admission"] == "pass" for v in subjects.values()),
      admission=dict(Counter(v["admission"] for v in subjects.values())),
      variants=len(tasks),
      classes=n,
      families=dict(Counter(v["family"] for v in tasks.values())),
      product_releases=0,
    )
    write(root / "summary.json", summary)
    if freeze() != version or source_state(src, sheet, revision)[1] != index:
      raise ValueError("Changed inputs during compile")
    if prior:
      trusted(*prior, standard)
    stamp = pipeline.identity(root)
    times.update(total_ms=ms(start), reused=sum(t["reused"] for t in times["entries"].values()), cached=cached)
    write(stage / "timing.json", times)
    write(stage / "receipt.json", dict(content=stamp, timing=file_sha(stage / "timing.json")))
    pipeline.valid_out(out)
    stage.rename(out)
  return dict(**summary, content=stamp, total_ms=times["total_ms"], reused=times["reused"], cached=cached)


def checked(src, out, pin, sheet, revision):
  separate(src, out)
  _, state = source_state(src, sheet, revision)
  root = trusted(out, pin, state["catalog"])
  if load(root / "inputs.json") != state:
    raise ValueError("Inputs changed, rebuild required")
  return root


def main():
  p = ArgumentParser(description=__doc__)
  sub = p.add_subparsers(dest="mode", required=True)
  sub.add_parser("freeze")
  for mode in ("build", "verify", "score"):
    q = sub.add_parser(mode)
    q.add_argument("source", type=Path)
    q.add_argument("destination", type=Path)
    q.add_argument("--catalog", type=Path)
    q.add_argument("--catalog-pin")
    q.add_argument("--pin", required=mode != "build")
    if mode == "build":
      q.add_argument("--previous", type=Path)
      q.add_argument("--previous-pin")
    if mode == "score":
      q.add_argument("task")
      q.add_argument("candidate", type=Path)
  a = p.parse_args()
  if a.mode == "freeze":
    print(json.dumps(dict(version=freeze(), engine=fingerprint(freeze())), sort_keys=True))
    return 0
  s, o = a.source.absolute(), a.destination.absolute()
  sheet = a.catalog.absolute() if a.catalog else None
  kw = dict(sheet=sheet, revision=a.catalog_pin)
  if a.mode == "build":
    if bool(a.previous) != bool(a.previous_pin):
      p.error("Use both --previous and --previous-pin")
    result = build(s, o, expected=a.pin, prior=(a.previous.absolute(), a.previous_pin) if a.previous else None, **kw)
  else:
    root = checked(s, o, a.pin, **kw)
    if a.mode == "verify":
      with TemporaryDirectory(dir=o.parent) as tmp:
        result = build(s, Path(tmp) / "fresh", **kw)
      if result["content"] != a.pin:
        raise ValueError("Clean build drift")
    else:
      entry = load(root / "catalog.json")["tasks"].get(a.task)
      if not entry:
        raise ValueError("Unknown task")
      contract = load(root / "parts" / entry["subject"] / entry["family"] / "contract.json")
      result = assessment.from_file(contract, a.candidate)
    checked(s, o, a.pin, **kw)
  print(json.dumps(result, ensure_ascii=False, sort_keys=True))
  if a.mode == "score":
    return status_exit_code(result["status"])
  return int(bool(result["admission"].get("error")))


if __name__ == "__main__":
  raise SystemExit(main())
