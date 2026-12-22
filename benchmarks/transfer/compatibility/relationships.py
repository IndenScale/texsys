"""Count the eligibility ceiling using explicit bay types only, without manufacturing tasks from missing evidence."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import json
import multiprocessing as mp
import subprocess
import sys
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bay_roster as reg  # noqa:E402
from bay_roster import pinned, dump, check, engine, file_sha, fingerprint, PHASES  # noqa:E402

PRIOR = "sha256:758263c95536b1028f13be9b6c0b8cbd2d91e551eb8635c6c5cb44cf8ee925d0"
COHORT = "sha256:2eecb6e7ea701ddc6d5a9bd6b28f891c51bedf444442b665ff42d550ccedefc3"
base = engine.triage.reader.baseline
TYPE = "module_bay_types"
BAYS = "module-bays"
NAME = ("name", "slug", "manufacturer", "model", TYPE)
SLOT = ("name", "position", TYPE)


def policy():
  return dict(
    format="texsys.compatibility.probe/1",
    cohort=COHORT,
    previous=PRIOR,
    files={k: file_sha(HERE / k) for k in ["scope.md", "relationships.py", "fields.ts", "test_relationships.py"]},
    reader=file_sha(Path(base.__file__)),
    runtime=file_sha(base.reader()),
    library=yaml.__version__,
  )


def project(raw):
  text = raw.decode("utf-8-sig")
  base.yaml_fields(text, ())
  d = yaml.load(text, Loader=yaml.CSafeLoader)
  check(type(d) is dict, "bad_object")
  selected = {name: d[name] for name in NAME if name in d}
  if BAYS in d:
    check(type(d[BAYS]) is list and all(type(s) is dict for s in d[BAYS]), "bad_bays")
    selected[BAYS] = [{name: s[name] for name in SLOT if name in s} for s in d[BAYS]]
  return selected, [
    name
    for name in ["power-ports", "power-outlets", "interfaces", "module-bays"]
    if type(d.get(name)) is list and d[name]
  ]


def independent(items):
  if not items:
    return []
  proc = subprocess.run(
    [str(base.reader()), str(HERE / "fields.ts")],
    input=json.dumps(items).encode(),
    capture_output=True,
    timeout=40,
    check=True,
    env={"BUN_INSTALL_AUTO": "disable", "LANG": "en_US.UTF-8"},
    cwd=HERE,
  )
  result = json.loads(proc.stdout)
  check(type(result) is list and len(result) == len(items), "Wrong independent view")
  return result


def observe(shard):
  docs = {}
  issues = {}
  for folder in sorted(shard.iterdir()):
    raw = (folder / "source").read_bytes()
    try:
      projection, keys = project(raw)
      docs[folder.name] = (projection, keys, raw.decode("utf-8-sig"))
    except (UnicodeError, yaml.YAMLError, ValueError, TypeError, RecursionError):
      issues[folder.name] = "ambiguous_yaml"
  compared = independent([x[2] for x in docs.values()])
  records = {}
  for (k, (d, keys, _)), second in zip(docs.items(), compared, strict=True):
    if fingerprint(d) != fingerprint(second):
      issues[k] = "projection_disagreement"
    else:
      records[k] = (d, keys)
  return records, issues


def text(s):
  return type(s) is str and s and s.strip() == s


def catalogue(records):
  types = defaultdict(list)
  for k, doc in records.items():
    name = doc.get("name")
    vendor = doc.get("manufacturer")
    check(text(name) and text(doc.get("slug")) and (vendor is None or text(vendor)), "Invalid type catalogue")
    types[vendor, name].append(k)
  return types


def resolve(d, vendor, catalog):
  names = d.get(TYPE, [])
  if not text(vendor) or type(names) is not list or not all(text(x) for x in names) or len(names) != len(set(names)):
    return None
  result = set()
  for name in names:
    hits = [*catalog.get((vendor, name), ()), *catalog.get((None, name), ())]
    if len(hits) != 1:
      return None
    result.add(hits[0])
  return frozenset(result)


def compare(slots, modules, layers):
  routes = []
  summary = defaultdict(Counter)
  explicit = {k: v for k, v in modules.items() if v}
  missing = sum(v == frozenset() for v in modules.values())
  unknown = sum(v is None for v in modules.values())
  for parent, options in slots.items():
    label = layers[parent]
    g = summary[label]
    count = len(modules) - int(parent in modules)
    g["parents"] += 1
    g["slots"] += len(options)
    for pos, authorized in enumerate(options):
      g["pairs"] += count
      if authorized is None:
        g["unresolved_slots"] += 1
        continue
      if not authorized:
        g["empty_slots"] += 1
        g["unspecified_pairs"] += count - unknown + int(parent in modules and modules[parent] is None)
        continue
      g["typed_slots"] += 1
      g["unspecified_pairs"] += missing - int(parent in modules and modules[parent] == frozenset())
      for k, v in explicit.items():
        if k == parent:
          continue
        common = authorized & v
        if common:
          routes.append(dict(parent=parent, position=pos, child=k, witnesses=sorted(common)))
          g["explicit_pairs"] += 1
        else:
          g["disjoint_pairs"] += 1
  for g in summary.values():
    g["unknown_pairs"] = g["pairs"] - g["explicit_pairs"] - g["disjoint_pairs"] - g["unspecified_pairs"]
    check(g["unknown_pairs"] >= 0, "Relation accounting error")
  return routes, dict(summary)


def probe(home, phase, jobs):
  start = monotonic()
  roster = reg.restore(home, COHORT)
  priors = pinned(home / "before.json", PRIOR)
  check(priors["registry"] == COHORT, "Wrong prior")
  shards = [reg.raw_folder(home, roster, s) for s in sorted(roster["shards"]) if s.startswith(phase + "-")]
  context = {k: r for k, r in roster["sources"].items() if r["phase"] == phase}
  docs = {}
  fail = {}
  with ProcessPoolExecutor(max_workers=jobs, mp_context=mp.get_context("spawn")) as pool:
    for rows, issues in pool.map(observe, shards):
      docs.update(rows)
      fail.update(issues)
  check(docs.keys() | fail.keys() == context.keys() and not docs.keys() & fail.keys(), "Partial projections")
  types = catalogue({k: d[0] for k, d in docs.items() if context[k]["kind"] == "bay"})
  modules = {}
  slots = {}
  information = {}
  counts = defaultdict(Counter)
  activity = {}
  for k, row in sorted(context.items()):
    kind = row["kind"]
    prior = priors["records"][k]
    c = counts[kind]
    c["total"] += 1
    c["prior_" + (prior["reason"] or prior["status"])] += 1
    c["observed"] += int(prior["read"] == "pass")
    c["issued"] += int(bool(prior["task"]))
    if k in fail:
      c[fail[k]] += 1
      continue
    doc, fields = docs[k]
    c["matched"] += 1
    c.update(fields)
    if kind == "bay":
      continue
    vendor = doc.get("manufacturer")
    if kind == "module":
      modules[k] = resolve(doc, vendor, types)
      c["typed" if modules[k] else ("untyped" if modules[k] == frozenset() else "unresolved")] += 1
    if doc.get(BAYS):
      slots[k] = [resolve(b, vendor, types) for b in doc[BAYS]]
      c["typed_parent"] += int(any(slots[k]))
    if doc.get(TYPE) or any(b.get(TYPE) for b in doc.get(BAYS, ())):
      activity[k] = dict(sha=row["sha"], role=kind, explicit=fingerprint(doc), prior=bool(prior["task"]))
    information[k] = [len(doc.get(BAYS, [])), int(bool(doc.get(TYPE))), fields]
  out, coverage = compare(slots, modules, {k: context[k]["kind"] for k in slots})
  for link in out:
    owners = [link["parent"], link["child"], *link["witnesses"]]
    check(len({context[t]["component"] for t in owners}) == 1, "Relationship leaked across groups")
  return dict(
    phase=phase,
    observations=fingerprint(information),
    counts=dict(counts),
    active=activity,
    failures=fail,
    coverage=coverage,
    connections=out,
    classes=len({context[k]["component"] for k in activity}),
    product_release=False,
    issued=0,
  ), round(monotonic() - start, 6)


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("mode", choices=("freeze", *PHASES))
  parser.add_argument("--method")
  parser.add_argument("--permit")
  parser.add_argument("--jobs", type=int, choices=range(1, 10), default=6)
  a = parser.parse_args()
  w = a.home.resolve()
  doc = policy()
  p = w / "scope.json"
  if a.mode == "freeze":
    reg.restore(w, COHORT)
    pinned(w / "before.json", PRIOR)
    print(dump(p, doc))
    return
  check(a.method and pinned(p, a.method) == doc, "Method changed")
  index = PHASES.index(a.mode)
  if index:
    previous = pinned(w / (PHASES[index - 1] + ".json"), a.permit)
    check(previous["method"] == a.method and previous["phase"] == PHASES[index - 1], "Invalid release order")
  else:
    check(not a.permit, "No parent expected")
  v, t = probe(w, a.mode, a.jobs)
  check(policy() == doc, "Assessment changed")
  ref = dump(w / (a.mode + ".json"), dict(method=a.method, permit=a.permit, **v))
  dump(w / (a.mode + "-clock.json"), dict(estimate=ref, seconds=t, jobs=a.jobs))
  print(ref, v["coverage"], v["counts"], flush=True)


if __name__ == "__main__":
  main()
