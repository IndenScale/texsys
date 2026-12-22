"""Join issued contracts to raw groups, with distinct source, task and decision-equivalence denominators."""

from __future__ import annotations
from collections import Counter
from runtime import LANES, check, fingerprint, lib, load
import material_sets
from measure import ProblemClasses

BOUND = 128 * 1024**2


def read(path):
  return load(path, max_bytes=BOUND)


def signature(recipe):
  """Canonical representation, including symmetric contact graphs and commissioning conflicts."""
  if recipe["family"] == "batch":
    return lib.dossier.canonical(recipe["observed"], recipe["study"])
  problem = ProblemClasses()
  problem.add("single", recipe)

  def standard(obj):
    if isinstance(obj, bytes):
      return dict(hex=obj.hex())
    if isinstance(obj, (list, tuple)):
      return [standard(item) for item in obj]
    return obj

  return fingerprint(standard(next(iter(problem.problems))))


def decision(route, task, profile):
  recipe = profile["recipe"]
  family = recipe["family"]
  if route in ("declaration", "inventory"):
    return signature(recipe)
  if route == "jig":
    key = task["form"]["rank"]
  elif route == "notice":
    key = task["identity"]
  else:
    key = task["form"]
  check(key and isinstance(key, str), "Missing form")
  return fingerprint([family, key])


def record(status, observed, issues, tasks, scope, support=None, solved=False):
  check(status in ("pass", "indeterminate", "fail", "error"), "Unknown admission")
  if status in ("pass", "indeterminate", "fail"):
    check(bool(tasks) == (status == "pass"), "Admission and task list disagree")
  return dict(
    status=status,
    observed=bool(observed or tasks),
    solved=bool(solved or tasks),
    verified=bool(tasks),
    issues=sorted(set(s for s in issues if s)),
    tasks=sorted(set(tasks)),
    scope=scope,
    support=support or {},
  )


def unit_records(route, folder):
  """One row per material or primary-observation pair. Keep duplicate claims linked to one source task."""
  release = folder / "release"
  entries = read(release / "inputs.json")["entries"]
  if route == "declaration":
    rows = read(release / "compiled/report.json")["subjects"]
    for path, meta in entries.items():
      key = meta["subject"]
      item = rows[key]
      check(item["inputs"]["primary"] == meta["seal"], "Document binding lost")
      names = [key + "/" + v for v in item["tasks"]]
      yield (
        path,
        record(
          item["admission"],
          item["observations"],
          item["blockers"],
          names,
          "material",
          dict(item["support"], medium=item["medium"]),
          bool(item["qa"]),
        ),
      )
  elif route == "inspection":
    report = read(release / "report.json")
    rows = report["subjects"]
    for path, meta in entries.items():
      r = rows[meta["subject"]]
      check(r["source"]["primary"] == meta["seal"], "Contour binding lost")
      yield (
        path,
        record(
          r["admission"],
          r.get("observation"),
          [r.get("blocker")],
          [r["task"]] if r.get("task") else [],
          "material",
          solved=r["stage"] == "solved",
        ),
      )
  elif route == "notice":
    report = read(release / "report.json")
    gate = read(folder.parent / "gate.json")
    check(set(gate["allow"]) == set(report["tasks"]) and not gate["blocked"], "Unapproved notice")
    for path, meta in entries.items():
      row = report["subjects"][meta["subject"]]
      check(row["source"]["primary"] == meta["seal"], "Notice no longer bound to page")
      names = [v["tag"] for v in row["decisions"].values()]
      reasons = list(row["errors"].values()) + [row.get("reason")]
      yield path, record(row["status"], row["decisions"], reasons, names, "material")
  else:
    raise ValueError("Unknown file receipt")


def scoped_records(route, folder, src, handles):
  if route == "inventory":
    report = read(folder / "release/catalog.json")
    for label in handles:
      suites, _ = lib.dossier.scan(src / label, False)
      (key,) = suites
      entry = report["groups"][key]
      stats = entry["stats"]
      schedule = entry["schedule"]
      observed = any(s == "complete" and v for s, v in stats["cohorts"].items()) or schedule["status"] == "pass"
      yield (
        label,
        record(
          "pass" if entry["eligible"] else "indeterminate",
          observed,
          [schedule.get("reason")],
          list(entry["index"]),
          "inventory",
          dict(schedule=schedule["status"]),
        ),
      )
  elif route == "jig":
    report = read(folder / "release/report.json")
    for label, v in report["products"].items():
      plans = list(v["drawings"].values())
      issues = [v.get("blocker")] + [p.get("blocker") for p in plans + list(v["papers"].values())]
      observed = any(r["stage"] != "input" for r in plans)
      names = [name for name, d in report["tasks"].items() if d["product"] == label]
      yield label, record(v["admission"], observed, issues, names, "drawing_and_companion", dict(native=v["native"]))
  else:
    report = read(folder / "projection/report.json")
    mapped = {material_sets.name(k): k for k in handles} if LANES[route][3] == "grouped" else {}
    for key, v in report["sources"].items():
      objects = v["objects"]
      if key in mapped:
        scope = "whole_lot"
      else:
        check("/" in key, "Unknown group projection")
        scope = "material"
      tags = [x["task"] for x in objects if x["admission"] == "pass" and x.get("task") and x.get("form")]
      check(len(tags) == sum(x["admission"] == "pass" for x in objects), "Unbound projection")
      yield (
        mapped.get(key, key),
        record(
          v["status"],
          objects,
          [v["blocker"]] + [x.get("blocker") for x in objects],
          tags,
          scope,
          solved=any(x["stage"] == "solved" for x in objects),
        ),
      )


def track(route, folder):
  if route == "declaration":
    return read(folder / "release/tasks.json")["items"]
  if route == "inventory":
    return read(folder / "release/catalog.json")["tasks"]
  if (folder / "projection").is_dir():
    if not (folder / "batch").is_dir():
      return {}
    folder = folder / "batch"
  return read(folder / "release/report.json")["tasks"]


def delivery(route, folder, reference):
  if route == "notice":
    return folder / "release" / reference["group"] / "primary"
  if (folder / "projection").is_dir():
    folder = folder / "batch"
  return folder / "release/harbor" / reference.get("track", "primary")


def inventory(route, source, root, receipt, groups):
  folder = root / route
  if route == "notice":
    folder = folder / "review"
  handles = {k for k, group in groups.items() if route in group["lanes"]}
  data = {key: {} for key in handles}
  if route in {"declaration", "inspection", "notice"}:
    entries = unit_records(route, folder)
  else:
    entries = scoped_records(route, folder, source / route, handles)
  links = {}
  for item, details in entries:
    handle, _, name = item.partition("/")
    check(handle in handles and name not in data[handle], "Unassigned record")
    if name:
      check(name in groups[handle]["lanes"][route], "Unknown material")
    data[handle][name] = details
    for task in details["tasks"]:
      links.setdefault(task, set()).add(handle)
  check(all(data.values()), "Lost a material group")
  tasks = track(route, folder)
  check(set(tasks) == set(links), "Unaccounted task")
  jobs = {}
  representatives = {k for k, r in tasks.items() if r["representative"] == k}
  check(len(representatives) == receipt["classes"], "Issued class count differs")
  for name, task in sorted(tasks.items()):
    ref = task["representative"]
    check(ref in representatives, "Invalid reference")
    rep = tasks[ref]
    base = delivery(route, folder, rep)
    label = rep["task"] if route == "declaration" else ref
    target = base / "tasks" / label
    check((target / "task.toml").is_file() and (base / "dataset.toml").is_file(), "Missing executable")
    profile = read(target / "tests/contract.json")
    public = read(target / "environment/public/record.json")
    check(rep["contract"] == profile["digest"] == public["contract"], "Harbor contract mismatch")
    family = profile["recipe"]["family"]
    form = decision(route, task, profile)
    jobs[name] = dict(
      contract=task["contract"],
      family=family,
      form=form,
      group_ids=sorted(links[name]),
      representative=ref,
      package=str(target.relative_to(root)),
      public=lib.file_sha(target / "environment/public/record.json"),
      quality_certificate=bool((target / "tests/certificate.json").is_file()),
    )
  check(all(job["form"] == jobs[job["representative"]]["form"] for job in jobs.values()), "Mismatched representative")
  return data, jobs


def counts(values, jobs):
  records = list(values)
  keys = {t for g in records for t in g["tasks"]}
  return dict(
    groups=len(records),
    files=sum(v["files"] for v in records),
    routed=sum(bool(v["records"]) for v in records),
    observed=sum(v["observed"] for v in records),
    solved=sum(v["solved"] for v in records),
    verified=sum(v["verified"] for v in records),
    with_tasks=sum(bool(v["tasks"]) for v in records),
    admission=dict(Counter(v["admission"] for v in records)),
    contracts=len(keys),
    representatives=len({jobs[k]["package"] for k in keys}),
    classes=len({jobs[k]["form"] for k in keys}),
    families=dict(Counter(jobs[k]["family"] for k in keys)),
    unreleased=dict(Counter(why for v in records if not v["tasks"] for why in v["issues"])),
  )


def group_record(alias, base, rows):
  results = [v for sub in rows.values() for v in sub.values()]
  issues = sorted(set(base["issues"] + [b for v in results for b in v["issues"]]))
  keys = sorted({name + "/" + key for name, items in rows.items() for r in items.values() for key in r["tasks"]})
  status = next((k for k in ("error", "fail", "pass") if any(v["status"] == k for v in results)), "indeterminate")
  if not keys and not issues:
    issues = ["insufficient_evidence"]
  return dict(
    source=base["source"],
    alias=alias,
    files=len(base["roles"]),
    admission=status,
    issues=issues,
    observed=any(v["observed"] for v in results),
    solved=any(v["solved"] for v in results),
    verified=any(v["verified"] for v in results),
    records=rows,
    tasks=keys,
    product_release=False,
  )


def collect(staging, work, portfolio, proofs):
  joined = {k: {} for k in portfolio["groups"]}
  index = {}
  results = {}
  for route, proof in sorted(proofs.items()):
    links, jobs = inventory(route, staging, work, proof, portfolio["groups"])
    for key, items in links.items():
      joined[key][route] = items
    index.update({route + "/" + task: dict(row, route=route, task=task) for task, row in jobs.items()})
    entries = [group_record(k, portfolio["groups"][k], {route: items}) for k, items in links.items()]
    results[route] = counts(entries, index)
  groups = {key: group_record(key, portfolio["groups"][key], members) for key, members in joined.items()}
  for handle, value in groups.items():
    check(
      set(value["tasks"]) == {k for k, j in index.items() if handle in j["group_ids"]}, "Group-to-contract mismatch"
    )
  return dict(
    format="texsys.portfolio.results/1",
    groups=groups,
    tasks=index,
    summary=counts(groups.values(), index),
    routes=results,
    product_release=False,
  )
