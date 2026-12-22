"""Bind a batch of authenticated spacing fields to the common compiler and preserve the raw project population."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
APP = ROOT / "tools/environment_factory/stock"
sys.path.insert(0, str(APP))
import cut_study as study  # noqa:E402
import cluster  # noqa:E402
from cluster import seal, read, file_sha, check, fingerprint, traced  # noqa:E402

READER = "sha256:acf87020d1c9254175609957bacf03f409daa1f05df9272721c7c5c7d62c78c9"
KNOWN = dict(
  archived="sha256:99bd09aef1da5f94b3599d606ab1ff2225ac585a1b3f9031e428b115b457fe74",
  dev="sha256:77510fd6df2387df65f04d5b3b44725cf80c42599c8f8787c9d5a22252ab25cc",
)
PHASES = (*KNOWN, "first", "second")


def signed(f, stamp):
  check(f.is_file() and not f.is_symlink() and file_sha(f) == stamp, "Input changed: " + f.name)
  return read(f)


def policy(w):
  rules = signed(w / "cuts/reader.json", READER)
  check(all(file_sha(ROOT / name) == pin for name, pin in rules["programs"].items()), "Changed extraction")
  return dict(
    format="texsys.clearance.method/1",
    reader=READER,
    engine=cluster.Group(study, {}, w / "empty").engine,
    programs={
      str(p.relative_to(ROOT)): file_sha(p) for p in (Path(__file__), Path(cluster.__file__), APP / "test_cut_study.py")
    },
    known=KNOWN,
  )


def sources(w, phase, receipt):
  check(phase in PHASES and (phase not in KNOWN or receipt == KNOWN[phase]), "Unregistered spacing map")
  rules = signed(w / "cuts/reader.json", READER)
  obj = signed(w / "cuts" / (phase + ".json"), receipt)
  check(obj["reader"] == READER and obj["phase"] == phase, "Wrong phase")
  historical = phase == "archived"
  home = w.parent / "links32" if historical else w
  phases = rules["archived"] if historical else {phase: None}
  check(phases.keys() == obj["inputs"].keys(), "Missing lineage")
  if not historical:
    control = signed(w / "traces.json", rules["current"])
    pool = signed(w / "pool.json", control["pool"])
    check(control["policy"] == rules["reader"], "Incompatible projection")
  items = {}
  joins = {}
  for p, t in phases.items():
    refs = obj["inputs"][p]
    if historical:
      archive = signed(home / "sheets" / (p + ".json"), t)
      check(refs == dict(native=archive["native"], trace=archive["geometry"]), "Changed archive")
    else:
      check(refs["trace"] == control["phases"][p], "Changed trace")
    trace = signed(home / "geometry" / (p + ".json"), refs["trace"])
    profiles = signed(home / "profiles" / (p + ".json"), refs["native"])
    check(
      trace["native"] == refs["native"]
      and trace["phase"] == profiles["phase"] == p
      and profiles["records"].keys() == trace["records"].keys(),
      "Unverified inputs",
    )
    for k, r in trace["records"].items():
      if r["status"] != "pass":
        continue
      check(k not in joins, "Duplicate across groups")
      row = obj["records"][k]
      check(
        row["source"] == k
        and row["part"] == p
        and row["witness"] == profiles["records"][k]["record"]
        and row["prior"] == r["audit"]["contract"] == fingerprint(r["facts"]),
        "Changed profile",
      )
      joins[k] = row["status"]
      if row["status"] != "pass":
        continue
      audit = row["verification"]
      facts = row["facts"]
      check(
        audit["record"] == fingerprint(facts)
        and audit["mask"] == fingerprint(r["facts"]["rows"])
        and [u["exclusions"] for u in audit["orientations"]] == [fingerprint(x) for x in facts["forbidden"]],
        "Stale clearance",
      )
      items[k] = traced.material(
        study.SCOPE["family"],
        k,
        "clearance",
        facts,
        READER,
        dict(record=row["witness"], prior=row["prior"], comparison=audit),
      )
  check(joins.keys() == obj["records"].keys(), "Exclusion field unaccounted")
  if historical:
    return items, {}, joins
  index = {}
  for key, entry in pool["entries"].items():
    if entry["phase"] != phase:
      continue
    boards = set(profiles["paths"].get(key, {}).values())
    index[key] = dict(
      acquired=entry["download"] == "acquired",
      files=bool(entry["files"]),
      component=entry["component"],
      boards=len(boards),
      projected=sum("warning" in trace["records"][b] for b in boards),
      profiles=len(boards & joins.keys()),
      sources=sorted(boards & items.keys()),
    )
  check({k for r in index.values() for k in r["sources"]} == items.keys(), "Stray profile")
  return items, index, joins


def group(w, phase, receipt, method):
  items, index, joins = sources(w, phase, receipt)
  g = cluster.Group(study, items, w / "cuts/release" / phase, method["engine"])
  return g, index, joins


def compile_batch(w, phase, receipt, token):
  config = signed(w / "cuts/policy.json", token)
  check(policy(w) == config, "Changed program")
  begin = monotonic()
  g, index, joins = group(w, phase, receipt, config)
  print(phase, len(g.items), g.engine, flush=True)
  stamp = g.assemble()
  entries = stamp["entries"]
  for r in index.values():
    r["issued"] = [k for k in r["sources"] if entries[k].get("task")]
  columns = ("acquired", "files", "boards", "projected", "profiles", "sources", "issued")
  cohort = dict(total=len(index), **{c: sum(bool(r[c]) for r in index.values()) for c in columns})
  check(policy(w) == config and file_sha(w / "cuts" / (phase + ".json")) == receipt, "Program or data drift")
  out = dict(
    format="texsys.clearance.release/1",
    phase=phase,
    reader=READER,
    policy=token,
    fields=receipt,
    group=stamp,
    projects=index,
    coverage=cohort,
    status=dict(Counter(joins.values())),
  )
  mark = seal(w / "cuts/release" / (phase + ".json"), out)
  print(mark, stamp["summary"], cohort, round(monotonic() - begin, 4), flush=True)
  check(not stamp["summary"].get("admission", {}).get("error"), "Compiler errors")


def reopen(w, phase, pin, method):
  config = signed(w / "cuts/policy.json", method)
  check(config == policy(w), "Changed method")
  card = signed(w / "cuts/release" / (phase + ".json"), pin)
  check(card["phase"] == phase and card["policy"] == method, "Wrong release")
  g, index, joins = group(w, phase, card["fields"], config)
  g.restored(card["group"])
  return g, card


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--fields")
  p.add_argument("--policy")
  args = p.parse_args()
  w = args.home.resolve()
  if args.phase == "freeze":
    print(seal(w / "cuts/policy.json", policy(w)))
  else:
    compile_batch(w, args.phase, args.fields or KNOWN.get(args.phase), args.policy)
