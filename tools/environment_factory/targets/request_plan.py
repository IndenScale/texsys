"""Solve the evidence closure for a named engineering question before invoking expensive readers."""

from __future__ import annotations

from graphlib import TopologicalSorter, CycleError
from pathlib import Path
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "collection"))
import assemble as full  # noqa:E402
from assemble import MODELS, ROUTES, bank, check, fingerprint, file_sha, read, dump, factory  # noqa:E402

PLAN = HERE / "requires.toml"
SUPPLEMENT = tomllib.loads(PLAN.read_text())
PRIMARY = "sha256:14f36fbeab12caf58a9daa95c7c789c551c19776556a56eb1f62a020d48604ad"


def dependencies(targets, routes=ROUTES, extra=SUPPLEMENT):
  check(
    isinstance(targets, (list, tuple)) and targets and all(isinstance(n, str) for n in targets),
    "Specify at least one goal",
  )
  selected = set(targets)
  require = routes["requires"]
  providers = routes["dispatch"]
  endpoints = {n for labels in providers.values() for n in labels}
  allowed = endpoints | require.keys()
  companions = extra["companions"]
  check(
    selected <= allowed
    and not endpoints & require.keys()
    and companions.keys() <= allowed
    and all(v and set(v) <= allowed for v in require.values())
    and all(v and set(v) <= providers.keys() for v in companions.values()),
    "Unknown or underspecified dependency",
  )
  try:
    order = list(TopologicalSorter({k: sorted(require.get(k, ())) for k in sorted(allowed)}).static_order())
  except CycleError as exc:
    raise ValueError("Circular evidence dependency") from exc
  needs = set(selected)
  for n in reversed(order):
    if n in needs:
      needs.update(require.get(n, ()))
  readers = {r for r, labels in providers.items() if needs.intersection(labels)}
  readers.update(r for k in needs for r in companions.get(k, ()))
  return dict(
    selected=sorted(selected),
    order=[k for k in order if k in needs],
    support=sorted(needs - selected),
    unassessed=sorted(allowed - needs),
    readers=sorted(readers),
  )


def freeze():
  base = full.freeze()
  check(fingerprint(base) == PRIMARY and SUPPLEMENT == tomllib.loads(PLAN.read_text()), "Underlying compiler changed")
  graph = dependencies(sorted(MODELS))
  check(
    set(graph["readers"]) == ROUTES["dispatch"].keys() and set(graph["order"]) == MODELS.keys(), "Incomplete dispatch"
  )
  return dict(
    format="texsys.question.compiler/1",
    version=SUPPLEMENT["version"],
    source=PRIMARY,
    reader=bank.method(base),
    engines=base["engines"],
    components={n.name: file_sha(n) for n in (PLAN, HERE / "request_plan.py", HERE / "focus.py")},
  ), base


def plan(raw, targets):
  closure = dependencies(targets)
  all_inputs, all_files = bank.plan(raw)
  wanted = set(closure["readers"])
  groups = {}
  for k, g in all_inputs["groups"].items():
    selected = {r: v for r, v in g["read"].items() if r in wanted}
    groups[k] = {**g, "read": selected}
    # Never shrink the candidate set by preferentially reading a matching board.
    if "paired" in closure["order"]:
      check(
        g["read"].get("terminals") == selected.get("terminals")
        and g["read"].get("keyboard") == selected.get("keyboard"),
        "Missing cross-view evidence",
      )
  files = {k: f for k, f in all_files.items() if k[0] in wanted}
  check(files.keys() == {(r, h) for g in groups.values() for r, v in g["read"].items() for h in v}, "Lost candidate")
  return dict(
    full=fingerprint(all_inputs),
    closure=closure,
    groups=groups,
    potential=len(all_files),
    requested=len(files),
    omitted=len(all_files) - len(files),
  ), files


def replay(source, requests, dest, base, layout):
  # Same-observation controls preserve even a reader error. Normal incremental builds retry errors.
  from collections import Counter
  from time import monotonic

  start = monotonic()
  path, token = source
  identity = bank.method(base)
  rows = bank.trusted(path, token, identity)
  info = read(path / "index.json")
  check(info["origins"] == [layout["full"]], "Observations from another raw partition")
  (dest / "read").mkdir(parents=True)
  current = {}
  for role, key in sorted(requests):
    before = rows.get(role, {}).get(key)
    check(before is not None, "Missing frozen reader")
    value = bank.opened(path, role, key, identity, before)
    doc = dict(source=key, identity=identity, reader=role, record=value)
    item = bank.store(dest, role, key, doc, 0.0, True)
    check(item["file"] == before["file"], "Changed frozen reading")
    current.setdefault(role, {})[key] = item
  bank.trusted(path, token, identity)
  elapsed = round(monotonic() - start, 6)
  counts = {k: dict(Counter(r["status"] for r in d.values())) for k, d in current.items()}
  seal = dump(
    dest / "index.json",
    dict(
      format=bank.FORMAT,
      identity=identity,
      entries=current,
      tree=fingerprint(factory.inventory(dest / "read")),
      elapsed=elapsed,
      counts=counts,
      workers=0,
      parent=token,
      origins=[fingerprint(layout)],
    ),
  )
  return dict(receipt=seal, entries=current, counts=counts, elapsed=elapsed, identity=identity)


def release(root, layout, observed, base, previous=None):
  from time import monotonic

  before = monotonic()
  graph = layout["closure"]
  items, links, details = full.projections.assemble(layout, root / "bank", observed, base)
  records = {}
  clocks = {}
  bonds = {}
  dest = root / "scoped"
  project = full.elapsed(before)
  for name in graph["order"]:
    if name in ROUTES["requires"]:
      check(set(ROUTES["requires"][name]) <= records.keys(), "Predecessor not evaluated")
      bonds = full.projections.composite(items, links, records, dest, base[name])
    start = monotonic()
    earlier = (
      previous / "scoped" if previous is not None and (previous / "scoped" / name / "record.json").is_file() else None
    )
    stamp, run = full.release_index.deliver(dest, name, items[name], base, earlier)
    clocks[name] = dict(seconds=full.elapsed(start), reuse=run.get("reuse", 0))
    records[name] = stamp
  check(set(records) == set(graph["order"]), "Unscheduled solver")
  return records, clocks, details, bonds, links, project


def index(root, layout, observed, records, details, bonds, links):
  graph = layout["closure"]
  tasks = {}
  groups = {}
  selected = set(graph["selected"])
  for k, r in details.items():
    inputs = layout["groups"][k]
    # The shared projector can also describe the paired target when only firmware was requested.
    # Don't report an unrequested pairing as a negative finding.
    codes = {prefix for family in graph["order"] for prefix in SUPPLEMENT["diagnostics"].get(family, ())}
    relevant = codes | set(graph["readers"])
    issues = sorted({n for n in r["issues"] if n.split("/")[0] in relevant})
    groups[k] = dict(
      tasks=[],
      scopes={},
      files=len(inputs["files"]),
      issues=issues,
      errors=r["errors"],
      held=inputs["held"],
      observed=r["observed"],
      verified=False,
      solved=False,
      product_release=False,
    )
  for n in graph["selected"]:
    full.release_index.new(root, n, records[n], groups, tasks, links[n])
  for obj in bonds.values():
    for k in obj["sources"]:
      groups[k]["issues"].extend("joint/missing_" + n for n in obj["blocked"])
  by_target = {n: dependencies([n]) for n in graph["selected"]}
  for k, row in groups.items():
    row["tasks"].sort()
    row["targets"] = {}
    for name, branch in by_target.items():
      jobs = [t for t in row["tasks"] if tasks[t]["scope"] == name]
      warnings = [e for e in row["errors"] if e.split("/")[0] in branch["readers"]]
      prefixes = set(branch["readers"] + branch["order"])
      prefixes.update(d for a in branch["order"] for d in SUPPLEMENT["diagnostics"].get(a, ()))
      issues = sorted({q for q in row["issues"] if q.split("/")[0] in prefixes})
      row["targets"][name] = dict(
        jobs=jobs, errors=warnings, issues=issues, status="error" if warnings else "pass" if jobs else "indeterminate"
      )
    row["issues"] = sorted(set(row["issues"]))
    check(row["verified"] == bool(row["tasks"]) and all(k in tasks[t]["groups"] for t in row["tasks"]), "Unlinked goal")
    row["admission"] = "error" if row["errors"] else "pass" if row["tasks"] else "indeterminate"
  for t, job in tasks.items():
    rep = tasks[job["representative"]]
    check(
      job["scope"] in selected
      and all(t in groups[k]["tasks"] for k in job["groups"])
      and job["groups"]
      and all(rep[f] == job[f] for f in ("form", "family", "scope", "representative", "package")),
      "Wrong equivalence class",
    )
  stats = dict(
    groups=len(groups),
    observed=sum(r["observed"] for r in groups.values()),
    issued=sum(r["verified"] for r in groups.values()),
    clean=sum(r["admission"] == "pass" for r in groups.values()),
    errors=sum(r["admission"] == "error" for r in groups.values()),
    tasks=len(tasks),
    by_target={
      n: dict(
        issued=sum(bool(g["targets"][n]["jobs"]) for g in groups.values()),
        clean=sum(g["targets"][n]["status"] == "pass" for g in groups.values()),
        errors=sum(bool(g["targets"][n]["errors"]) for g in groups.values()),
      )
      for n in graph["selected"]
    },
    classes=len({(v["family"], v["form"]) for v in tasks.values()}),
    packages=len({v["package"] for v in tasks.values()}),
    requests=layout["requested"],
    omitted=layout["omitted"],
  )
  return dict(
    format="texsys.question.index/1",
    product_release=False,
    portfolio_evaluated=False,
    scope=graph,
    summary=stats,
    groups=groups,
    tasks=tasks,
    scoped={n: dict(release=r["release"], record=fingerprint(r)) for n, r in records.items()},
    readings={r: {k: item["file"] for k, item in d.items()} for r, d in observed["entries"].items()},
    compound=fingerprint(bonds),
  )
