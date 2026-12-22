"""Every issued task names its verifier, source group and independently executable delivery."""

from collections import Counter
from pathlib import PurePosixPath
from time import monotonic

from file_policy import (
  MODELS,
  ROUTES,
  check,
  read,
  dump,
  classify,
  fingerprint,
  cluster,
  selective,
)
import projections


def deliver(folder, scope, items, policy, prior):
  home = folder / scope
  group = cluster.Group(MODELS[scope], items, home, policy["engines"][scope])
  reuse = None
  if prior is not None:
    old = prior / scope
    release = read(old / "record.json")["release"]
    if release:
      reuse = old / "batch", release
  run = selective.build(group.driver, group.src, group.result, group.engine, policy["delivery"], reuse) if items else {}
  record = group.assemble(False)
  check(run.get("content") == record["release"], "Unbound compilation")
  dump(home / "record.json", record)
  return record, run


def release(folder, items, links, policy, prior):
  records = {}
  times = {}
  compounds = {}
  for n in MODELS:
    if n in ROUTES["requires"]:
      compounds = projections.composite(items, links, records, folder, policy[n])
    start = monotonic()
    record, data = deliver(folder, n, items[n], policy, prior)
    records[n] = record
    times[n] = dict(build=data, seconds=round(monotonic() - start, 5))
  return records, compounds, times


def assigned(root, package):
  path = PurePosixPath(package)
  check(
    not path.is_absolute()
    and ".." not in path.parts
    and (root / path / "task.toml").is_file()
    and (root / path / "instruction.md").is_file(),
    "Missing executable task",
  )
  return str(path)


def base(root, groups, details):
  tasks = {}
  original = read(root / "portfolio/run/report.json")
  by = {classify.alias(k): k for k in groups}
  check(original["groups"].keys() == by.keys() and not original["product_release"], "Base partition mismatch")
  entries = {}
  for k, g in groups.items():
    handle = classify.alias(k)
    row = original["groups"][handle]
    check(row["source"] == k and row["files"] == len(g["files"]), "Input association drift")
    old = [s for s in row["issues"]]
    extra = details[k]
    errors = set(extra["errors"])
    if row["admission"] == "error":
      errors.add("portfolio_error")
    entries[k] = dict(
      old=row["admission"],
      observed=row["observed"] or extra["observed"],
      solved=row["solved"],
      files=row["files"],
      verified=row["verified"],
      routed=bool(row["records"] or g["read"]),
      tasks=["base/" + t for t in row["tasks"]],
      errors=sorted(errors),
      issues=old + extra["issues"],
      scopes={},
      bindings=list(g["read"]),
      product_release=False,
    )
  for task, r in original["tasks"].items():
    label = "base/" + task
    package = assigned(root, "portfolio/run/work/" + r["package"])
    sources = sorted(by[g] for g in r["group_ids"])
    check(sources and all(label in entries[k]["tasks"] for k in sources), "Unlinked base task")
    tasks[label] = dict(
      scope="base",
      task=task,
      package=package,
      groups=sources,
      contract=r["contract"],
      family=r["family"],
      form=r["form"],
      representative="base/" + r["route"] + "/" + r["representative"],
    )
  return entries, tasks


def new(root, n, stamp, groups, tasks, refs):
  if not stamp["release"]:
    check(not refs and not stamp["entries"], "Lost task in empty scope")
    return
  prefix = "scoped/" + n + "/batch/release/"
  rows = read(root / prefix / "report.json")["tasks"]
  check(refs.keys() == stamp["entries"].keys(), "Missing observations")
  for key, s in stamp["entries"].items():
    members = sorted(refs[key])
    check(members, "Missing source")
    solved = s["stage"] in ("solved", "verified")
    verified = s["admission"] == "pass"
    check(verified == ("task" in s) and s["admission"] != "error", "Wrong binding")
    if verified:
      job = rows[s["task"]]
      rep = job["representative"]
      label = n + "/" + s["task"]
      package = assigned(root, prefix + "harbor/primary/tasks/" + rep)
      check(label not in tasks and s["contract"] == job["contract"] and s["form"] == job["form"], "Unclosed delivery")
      tasks[label] = dict(
        scope=n,
        task=s["task"],
        package=package,
        groups=members,
        contract=s["contract"],
        family=MODELS[n].SCOPE["family"],
        form=s["form"],
        representative=n + "/" + rep,
      )
    for k in members:
      r = groups[k]
      r["scopes"].setdefault(n, {})[key] = s["stage"]
      r["solved"] |= solved
      if verified:
        r["tasks"].append(label)
        r["verified"] = True
      else:
        r["issues"].append(n + "/" + s["blocker"])


def index(root, spec, details, stamps, links, compound):
  groups, tasks = base(root, spec["groups"], details)
  for n, record in stamps.items():
    new(root, n, record, groups, tasks, links[n])
  for c in compound.values():
    for k in c["sources"]:
      groups[k]["issues"].extend("joint/missing_" + n for n in c["blocked"])
  for k, r in groups.items():
    r["tasks"].sort()
    r["bindings"].sort()
    r["issues"] = sorted(set(r["issues"]))
    r["admission"] = (
      "error" if r["errors"] else "fail" if r["old"] == "fail" else "pass" if r["tasks"] else "indeterminate"
    )
    check(
      r["verified"] == bool(r["tasks"])
      and all(k in tasks[t]["groups"] for t in r["tasks"])
      and (not r["verified"] or r["routed"] and r["observed"] and r["solved"]),
      "Contradictory group summary",
    )
  for t, r in tasks.items():
    rep = tasks[r["representative"]]
    check(
      rep["representative"] == r["representative"]
      and rep["form"] == r["form"]
      and rep["package"] == r["package"]
      and rep["family"] == r["family"]
      and rep["scope"] == r["scope"],
      "Incompatible delivery representative",
    )
  records = list(groups.values())
  summary = dict(
    groups=len(records),
    with_files=sum(v["files"] > 0 for v in records),
    routed=sum(v["routed"] for v in records),
    observed=sum(v["observed"] for v in records),
    solved=sum(v["solved"] for v in records),
    verified=sum(v["verified"] for v in records),
    clean=sum(v["admission"] == "pass" for v in records),
    originals=sum(bool([t for t in v["tasks"] if t.startswith("base/")]) for v in records),
    added=sum(v["verified"] and not any(t.startswith("base/") for t in v["tasks"]) for v in records),
    admission=dict(Counter(v["admission"] for v in records)),
    packages=len({e["package"] for e in tasks.values()}),
    tasks=len(tasks),
    decisions=len({(e["family"], e["form"]) for e in tasks.values()}),
    by_scope=dict(Counter(v["scope"] for v in tasks.values())),
  )
  check(summary["added"] + summary["originals"] == summary["verified"], "Gained and retained do not reconcile")
  return dict(
    groups=groups,
    tasks=tasks,
    product_release=False,
    summary=summary,
    components={k: v["release"] for k, v in stamps.items()},
    projection=fingerprint(details),
    joint=fingerprint(compound),
  )
