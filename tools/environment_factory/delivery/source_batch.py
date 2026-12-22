"""Content-addressed, file-only projection from arbitrary raw collections into the shared design batch runner.

The raw source is always required to score. A normalized projection is never accepted
as an independently attested source. Unsupported material stays in the intake ledger.
"""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from texsys.environments.contracts import Outside
from texsys.strict_json import load
from texsys.status import status_exit_code
from intake import write, file_sha
from material import separate, discover
from pipeline import identity, fingerprint, valid_out, milliseconds
import batches
import partition

FORMAT = "texsys.source.collection/1"
check = batches.check


def freeze(driver):
  return dict(
    format=FORMAT,
    collection=file_sha(Path(__file__)),
    inventory=file_sha(Path(partition.__file__)),
    domain=batches.freeze(driver),
  )


def key(path):
  return "S" + fingerprint(path)[7:31]


def projection(driver, folder, relative, meta, target, engine):
  source = folder / relative
  observations = []
  result = dict(**meta, objects=[], admission="indeterminate")
  try:
    audit, objects = driver.extract(source, meta)
    check(len(objects) <= 256 and type(audit) is dict, "Unbounded raw expansion")
    unique = set()
    for ref, body in objects:
      check(type(ref) is str and ref and ref not in unique, "Ill-defined source role")
      unique.add(ref)
      output = dict(
        format=FORMAT, source=meta["seal"], member=ref, dependency=fingerprint(audit), engine=engine, body=body
      )
      token = key(relative + "\x1f" + ref)
      observations.append((token, output))
    result["audit"] = audit
    if not objects:
      result["blocker"] = audit.get("blocker", "no_usable_basis")
    else:
      result["admission"] = "pass"
  except Outside as exc:
    result["blocker"] = str(exc)[:150]
  except Exception as exc:
    result.update(admission="error", blocker=type(exc).__name__ + ":" + str(exc)[:140])
  if result["admission"] == "pass":
    for token, output in observations:
      dest = target / "data" / token
      write(dest, output)
      result["objects"].append(dict(file=token, seal=file_sha(dest), member=output["member"]))
  write(target / "sources" / (key(relative) + ".json"), result)
  return result


def populate(driver, src, index, out, engine, old):
  prior = load(old / "index.json")["entries"] if old else {}
  costs = {}
  kept = 0
  compiled = 0
  rows = {}
  for relative, raw in index["entries"].items():
    start = perf_counter()
    src_key = key(relative) + ".json"
    recipe = None
    if prior.get(relative) == raw:
      cached = load(old / "sources" / src_key)
      if cached["admission"] != "error":
        recipe = cached
    reused = recipe is not None
    if reused:
      for item in recipe["objects"]:
        f = out / "data" / item["file"]
        f.parent.mkdir(exist_ok=True, parents=True)
        check(f.parent == out / "data" and not f.exists(), "Conflicting projection")
        shutil.copyfile(old / "data" / f.name, f)
        check(file_sha(f) == item["seal"], "Changed cached observation")
      write(out / "sources" / src_key, recipe)
      kept += 1
    else:
      recipe = projection(driver, src, relative, raw, out, engine)
    compiled += len(recipe["objects"])
    check(compiled <= 4096, "Projection count")
    rows[relative] = {k: v for k, v in recipe.items() if k != "audit"}
    costs[relative] = dict(ms=milliseconds(start), cached=reused)
  return rows, costs, kept


def summarize(rows, report, units):
  sources = {}
  for name, result in rows.items():
    linked = []
    for item in result["objects"]:
      rec = units[item["file"]]
      check(rec["seal"] == item["seal"], "Unbound normalized input")
      stage = report["subjects"][rec["subject"]]
      linked.append(
        dict(
          **item,
          subject=rec["subject"],
          admission=stage["admission"],
          stage=stage["stage"],
          blocker=stage.get("blocker"),
          task=stage.get("task"),
          form=stage.get("form"),
        )
      )
    if result["admission"] == "error" or any(row["admission"] == "error" for row in linked):
      verdict = "error"
    elif any(row["admission"] == "pass" for row in linked):
      verdict = "pass"
    else:
      verdict = "indeterminate"
    sources[name] = dict(
      raw=result["seal"],
      bytes=result["bytes"],
      admission=result["admission"],
      blocker=result.get("blocker"),
      status=verdict,
      objects=linked,
      product_release=False,
    )
  return dict(
    format=FORMAT,
    files=len(sources),
    sources=sources,
    admission=dict(Counter(row["admission"] for row in sources.values())),
    decisions=dict(Counter(row["status"] for row in sources.values())),
    blocked=dict(Counter(row["blocker"] for row in sources.values() if row["blocker"])),
    projections=len(units),
    tasks=len(report["tasks"]),
    classes=len({t["form"] for t in report["tasks"].values()}),
  )


def trusted(driver, folder, pin, source=None):
  check(pin and not folder.is_symlink(), "Expected an immutable collection")
  seal = load(folder / "receipt.json")
  body = seal["body"]
  root = folder / "projection"
  expected = {"projection", "receipt.json", "timing.json"}
  check(
    seal["format"] == FORMAT
    and pin == fingerprint(body) == seal["content"]
    and body["engine"] == fingerprint(freeze(driver))
    and body["projection"] == identity(root)
    and seal["timing"] == file_sha(folder / "timing.json"),
    "Origin, compiler, or projection drift",
  )
  if source:
    separate(folder, source)
    check(partition.inventory(source) == load(root / "index.json"), "Raw collection changed")
  if body["batch"]:
    expected.add("batch")
    child = batches.trusted(driver, folder / "batch", body["batch"])
    check(load(child / "inputs.json") == discover(root / "data")[1], "Candidate input drift")
  check({f.name for f in folder.iterdir()} == expected, "Unexpected collection content")
  return root


def build(driver, source, out, engine=None, reuse=None):
  t0 = perf_counter()
  separate(source, out)
  valid_out(out)
  setup = freeze(driver)
  version = fingerprint(setup)
  check(not engine or version == engine, "Wrong projection version")
  catalog = partition.inventory(source)
  scan = milliseconds(t0)
  old = None
  prior = None
  if reuse:
    separate(source, reuse[0])
    separate(out, reuse[0])
    old = trusted(driver, *reuse)
    prior = load(reuse[0] / "receipt.json")["body"]["batch"]
  with TemporaryDirectory(dir=out.parent) as temp:
    folder = Path(temp) / "new"
    root = folder / "projection"
    write(root / "engine.json", setup)
    write(root / "index.json", catalog)
    rows, times, kept = populate(driver, source, catalog, root, version, old)
    child = None
    if (root / "data").exists():
      batch = folder / "batch"
      child = batches.build(
        driver, root / "data", batch, fingerprint(setup["domain"]), (reuse[0] / "batch", prior) if prior else None
      )["content"]
      result = batch / "release"
      summary = summarize(
        rows, load(result / "report.json", max_bytes=batches.REPORT_LIMIT), load(result / "inputs.json")["entries"]
      )
    else:
      summary = summarize(rows, dict(tasks={}), {})
    write(root / "report.json", summary)
    if reuse:
      trusted(driver, *reuse)
    check(
      freeze(driver) == setup and partition.inventory(source) == catalog,
      "Source or compiler changed during compilation",
    )
    body = dict(engine=version, projection=identity(root), batch=child)
    pin = fingerprint(body)
    total = milliseconds(t0)
    write(folder / "timing.json", dict(scan_ms=scan, total_ms=total, sources=times, reused=kept))
    write(folder / "receipt.json", dict(format=FORMAT, body=body, content=pin, timing=file_sha(folder / "timing.json")))
    folder.rename(out)
  return dict(
    content=pin, engine=version, cached=kept, total_ms=total, **{k: v for k, v in summary.items() if k != "sources"}
  )


def score(driver, source, out, pin, task, design):
  root = trusted(driver, out, pin, source)
  body = load(out / "receipt.json")["body"]
  check(body["batch"], "No compiled observations")
  result = batches.score(driver, root / "data", out / "batch", body["batch"], task, design)
  trusted(driver, out, pin, source)
  return dict(result, source_receipt=pin)


def cli(driver):
  p = ArgumentParser(description=driver.__doc__)
  sub = p.add_subparsers(dest="op", required=True)
  sub.add_parser("freeze")
  for name in ("build", "verify", "score"):
    arg = sub.add_parser(name)
    arg.add_argument("source", type=Path)
    arg.add_argument("out", type=Path)
    arg.add_argument("--expect", required=name != "build")
    if name == "build":
      arg.add_argument("--engine")
      arg.add_argument("--reuse", type=Path)
    if name == "score":
      arg.add_argument("task")
      arg.add_argument("design", type=Path)
  a = p.parse_args()
  if a.op == "freeze":
    print(fingerprint(freeze(driver)))
    return 0
  src, out = a.source.absolute(), a.out.absolute()
  if a.op == "score":
    result = score(driver, src, out, a.expect, a.task, a.design)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return status_exit_code(result["status"])
  if a.op == "build":
    if bool(a.reuse) != bool(a.expect):
      p.error("Specify both --reuse and --expect")
    info = build(driver, src, out, a.engine, (a.reuse.absolute(), a.expect) if a.reuse else None)
  else:
    trusted(driver, out, a.expect, src)
    with TemporaryDirectory(dir=out.parent) as tmp:
      info = build(driver, src, Path(tmp) / "repeated")
    check(info["content"] == a.expect, "Failed to reproduce")
    trusted(driver, out, a.expect, src)
  print(json.dumps(info, sort_keys=True, allow_nan=False))
  if info["decisions"].get("error"):
    return 2
  return 0 if info["classes"] else 3
