"""Compile auditable power-service questions from a flat PDF directory or a directory of source groups."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from contextlib import redirect_stdout
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capacity_links as link  # noqa:E402
from capacity_links import MODELS, full, scanner, cluster, check, read, fingerprint, dump, file_sha, traced, trial_set  # noqa:E402


def plan(raw):
  spec, requests = full.bank.plan(raw)
  return spec, {h: f for (decoder, h), f in requests.items() if decoder == "schedule"}


def trusted(out, token, policy, raw=None):
  full.check_directory(out)
  body = link.checked(out / "receipt.json", token)
  root = out / "run"
  check(
    body["format"] == "texsys.capacity.release/1"
    and not body["product_release"]
    and body["engine"] == fingerprint(policy)
    and body["timing"] == file_sha(out / "timing.json")
    and body["tree"] == fingerprint(full.factory.inventory(root)),
    "Changed delivery",
  )
  inputs = read(root / "plan.json")
  data = read(root / "index.json")
  scans = read(root / "observations.json")
  check(
    not data["product_release"]
    and data["components"].keys() == MODELS.keys()
    and read(root / "engine.json") == policy
    and body["content"] == fingerprint([policy, inputs, scans, data]),
    "Changed obligations",
  )
  if raw is not None:
    full.factory.separate(raw, out)
    check(plan(raw)[0] == inputs, "Wrong source or missing file")
  check(file_sha(out / "receipt.json") == token, "Concurrent change")
  return root, body, data


def measure(sources, earlier, workers):
  scans = {k: earlier[k] for k in sources if k in earlier and earlier[k]["status"] != "error"}
  fresh = sorted(sources.keys() - scans.keys())
  timer = {}
  if fresh:
    with ProcessPoolExecutor(min(workers, len(fresh)), mp_context=get_context("spawn")) as pool:
      results = pool.map(scanner.scan, [sources[k] for k in fresh])
      for h, d in zip(fresh, results, strict=True):
        check(d["sha"] == h, "Source changed while measuring")
        timer[h] = d.pop("elapsed")
        scans[h] = d
  return scans, timer


def indexing(plan, scans, claims, records, members, parents):
  groups = {}
  tasks = {}
  for g, v in plan["groups"].items():
    pdf = v["read"].get("schedule", {})
    rows = [scans[t] for t in pdf]
    groups[g] = dict(
      routed=bool(rows),
      pdf=sorted(pdf),
      observed=any(d["record"]["facts"] for d in rows),
      claims=[],
      tasks=[],
      errors=[d["reason"] for d in rows if d["status"] == "error"],
      issues=sorted({d["reason"] for d in rows if d["reason"]} | set(v["held"].values())),
      blockers=[],
    )
  for key, r in claims.items():
    for g in r["groups"]:
      groups[g]["claims"].append(key)
  for name, d in records.items():
    check(members[name].keys() == d["entries"].keys(), "Missing item from release")
    for key, r in d["entries"].items():
      cohort = members[name][key]
      check(
        cohort == claims[key]["groups"]
        and (name in claims[key]["roles"] or name == "joint" and key in parents and not parents[key]["blocked"]),
        "Inapplicable study",
      )
      if "task" in r:
        task = name + "/" + r["task"]
        check(task not in tasks and r["admission"] == "pass", "Ambiguous or failing task")
        tasks[task] = dict(
          scope=name,
          task=r["task"],
          claim=key,
          groups=cohort,
          contract=r["contract"],
          form=r["form"],
          controls=r["controls"],
          engine=d["engine"],
        )
        for g in cohort:
          groups[g]["tasks"].append(task)
      else:
        for g in cohort:
          dest = "errors" if r["admission"] == "error" else "blockers"
          groups[g][dest].append(name + "/" + r.get("blocker", "indeterminate"))
  for g in groups.values():
    for k in ("errors", "tasks", "claims", "blockers"):
      g[k].sort()
    g["admission"] = "error" if g["errors"] else "pass" if g["tasks"] else "indeterminate"
  summary = dict(
    groups=len(groups),
    routed=sum(r["routed"] for r in groups.values()),
    observed=sum(r["observed"] for r in groups.values()),
    issued=sum(bool(r["tasks"]) for r in groups.values()),
    admission=dict(Counter(r["admission"] for r in groups.values())),
    claims=len(claims),
    tasks=len(tasks),
    classes=len({(v["scope"], v["form"]) for v in tasks.values()}),
    by_scope=dict(Counter(v["scope"] for v in tasks.values())),
  )
  return dict(
    groups=groups,
    claims=claims,
    tasks=tasks,
    components={k: fingerprint(v) for k, v in records.items()},
    joint=parents,
    summary=summary,
    product_release=False,
  )


def build(raw, out, *, engine=None, workers=3, previous=None):
  begin = monotonic()
  check(1 <= workers <= 6 and not out.exists() and not out.is_symlink(), "Invalid number of workers or output exists")
  full.factory.separate(raw, out)
  policy = link.freeze()
  check(not engine or engine == fingerprint(policy), "Changed service compiler")
  pre = None
  if previous:
    full.factory.separate(previous[0], out)
    full.factory.separate(previous[0], raw)
    pre = trusted(*previous, policy)[0]
  spec, requests = plan(raw)
  clocks = dict(
    prepare=full.elapsed(begin),
    previous=previous[1] if previous else None,
    workers=workers,
    manual_seconds=None,
    scopes={},
  )
  start = monotonic()
  scans, timer = measure(requests, read(pre / "observations.json") if pre else {}, workers)
  clocks.update(read=full.elapsed(start), requests=len(requests), reused=len(scans) - len(timer), efforts=timer)
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as folder:
    temp = Path(folder) / "release"
    root = temp / "run"
    dump(root / "engine.json", policy)
    dump(root / "plan.json", spec)
    dump(root / "observations.json", scans)
    start = monotonic()
    items, members, claims = link.project(spec, scans, policy)
    clocks["project"] = full.elapsed(start)
    records = {}
    dest = root / "scoped"
    for name in MODELS:
      start = monotonic()
      if name == "joint":
        parents = full.projections.composite(items, members, records, dest, policy["joint"])
      stamp, run = link.deliver(dest, name, items[name], policy, pre / "scoped" if pre else None)
      records[name] = stamp
      clocks["scopes"][name] = dict(seconds=full.elapsed(start), release=run.get("content"))
    data = indexing(spec, scans, claims, records, members, parents)
    dump(root / "index.json", data)
    check(spec == plan(raw)[0] and link.freeze() == policy, "Source or software drift")
    if previous:
      trusted(*previous, policy)
    content = fingerprint([policy, spec, scans, data])
    clock = dump(temp / "timing.json", dict(**clocks, elapsed=full.elapsed(begin)))
    token = dump(
      temp / "receipt.json",
      dict(
        format="texsys.capacity.release/1",
        content=content,
        engine=fingerprint(policy),
        tree=fingerprint(full.factory.inventory(root)),
        timing=clock,
        product_release=False,
      ),
    )
    trusted(temp, token, policy, raw)
    check(not out.exists() and not out.is_symlink(), "Concurrent edition")
    temp.rename(out)
  return dict(receipt=token, content=content, summary=data["summary"], product_release=False)


def reopen(root, name, index, policy):
  home = root / "scoped" / name
  stamp = read(home / "record.json")
  check(index["components"][name] == fingerprint(stamp), "Wrong scope")
  blobs = {k: (home / "materials" / fingerprint(k)[7:39]).read_bytes() for k in stamp["entries"]}
  group = cluster.Group(MODELS[name], blobs, home, policy["engines"][name])
  return group, stamp, group.restored(stamp)


def verify(raw, out, expect, *, workers=3, rebuild=False, destination=None, tag=None):
  policy = link.freeze()
  root, receipt, index = trusted(out, expect, policy, raw)
  links = {}
  if destination is not None:
    full.factory.separate(out, destination)
    full.factory.separate(raw, destination)
    check(not destination.exists() and not destination.is_symlink(), "New archive directory required")
    destination.mkdir(parents=True)
  for name in MODELS:
    g, stamp, d = reopen(root, name, index, policy)
    if destination and stamp["summary"]["classes"]:
      label = tag or "capacity-" + expect[7:23]
      check(label.isascii() and label.replace("-", "").isalnum(), "Invalid label")
      links[name] = trial_set.archive(d, g, stamp, label + "-" + name, destination)
  if rebuild:
    with TemporaryDirectory(dir=out.parent) as td:
      other = build(raw, Path(td) / "replay", workers=workers, engine=fingerprint(policy))
      check(other["content"] == receipt["content"], "Clean rebuild disagrees")
  trusted(out, expect, link.freeze(), raw)
  return dict(
    receipt=expect,
    rebuild=rebuild,
    content=receipt["content"],
    summary=index["summary"],
    archives=links,
    product_release=False,
  )


def score(raw, out, expect, task, design):
  policy = link.freeze()
  root, _, index = trusted(out, expect, policy, raw)
  check(task in index["tasks"], "Unsupported question")
  job = index["tasks"][task]
  group, stamp, _ = reopen(root, job["scope"], index, policy)
  result = traced.lib.batches.score(group.driver, group.src, group.result, stamp["release"], job["task"], design)
  decision = result.get("decision", result)
  check(
    result["status"] == decision["status"]
    and decision["status"] in full.factory.STATES
    and decision["contract"] == job["contract"]
    and decision["product_release"] is False
    and decision["reward"] == int(decision["status"] == "pass")
    and (decision["status"] == "pass" or decision.get("quality") is None),
    "Unbound verdict",
  )
  trusted(out, expect, link.freeze(), raw)
  return dict(
    receipt=expect,
    task=task,
    claim=index["claims"][job["claim"]],
    contract=job["contract"],
    status=result["status"],
    result=result,
    product_release=False,
  )


def main():
  p = ArgumentParser(description=__doc__)
  cmds = p.add_subparsers(dest="cmd", required=True)
  cmds.add_parser("freeze")
  for name in ("build", "verify", "score"):
    c = cmds.add_parser(name)
    c.add_argument("raw", type=Path)
    c.add_argument("out", type=Path)
    if name != "score":
      c.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    if name != "build":
      c.add_argument("--expect", required=True)
    if name == "build":
      c.add_argument("--engine")
      c.add_argument("--previous", nargs=2, metavar=("PRIOR", "RECEIPT"))
    elif name == "verify":
      c.add_argument("--rebuild", action="store_true")
      c.add_argument("--archive", type=Path)
    else:
      c.add_argument("task")
      c.add_argument("design", type=Path)
  a = p.parse_args()
  if a.cmd == "freeze":
    result = dict(engine=fingerprint(link.freeze()))
  elif a.cmd == "build":
    result = build(
      a.raw,
      a.out,
      engine=a.engine,
      workers=a.workers,
      previous=(Path(a.previous[0]), a.previous[1]) if a.previous else None,
    )
  elif a.cmd == "verify":
    with redirect_stdout(sys.stderr):
      result = verify(a.raw, a.out, a.expect, rebuild=a.rebuild, workers=a.workers, destination=a.archive)
  else:
    result = score(a.raw, a.out, a.expect, a.task, a.design)
  print(json.dumps(result, sort_keys=True))
  if a.cmd == "score":
    raise SystemExit(full.factory.STATES[result["status"]])


if __name__ == "__main__":
  main()
