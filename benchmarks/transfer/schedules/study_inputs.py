"""Shared material routing, lineage and coverage over all registered publications."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
from time import monotonic
import sys
import tomllib
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capture  # noqa:E402
from capture import PHASES, check, file_sha, read  # noqa:E402
import route_claims as routing  # noqa:E402
from route_claims import fingerprint, STUDIES  # noqa:E402
import cluster  # noqa:E402
from cluster import seal  # noqa:E402

SENSOR = "sha256:30d91b64420c482367555f3e6807e676e11a8a9fb74cf3b50508bd9d5daf206b"
DEV = "sha256:a01ac86079368d1c4d93c9c881b8ec6bc8702af04d9448bc7101782d7bbf56bd"
REGISTRY = HERE.parent / "provenance/indexes.toml"


def verified(w, phase, observation):
  file = w / "readings" / (phase + ".json")
  check(
    phase in PHASES and observation and file_sha(file) == observation and (phase != "dev" or observation == DEV),
    "Unregistered measurements",
  )
  data = read(file)
  check(
    data["phase"] == phase
    and data["probe"] is True
    and data["source"] == capture.PIN
    and data["engine"] == SENSOR == fingerprint(data["method"])
    and data["method"] == capture.lock(),
    "Unregistered decoder",
  )
  publication = capture.current(w, phase)
  check(data["records"].keys() == publication["records"].keys(), "Missing publication")
  return data, publication


def prepare(w, phase, observation):
  data, publication = verified(w, phase, observation)
  sources = {}
  obligations = {name: {} for name in STUDIES}
  policy = routing.path_pin()
  for k, r in publication["records"].items():
    part = data["records"][k]
    if r["source"]:
      file = capture.file(w, phase, k, r)
      check(not file.is_symlink() and file_sha(file) == r["source"], "Unverified input document")
    material, views, blocked = routing.route(k, r, part, SENSOR, policy)
    for name, items in material.items():
      check(items.keys().isdisjoint(obligations[name]), "Duplicated assertion")
      obligations[name].update(items)
    sources[k] = dict(
      group=r["group"],
      identity=r["identity"],
      pages=r.get("pages", []),
      source=r["source"],
      canonical=r["canonical"],
      previous=len(r["incumbent"]["tasks"]),
      duty_read=r["duty"]["status"] == "pass",
      added=r["added"],
      transfer=r["receipt"],
      state=part["status"],
      reason=part["reason"],
      claims=views,
      withheld=blocked,
    )
  return obligations, sources, publication["devices"]


def coverage(sources, entries):
  groups = {}
  for group in sorted({v["group"] for v in sources.values()}):
    within = {k: r for k, r in sources.items() if r["group"] == group}

    def keys(f):
      return {k for k, r in within.items() if f(k, r)}

    eligible = keys(lambda k, r: bool(r["claims"]))
    issued = keys(lambda k, r: any(entries[tag].get("task") for tag in r["claims"] if tag in entries))
    # Include non-canonical entrance aliases as linked, never as an extra signed material.
    linked = keys(lambda k, r: r["canonical"] in issued)
    baseline = keys(lambda k, r: r["previous"])
    ready = keys(lambda k, r: r["duty_read"])

    def ids(q, s=within):
      return {s[k]["identity"] for k in q}

    stages = dict(
      attempted=set(within),
      received=keys(lambda k, r: r["source"]),
      originals=keys(lambda k, r: r["canonical"] == k),
      mixed=baseline,
      topology_read=ready,
      observed=keys(lambda k, r: r["state"] == "pass"),
      unique_witnessed=eligible,
      issued=issued,
      linked=linked,
      prior_or_current=linked | baseline,
      additional=linked - baseline,
    )
    row = {name: dict(inputs=len(q), identities=len(ids(q))) for name, q in stages.items()}
    row["identities_added"] = len(ids(linked) - ids(baseline))
    row["transfer_failures"] = dict(Counter(s["transfer"] for s in within.values() if not s["source"]))
    row["reader_failures"] = dict(Counter(s["reason"] for s in within.values() if s["source"] and s["reason"]))
    row["membership"] = {k: sorted(name for name, v in stages.items() if k in v) for k in within}
    groups[group] = row
  return groups


def name_links(w, sources, linked, entries):
  registry = w.parent / "panel31/index.json"
  index = tomllib.loads(REGISTRY.read_text())["index"]
  check(file_sha(registry) == index, "Unpinned model directory")
  folders = read(registry)["entries"]
  table = {}
  for k, doc in sources.items():
    if doc["group"] != "equipment":
      continue
    table[k] = {c["scope"][1]: tag for tag, c in doc["claims"].items() if c["fact"]["kind"] == "equipment"}
  summary = Counter()
  results = {}
  for key, member in linked.items():
    summary["members"] += 1
    original = member["documents"]
    if not original:
      continue
    summary["linked"] += 1
    found = sorted(k for k in original if sources[k]["source"])
    if not found:
      continue
    summary["received"] += 1
    touched = sorted(set(sources[k]["canonical"] for k in found if table.get(sources[k]["canonical"])))
    if not touched:
      continue
    summary["with_columns"] += 1
    item = folders[key]
    check(len(item["files"]) == 1, "Unrecognized catalogue item")
    name, meta = next(iter(item["files"].items()))
    f = registry.parent / "originals" / item["batch"] / key / name
    check(
      f.name in ("f000.yaml", "f000.yml")
      and not f.is_symlink()
      and file_sha(f) == member["source"] == meta["sha"]
      and f.stat().st_size <= 2**20,
      "Wrong model declaration",
    )
    value = yaml.load(f.read_bytes(), Loader=yaml.CSafeLoader)
    requested = {
      field: value[field] for field in ("model", "part_number") if type(value.get(field)) is str and value[field]
    }
    # Retain exact case and every prefix, suffix and separator. A lexical match never establishes ordered configuration.
    refs = [
      dict(document=k, field=field, claim=table[k][v])
      for field, v in requested.items()
      for k in touched
      if v in table[k]
    ]
    owners = {r["claim"] for r in refs}
    state = "unmatched" if not refs else "ambiguous" if len(owners) != 1 else "same_text"
    summary[state] += 1
    if state == "same_text" and entries[next(iter(owners))].get("task"):
      summary["same_text_executable"] += 1
    results[key] = dict(
      source=meta["sha"], identifiers=fingerprint(requested), status=state, documents=touched, references=refs
    )
  return dict(index=index, counts=dict(summary), trace=results)


def instantiate(w, phase, name, observed, engine=None):
  groups, sources, devices = prepare(w, phase, observed)
  return cluster.Group(STUDIES[name], groups[name], w / "release" / name / phase, engine), sources, devices


def issue(w, phase, name, observed, engine=None, policy=None):
  start = monotonic()
  group, sources, devices = instantiate(w, phase, name, observed, engine)
  elapsed = monotonic() - start
  print("eligible", name, phase, len(group.items), flush=True)
  record = group.assemble()
  entries = record["entries"]
  root = group.home.parent
  summary = coverage(sources, entries)
  matches = name_links(w, sources, devices, entries) if name == "dualfeed" else None
  results = dict(
    format="texsys.power.duties/1",
    name=name,
    phase=phase,
    policy=policy,
    sensor=SENSOR,
    routing=routing.path_pin(),
    method=file_sha(Path(__file__)),
    observed=observed,
    previous=capture.PIN,
    group=record,
    coverage=summary,
    inputs=sources,
    catalogue=matches,
  )
  destination = root / (phase + ".json")
  pin = seal(destination, results)
  if not (root / (phase + "-timing.json")).exists():
    seal(
      root / (phase + "-timing.json"),
      dict(receipt=pin, binding_s=round(elapsed, 5), total_s=round(monotonic() - start, 5)),
    )
  print(pin, name, phase, record["summary"], flush=True)


def sources(w, phase, name, pin, policy=None, engine=None):
  file = w / "release" / name / (phase + ".json")
  check(pin and file_sha(file) == pin, "Unregistered release")
  result = read(file)
  check(
    (
      result["phase"],
      result["name"],
      result["sensor"],
      result["routing"],
      result["method"],
      result["previous"],
      result["policy"],
    )
    == (
      phase,
      name,
      SENSOR,
      routing.path_pin(),
      file_sha(Path(__file__)),
      capture.PIN,
      policy if phase != "dev" else None,
    ),
    "Release drift",
  )
  stamp = result["group"]
  group, records, devices = instantiate(w, phase, name, result["observed"], stamp["engine"])
  check(not engine or group.engine == engine, "Changed model")
  check(
    result["inputs"] == records and result["coverage"] == coverage(records, stamp["entries"]),
    "Missing observation history",
  )
  if name == "dualfeed":
    check(result["catalogue"] == name_links(w, records, devices, stamp["entries"]), "Changed product match")
  check(group.selection == stamp["selection"], "Modified obligations")
  return group, stamp


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("study", choices=STUDIES)
  a = p.parse_args()
  issue(a.home.resolve(), "dev", a.study, DEV)
