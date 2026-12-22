"""Compile and score only the engineering questions explicitly requested from a mixed directory."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
import request_plan as planner  # noqa:E402
from request_plan import MODELS, ROUTES, full, bank, check, fingerprint, file_sha, read, dump, factory, freeze  # noqa:E402


def trusted(out, pin, policy, raw=None):
  full.check_directory(out)
  root = out / "run"
  proof = out / "receipt.json"
  check(pin and file_sha(proof) == pin, "Unrecognized target receipt")
  record = read(proof)
  check(
    record["format"] == "texsys.question.release/1"
    and not record["product_release"]
    and record["engine"] == fingerprint(policy)
    and record["timing"] == file_sha(out / "timing.json")
    and record["tree"] == fingerprint(factory.inventory(root)),
    "Changed release or target compiler",
  )
  obj = read(root / "index.json")
  plan = read(root / "plan.json")
  goals = obj["scope"]["selected"]
  check(
    not obj["product_release"]
    and not obj["portfolio_evaluated"]
    and obj["scope"] == planner.dependencies(goals)
    and plan["closure"] == obj["scope"]
    and obj["scoped"].keys() == set(obj["scope"]["order"])
    and record["goals"] == goals
    and record["content"] == fingerprint([policy, plan, obj])
    and record["bank"] == file_sha(root / "bank/index.json")
    and read(root / "engine.json") == policy
    and all(d["scope"] in goals for d in obj["tasks"].values()),
    "Unbound question scope",
  )
  if raw is not None:
    factory.separate(raw, out)
    check(planner.plan(raw, goals)[0] == plan, "Raw file or its association changed")
  check(file_sha(proof) == pin, "Receipt changed")
  return root, record, obj


def build(raw, out, targets, *, engine=None, previous=None, source=None, workers=2):
  start = monotonic()
  check(
    1 <= workers <= ROUTES["limits"]["workers"] and not out.exists() and not out.is_symlink(),
    "Invalid output or workers",
  )
  check(not (source and previous), "Use frozen controls or a previous build, not both")
  factory.separate(raw, out)
  for ref in (previous, source):
    if ref:
      factory.separate(raw, ref[0])
      factory.separate(out, ref[0])
  policy, base = freeze()
  key = fingerprint(policy)
  check(engine is None or engine == key, "Compiler identity mismatch")
  old = trusted(*previous, policy) if previous else None
  layout, jobs = planner.plan(raw, targets)
  metrics = dict(
    prepare=full.elapsed(start),
    workers=workers,
    requests=len(jobs),
    potential=layout["potential"],
    omitted=layout["omitted"],
    parent=previous[1] if previous else None,
    replay=source[1] if source else None,
    human_seconds=None,
  )
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "release"
    root = stage / "run"
    dump(root / "engine.json", policy)
    dump(root / "plan.json", layout)
    if source:
      obs = planner.replay(source, jobs, root / "bank", base, layout)
    else:
      prior = (old[0] / "bank", old[1]["bank"]) if old else None
      obs = bank.observations(jobs, root / "bank", base, workers, [fingerprint(layout)], prior)
    metrics["read"] = dict(
      seconds=obs["elapsed"],
      counts=obs["counts"],
      reused=sum(r["reused"] for v in obs["entries"].values() for r in v.values()),
    )
    records, scopes, notes, bonds, links, project = planner.release(root, layout, obs, base, old[0] if old else None)
    metrics.update(scopes=scopes, project=project)
    # Approval is local to the chosen goals. Public task names never include a support-only predecessor.
    obj = planner.index(root, layout, obs, records, notes, bonds, links)
    dump(root / "index.json", obj)
    dump(root / "bonds.json", bonds)
    if old:
      trusted(*previous, policy)
    if source:
      bank.trusted(*source, policy["reader"])
    check(
      planner.plan(raw, targets)[0] == layout and freeze() == (policy, base), "Material, policy or deployment drift"
    )
    content = fingerprint([policy, layout, obj])
    tree = fingerprint(factory.inventory(root))
    metrics.update(elapsed=full.elapsed(start))
    clock = dump(stage / "timing.json", metrics)
    record = dict(
      format="texsys.question.release/1",
      engine=key,
      content=content,
      bank=obs["receipt"],
      tree=tree,
      timing=clock,
      goals=obj["scope"]["selected"],
      product_release=False,
    )
    pin = dump(stage / "receipt.json", record)
    trusted(stage, pin, policy, raw)
    check(not out.exists() and not out.is_symlink(), "Output occupied")
    stage.rename(out)
  return dict(
    engine=key,
    receipt=pin,
    content=content,
    summary=obj["summary"],
    scope=obj["scope"],
    elapsed=full.elapsed(start),
    product_release=False,
  )


def verify(raw, out, expected, workers=2, rebuild=False):
  policy, base = freeze()
  root, info, obj = trusted(out, expected, policy, raw)
  check(bank.method(base) == policy["reader"], "Reader drift")
  bank.trusted(root / "bank", info["bank"], policy["reader"])
  for name in obj["scope"]["order"]:
    group, pin = full.reopen(root / "scoped" / name, name, base)
    check(pin == obj["scoped"][name]["release"] and group.engine == policy["engines"][name], "Stale dependency")
  if rebuild:
    with TemporaryDirectory(dir=out.parent) as tmp:
      result = build(raw, Path(tmp) / "new", info["goals"], engine=info["engine"], workers=workers)
      check(result["content"] == info["content"], "Cold regeneration differs")
  trusted(out, expected, freeze()[0], raw)
  return dict(
    receipt=expected,
    content=info["content"],
    summary=obj["summary"],
    scope=obj["scope"],
    verification="cold" if rebuild else "bound",
    product_release=False,
  )


def score(raw, out, expected, task, submission):
  policy, base = freeze()
  root, _, obj = trusted(out, expected, policy, raw)
  check(task in obj["tasks"], "No such issued goal")
  job = obj["tasks"][task]
  scope = job["scope"]
  check(scope in obj["scope"]["selected"], "Dependency may not be scored directly")
  g, pin = full.reopen(root / "scoped" / scope, scope, base)
  check(pin == obj["scoped"][scope]["release"], "Wrong material")
  result = full.traced.lib.batches.score(g.driver, g.src, g.result, pin, job["task"], submission)
  d = result.get("decision", result)
  check(
    result["status"] == d["status"]
    and d["status"] in factory.STATES
    and not d["product_release"]
    and d["contract"] == job["contract"]
    and d["reward"] == int(d["status"] == "pass")
    and (d["status"] == "pass" or d.get("quality") is None),
    "Unbound result",
  )
  trusted(out, expected, freeze()[0], raw)
  return dict(
    task=task, receipt=expected, contract=job["contract"], status=result["status"], result=result, product_release=False
  )


def main():
  a = ArgumentParser(description=__doc__)
  sub = a.add_subparsers(dest="cmd", required=True)
  sub.add_parser("freeze")
  for cmd in ("plan", "build", "verify", "score"):
    p = sub.add_parser(cmd)
    p.add_argument("raw", type=Path)
    if cmd != "plan":
      p.add_argument("out", type=Path)
    if cmd in ("plan", "build"):
      p.add_argument("--target", action="append", choices=tuple(MODELS), required=True)
    if cmd in ("build", "verify"):
      p.add_argument("--workers", type=int, choices=range(1, ROUTES["limits"]["workers"] + 1), default=2)
    if cmd in ("verify", "score"):
      p.add_argument("--expect", required=True)
    if cmd == "build":
      p.add_argument("--engine")
      prior = p.add_mutually_exclusive_group()
      for flag in ("previous", "observations"):
        prior.add_argument("--" + flag, nargs=2, metavar=("FOLDER", "RECEIPT"))
    elif cmd == "score":
      p.add_argument("task")
      p.add_argument("submission", type=Path)
    elif cmd == "verify":
      p.add_argument("--rebuild", action="store_true")
  args = a.parse_args()
  try:
    if args.cmd == "freeze":
      obj = freeze()[0]
      result = dict(policy=obj, engine=fingerprint(obj))
    elif args.cmd == "plan":
      layout, inputs = planner.plan(args.raw, args.target)
      result = dict(
        engine=fingerprint(freeze()[0]),
        scope=layout["closure"],
        potential=layout["potential"],
        selected=len(inputs),
        omitted=layout["omitted"],
        groups=len(layout["groups"]),
        materials=layout["full"],
        product_release=False,
      )
    elif args.cmd == "build":

      def pair(v):
        return (Path(v[0]), v[1]) if v else None

      result = build(
        args.raw,
        args.out,
        args.target,
        engine=args.engine,
        previous=pair(args.previous),
        source=pair(args.observations),
        workers=args.workers,
      )
    elif args.cmd == "verify":
      result = verify(args.raw, args.out, args.expect, args.workers, args.rebuild)
    else:
      result = score(args.raw, args.out, args.expect, args.task, args.submission)
  except (ValueError, OSError, RuntimeError, OverflowError) as exc:
    print(json.dumps(dict(product_release=False, status="error", message=str(exc)[:280]), ensure_ascii=False))
    raise SystemExit(2) from exc
  print(json.dumps(result, ensure_ascii=False, sort_keys=True))
  if args.cmd == "score":
    raise SystemExit(factory.STATES[result["status"]])


if __name__ == "__main__":
  main()
