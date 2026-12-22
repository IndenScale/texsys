"""Build scoped, verifiable engineering tasks directly from unlabelled original files."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
from file_policy import MODELS, ROUTES, check, read, freeze, file_sha, fingerprint, dump, factory, traced, cluster  # noqa:E402
import observation_bank as bank  # noqa:E402
import projections  # noqa:E402
import release_index  # noqa:E402


def elapsed(start):
  return round(monotonic() - start, 6)


def check_directory(out):
  check(
    out.is_dir()
    and not out.is_symlink()
    and {p.name for p in out.iterdir()} == {"receipt.json", "timing.json", "run"}
    and all(
      not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1 for p in (out / "receipt.json", out / "timing.json")
    ),
    "Unexpected release layout",
  )


def content(root, model, index):
  return fingerprint(
    dict(
      policy=file_sha(root / "engine.json"),
      population=file_sha(root / "plan.json"),
      portfolio=model["tree"]["semantic"],
      report=fingerprint(index),
      observations={
        role: {k: r["file"] for k, r in d.items()} for role, d in read(root / "bank/index.json")["entries"].items()
      },
      scopes={n: file_sha(root / "scoped" / n / "record.json") for n in MODELS},
    )
  )


def trusted(out, pin, policy, raw=None):
  check_directory(out)
  root = out / "run"
  check(pin and file_sha(out / "receipt.json") == pin, "Missing external run receipt")
  record = read(out / "receipt.json")
  check(
    record["format"] == policy["format"]
    and record["engine"] == fingerprint(policy)
    and record["timing"] == file_sha(out / "timing.json")
    and record["product_release"] is False
    and fingerprint(factory.inventory(root)) == record["tree"],
    "Unexpected execution, package or method",
  )
  plan = read(root / "plan.json")
  index = read(root / "index.json")
  check(
    fingerprint(read(root / "engine.json")) == record["engine"]
    and record["portfolio"] == file_sha(root / "portfolio/receipt.json")
    and record["bank"] == file_sha(root / "bank/index.json")
    and not index["product_release"]
    and record["content"] == content(root, read(root / "portfolio/receipt.json"), index),
    "Invalid release content",
  )
  if raw is not None:
    factory.separate(raw, out)
    check(bank.plan(raw)[0] == plan, "Input or companion drift")
  check(file_sha(out / "receipt.json") == pin, "Receipt changed")
  return root, record, index


def base(raw, dest, policy, old, baseline, workers):
  start = monotonic()
  if baseline:
    folder, token = baseline
    factory.trusted(folder, token)
    shutil.copytree(folder, dest)
    mode = "snapshot"
  else:
    reuse = None if old is None else (old[0] / "portfolio", old[1]["portfolio"])
    run = factory.build(raw, dest, policy["portfolio"], reuse, workers=workers)
    token = run["receipt"]
    mode = "incremental" if old else "cold"
  root = factory.trusted(dest, token)
  factory.derive.validate_source(raw, factory.aggregate.read(root / "plan.json"))
  return token, dict(mode=mode, seconds=elapsed(start), prior_run_ms=read(dest / "metrics.json")["total_ms"])


def build(raw, out, *, engine=None, previous=None, baseline=None, cache=None, workers=2):
  start = monotonic()
  check(1 <= workers <= ROUTES["limits"]["workers"], "Unsupported concurrency")
  check(not out.exists() and not out.is_symlink(), "Choose a new output directory")
  factory.separate(raw, out)
  for opt in (previous, baseline, cache):
    if opt:
      factory.separate(raw, opt[0])
      factory.separate(out, opt[0])
  check(not previous or not (baseline or cache), "Supply either an earlier run or separate authenticated observations")
  policy = freeze()
  method = fingerprint(policy)
  check(not engine or engine == method, "Compiler changed")
  old = trusted(*previous, policy) if previous else None
  prior = (old[0] / "bank", old[1]["bank"]) if old else cache
  plan, work = bank.plan(raw)
  timing = dict(prepare=elapsed(start), workers=workers, parent=previous[1] if previous else None, human_seconds=None)
  out.parent.mkdir(exist_ok=True, parents=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "package"
    root = stage / "run"
    dump(root / "engine.json", policy)
    dump(root / "plan.json", plan)
    token, timing["base"] = base(raw, root / "portfolio", policy, old, baseline, workers)
    observed = bank.observations(work, root / "bank", policy, workers, [fingerprint(plan)], prior)
    timing["read"] = dict(
      seconds=observed["elapsed"],
      counts=observed["counts"],
      reused=sum(r["reused"] for rows in observed["entries"].values() for r in rows.values()),
      requests=len(work),
      prior=prior[1] if prior else None,
    )
    t = monotonic()
    items, links, details = projections.assemble(plan, root / "bank", observed, policy)
    timing["project"] = elapsed(t)
    dump(root / "evidence.json", details)
    records, joined, timing["scopes"] = release_index.release(
      root / "scoped", items, links, policy, old[0] / "scoped" if old else None
    )
    dump(root / "joint.json", joined)
    index = release_index.index(root, plan, details, records, links, joined)
    dump(root / "index.json", index)
    if previous:
      trusted(*previous, policy)
    check(bank.plan(raw)[0] == plan and fingerprint(freeze()) == method, "Inputs or compiler changed")
    semantic = content(root, read(root / "portfolio/receipt.json"), index)
    tree = fingerprint(factory.inventory(root))
    timing.update(elapsed=elapsed(start))
    measured = dump(stage / "timing.json", timing)
    receipt = dump(
      stage / "receipt.json",
      dict(
        format=policy["format"],
        engine=method,
        portfolio=token,
        bank=observed["receipt"],
        content=semantic,
        tree=tree,
        timing=measured,
        product_release=False,
      ),
    )
    trusted(stage, receipt, policy, raw)
    check(not out.exists() and not out.is_symlink(), "Occupied destination")
    stage.rename(out)
  return dict(
    engine=method,
    receipt=receipt,
    content=semantic,
    summary=index["summary"],
    elapsed=elapsed(start),
    product_release=False,
  )


def verify(raw, out, expected, workers=2, rebuild=False):
  policy = freeze()
  root, record, index = trusted(out, expected, policy, raw)
  mode = "bound"
  if rebuild:
    with TemporaryDirectory(dir=out.parent) as t:
      test = build(raw, Path(t) / "fresh", engine=record["engine"], workers=workers)
      check(test["content"] == record["content"], "Clean reproduction differs")
    trusted(out, expected, policy, raw)
    mode = "cold"
  return dict(
    summary=index["summary"], receipt=expected, content=record["content"], verification=mode, product_release=False
  )


def reopen(home, scope, policy):
  stamp = read(home / "record.json")
  blobs = {key: (home / "materials" / fingerprint(key)[7:39]).read_bytes() for key in stamp["entries"]}
  g = cluster.Group(MODELS[scope], blobs, home, policy["engines"][scope])
  g.restored(stamp)
  return g, stamp["release"]


def score(raw, out, expected, task, design):
  policy = freeze()
  root, record, index = trusted(out, expected, policy, raw)
  check(task in index["tasks"], "Task absent from release")
  job = index["tasks"][task]
  scope = job["scope"]
  if scope == "base":
    result = factory.evaluate(raw, root / "portfolio", record["portfolio"], [(job["task"], design)])[0]["result"]
  else:
    g, pin = reopen(root / "scoped" / scope, scope, policy)
    result = traced.lib.batches.score(g.driver, g.src, g.result, pin, job["task"], design)
  hard = result.get("decision", result)
  check(
    result["status"] == hard["status"]
    and hard["status"] in factory.STATES
    and hard["contract"] == job["contract"]
    and hard["product_release"] is False
    and hard["reward"] == int(hard["status"] == "pass")
    and (hard["status"] == "pass" or hard.get("quality") is None),
    "Unbound adjudication",
  )
  trusted(out, expected, freeze(), raw)
  return dict(
    task=task, receipt=expected, contract=job["contract"], status=result["status"], result=result, product_release=False
  )


def main():
  a = ArgumentParser(description=__doc__)
  sub = a.add_subparsers(dest="cmd", required=True)
  sub.add_parser("freeze")
  for n in ("build", "verify", "score"):
    p = sub.add_parser(n)
    p.add_argument("raw", type=Path)
    p.add_argument("out", type=Path)
    if n != "score":
      p.add_argument("--workers", type=int, choices=range(1, ROUTES["limits"]["workers"] + 1), default=2)
    if n != "build":
      p.add_argument("--expect", required=True)
    if n == "build":
      p.add_argument("--engine")
      for flag in ("previous", "baseline", "cache"):
        p.add_argument("--" + flag, nargs=2, metavar=("FOLDER", "RECEIPT"))
    elif n == "score":
      p.add_argument("task")
      p.add_argument("design", type=Path)
    else:
      p.add_argument("--rebuild", action="store_true")
  args = a.parse_args()
  if args.cmd == "freeze":
    policy = freeze()
    result = dict(engine=fingerprint(policy), reader=bank.method(policy), portfolio=policy["portfolio"])
  elif args.cmd == "build":

    def pair(v):
      return (Path(v[0]), v[1]) if v else None

    result = build(
      args.raw,
      args.out,
      engine=args.engine,
      previous=pair(args.previous),
      baseline=pair(args.baseline),
      cache=pair(args.cache),
      workers=args.workers,
    )
  elif args.cmd == "verify":
    result = verify(args.raw, args.out, args.expect, args.workers, args.rebuild)
  else:
    result = score(args.raw, args.out, args.expect, args.task, args.design)
  print(json.dumps(result, sort_keys=True, ensure_ascii=False))
  if args.cmd == "score":
    raise SystemExit(factory.STATES[result["status"]])


if __name__ == "__main__":
  main()
