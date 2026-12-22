"""混合原件目录的统一入口。评估范围和研究判定均由冻结的专业工具给出。"""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import freeze, LANES, child, check, fingerprint, file_sha, load, write  # noqa:E402
import derive  # noqa:E402
import aggregate  # noqa:E402
from material import separate  # noqa:E402
from harbor_pack import inventory  # noqa:E402

STATES = {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}
FORMAT = "texsys.portfolio.run/1"


def elapsed(t):
  return round((perf_counter() - t) * 1000, 4)


def fingerprint_tree(run):
  index = inventory(run)
  # These timing files and their local checksums vary. The external receipt
  # still protects the entire tree. Only the replay checksum omits them.
  transient = set()
  for route, (_, _, _, api) in LANES.items():
    base = "work/" + route + "/"
    prefixes = ["original/", "review/"] if api == "notice" else ["", "batch/"] if api in {"raw", "grouped"} else [""]
    for prefix in prefixes:
      for member in ("receipt.json", "timings.json" if api == "declaration" else "timing.json"):
        transient.add(base + prefix + member)
  child = fingerprint(index)
  stable = fingerprint({k: v for k, v in index.items() if k not in transient})
  return dict(semantic=stable, all_files=child, entries=len(index))


def trusted(out, expected, policy=None):
  check(
    out.is_dir()
    and not out.is_symlink()
    and {x.name for x in out.iterdir()} == {"receipt.json", "metrics.json", "run"},
    "Unexpected run layout",
  )
  p = out / "receipt.json"
  check(expected and file_sha(p) == expected, "A matching external receipt hash is required")
  info = load(p)
  run = out / "run"
  frozen = policy or freeze()
  check(
    info["format"] == FORMAT
    and info["engine"] == fingerprint(frozen)
    and info["metrics"] == file_sha(out / "metrics.json")
    and info["tree"] == fingerprint_tree(run)
    and load(run / "engine.json") == frozen,
    "Worker, timing, sources or package changed",
  )
  check(info["product_release"] is False and file_sha(p) == expected, "Invalid scope")
  return run


def stable_route(info, name):
  return dict(
    signature=info["views"][name]["signature"],
    materials=fingerprint(
      {k: [v["inputs"], v["projection"].get(name)] for k, v in info["groups"].items() if name in v["lanes"]}
    ),
  )


def execute(raw, dest, policy, prior, workers):
  views, metrics = derive.prepare(raw, dest / "stage")
  run = dest / "package/run"
  out = run / "work"
  out.mkdir(parents=True)
  write(run / "engine.json", policy)
  write(run / "plan.json", views)
  previous = load(prior / "proofs.json") if prior else {}
  old_views = aggregate.read(prior / "plan.json") if prior else {}
  old_result = aggregate.read(prior / "report.json") if prior else {}

  def submit(name):
    t = perf_counter()
    here = out / name
    before = previous.get(name)
    cfg = dict(action="build", src=str(dest / "stage" / name), out=str(here), lock=policy["engines"][name])
    mode = "cold"
    if before and not old_result["routes"][name]["admission"].get("error"):
      other = prior / "work" / name
      if stable_route(views, name) == stable_route(old_views, name):
        shutil.copytree(other, here)
        return name, before, dict(ms=elapsed(t), mode="unchanged")
      if name not in {"inventory", "notice"}:
        mode = "incremental"
        cfg["reuse"] = dict(folder=str(other), record=before)
    proof = child(name, cfg)
    check(proof.get("content") and type(proof["classes"]) is int, "Missing compiler receipt")
    return name, proof, dict(ms=elapsed(t), mode=mode)

  expected = sorted(views["views"])
  # The board bridge can take longer than all other jobs. Start it early without
  # changing either the task order or the workers' software bounds.
  order = sorted(expected, key=lambda k: (k != "declaration", k))
  begin = perf_counter()
  with ThreadPoolExecutor(workers) as pool:
    outputs = list(pool.map(submit, order))
  metrics.update(worker_wall_ms=elapsed(begin), workers=workers, lanes={n: clock for n, _, clock in outputs})
  proofs = {n: p for n, p, _ in outputs}
  write(run / "proofs.json", proofs)
  derive.verify_view(dest / "stage", views)
  begin = perf_counter()
  result = aggregate.collect(dest / "stage", out, views, proofs)
  write(run / "report.json", result)
  metrics["index_ms"] = elapsed(begin)
  derive.validate_source(raw, views)
  return result["summary"], metrics


def build(raw, out, engine=None, reuse=None, workers=4):
  check(1 <= workers <= 6, "Choose 1 to 6 workers")
  separate(raw, out)
  check(not out.exists() and not out.is_symlink(), "Choose a new result directory")
  begin = perf_counter()
  policy = freeze()
  check(not engine or fingerprint(policy) == engine, "Engine changed")
  prior = None
  if reuse:
    separate(raw, reuse[0])
    separate(out, reuse[0])
    prior = trusted(*reuse, policy)
  out.parent.mkdir(exist_ok=True, parents=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    fresh = Path(tmp)
    summary, metrics = execute(raw, fresh, policy, prior, workers)
    package = fresh / "package"
    if prior:
      trusted(*reuse, policy)
    check(policy == freeze(), "Compiler changed during build")
    tree = fingerprint_tree(package / "run")
    metrics.update(total_ms=elapsed(begin), parent=reuse[1] if prior else None, human_seconds=None)
    write(package / "metrics.json", metrics)
    metadata = dict(
      format=FORMAT,
      tree=tree,
      metrics=file_sha(package / "metrics.json"),
      engine=fingerprint(policy),
      product_release=False,
    )
    write(package / "receipt.json", metadata)
    seal = file_sha(package / "receipt.json")
    check(not out.exists() and not out.is_symlink(), "Refusing to replace another run")
    package.rename(out)
  return dict(
    engine=fingerprint(policy),
    receipt=seal,
    content=tree["semantic"],
    summary=summary,
    elapsed_ms=metrics["total_ms"],
    modes={n: v["mode"] for n, v in metrics["lanes"].items()},
    product_release=False,
  )


def verify(raw, out, expected, workers):
  separate(raw, out)
  run = trusted(out, expected)
  initial = load(out / "receipt.json")
  derive.validate_source(raw, aggregate.read(run / "plan.json"))
  with TemporaryDirectory(dir=out.parent) as folder:
    repeated = build(raw, Path(folder) / "cold", initial["engine"], workers=workers)
    check(repeated["content"] == initial["tree"]["semantic"], "Cold replay differs from sealed run")
  trusted(out, expected)
  derive.validate_source(raw, aggregate.read(run / "plan.json"))
  return dict(repeated, receipt=expected, replay="identical")


def evaluate(raw, out, expected, submissions):
  separate(raw, out)
  policy = freeze()
  run = trusted(out, expected, policy)
  report = aggregate.read(run / "report.json")
  plan = aggregate.read(run / "plan.json")
  proofs = load(run / "proofs.json")
  check(submissions and len(submissions) <= 4096, "Submission limit")
  routes = set()
  for task, _ in submissions:
    check(task in report["tasks"], "No such issued task")
    routes.add(report["tasks"][task]["route"])
  results = []
  with TemporaryDirectory() as tmp:
    base = Path(tmp) / "stage"
    derive.validate_source(raw, plan)
    views, _ = derive.prepare(raw, base, only=routes)
    check(
      views["manifest"] == plan["manifest"] and all(stable_route(views, n) == stable_route(plan, n) for n in routes),
      "Changed material assignment",
    )
    for task, design in submissions:
      job = report["tasks"][task]
      route = job["route"]
      answer = child(
        route,
        dict(
          action="score",
          lock=policy["engines"][route],
          src=str(base / route),
          out=str(run / "work" / route),
          receipt=proofs[route],
          task=job["task"],
          design=str(design.absolute()),
        ),
      )
      hard = answer.get("decision", answer)
      check(
        hard["status"] in STATES
        and hard["status"] == answer["status"]
        and hard["contract"] == job["contract"]
        and hard["product_release"] is False,
        "Unbound adjudication",
      )
      check(
        hard["reward"] == int(hard["status"] == "pass") and (hard["status"] == "pass" or hard.get("quality") is None),
        "Quality cannot override hard checks",
      )
      results.append(
        dict(
          status=hard["status"],
          receipt=expected,
          origin=proofs[route]["content"],
          task=task,
          contract=job["contract"],
          result=answer,
          product_release=False,
        )
      )
    derive.verify_view(base, views)
  trusted(out, expected)
  derive.validate_source(raw, plan)
  return results


def main():
  parser = ArgumentParser(description=__doc__)
  sub = parser.add_subparsers(dest="action", required=True)
  sub.add_parser("freeze")
  for name in ("build", "score", "verify"):
    p = sub.add_parser(name)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--expect", required=name != "build", help="外部保留的 receipt 摘要")
    if name == "build":
      p.add_argument("--engine")
      p.add_argument("--reuse", type=Path)
    if name in {"build", "verify"}:
      p.add_argument("--workers", type=int, choices=range(1, 7), default=4)
    if name == "score":
      p.add_argument("task", help="使用报告中的完整任务键")
      p.add_argument("submission", type=Path)
  a = parser.parse_args()
  try:
    if a.action == "freeze":
      result = dict(engine=fingerprint(freeze()))
    else:
      source, out = a.source.absolute(), a.out.absolute()
      if a.action == "build":
        if bool(a.reuse) != bool(a.expect):
          parser.error("增量重算必须指定旧版目录及摘要")
        result = build(source, out, a.engine, (a.reuse.absolute(), a.expect) if a.reuse else None, a.workers)
      elif a.action == "verify":
        result = verify(source, out, a.expect, a.workers)
      else:
        result = evaluate(source, out, a.expect, [(a.task, a.submission)])[0]
  except (RuntimeError, ValueError, TypeError, KeyError, OverflowError, OSError) as err:
    print(
      json.dumps(dict(status="error", issue=f"{type(err).__name__} {err}", product_release=False), ensure_ascii=False)
    )
    return 2
  print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
  if a.action == "score":
    return STATES[result["status"]]
  if a.action == "freeze":
    return 0
  counts = result["summary"]["admission"]
  return 2 if counts.get("error") else 1 if counts.get("fail") else 0 if result["summary"]["classes"] else 3


if __name__ == "__main__":
  raise SystemExit(main())
