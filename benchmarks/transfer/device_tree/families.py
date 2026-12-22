"""Enumerate hardware metadata first. Do not open technical properties before cohort registration."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

import yaml

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path.insert(0, str(LAB / "mixed"))
import roster  # noqa:E402
from roster import lib, file_sha, digest, partition, write, read  # noqa:E402

check = lib.check
fingerprint = lib.fingerprint
ARCHIVE = "sha256:0d3173d3d5b7cb27f037b2ba4c03baf4c750f5522ceac5a720bf539ef9159491"
REV = "603bc3c75759ae59ead26d7e772f91157833a2e8"
TOOL = "10ba6d0cb38bc3d258775d27982f707599320085"
ENGINE = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
PLAN = "sha256:8015af89f51ceaf38664c1cbd1e91818a576bfbf0b21a2439de9557f1967e793"
BEFORE = {
  "mixed18/panel/pool.json": "sha256:6067d941ccd5b16cfcd935818dae75779636840dc95f8d294f71ae6f01a61afb",
  "bounds19/panel/selection.json": "sha256:c50c54d36c63d88fbc03348fe3b9fd163de0a7f8c055a84d2f5646c554d956c6",
}
STAGES = ("dev", "first", "second")
SEED = "texsys/devicetree/29/"
EXT = (".dts", ".dtsi", ".overlay")


def prior(work):
  for k, seal in BEFORE.items():
    check(file_sha(work / k) == seal, "Former roster changed")
  seen = {p.as_posix() for p in roster.previous()["zmk"]}
  for entry in read(work / "mixed18/panel/pool.json")["records"].values():
    if entry["kind"] == "zmk" and entry["split"] == "reserve":
      seen.add(Path(entry["info"]["path"]).relative_to("zmk").as_posix())
  for entry in read(work / "bounds19/panel/selection.json")["records"].values():
    if entry["kind"] == "zmk":
      seen.add(entry["info"]["member"])
  return seen


def registry(root):
  docs = {}
  targets = defaultdict(list)
  for path in sorted((root / "app/boards").rglob("*.zmk.yml")):
    name = path.relative_to(root).as_posix()
    row = yaml.safe_load(path.read_bytes())
    kind = row["type"]
    keys = "keys" in row.get("features", [])
    siblings = row.get("siblings") or []
    check(type(siblings) is list and all(type(k) is str and k for k in [row["id"], *siblings]), "Identity shape")
    docs[name] = dict(seal=file_sha(path), kind=kind, keys=keys, related=siblings, code=row["id"])
    if keys and kind in ("board", "shield"):
      targets[Path(name).parent.as_posix()].append(name)
  return docs, dict(targets)


def connect(vertices):
  linked = {}
  parents = {k: k for k in vertices}

  def parent(k):
    while parents[k] != k:
      parents[k] = parents[parents[k]]
      k = parents[k]
    return k

  for k, items in vertices.items():
    for tag in items:
      a = parent(k)
      b = parent(linked.setdefault(tag, k))
      parents[max(a, b)] = min(a, b)
  components = defaultdict(list)
  for k in vertices:
    components[parent(k)].append(k)
  return sorted(sorted(x) for x in components.values())


def inventory(directory, output=None):
  check(file_sha(HERE / "protocol.md") == PLAN, "Policy changed")
  source = directory / "corpus/zmk"
  package = directory / "corpus/zmk.tgz"
  check(file_sha(package) == ARCHIVE, "Changed upstream")
  roster.materialize(package, source, REV)
  docs, targets = registry(source)
  seen = prior(directory)
  families = {}
  identities = defaultdict(set)
  for path, names in targets.items():
    key = "Z" + digest(path.encode())[7:27]
    check(key not in families, "Family digest collision")
    base = source / path
    roles = {docs[name]["kind"] for name in names}
    check(len(roles) == 1, "Mixed hardware roles in one folder")
    for name in names:
      for identifier in [docs[name]["code"], *docs[name]["related"]]:
        identities[key].add("id/" + identifier)
    details = {}
    for file in sorted(base.rglob("*")):
      if not file.is_file() or not (file.suffix in (*EXT, ".keymap", ".h") or file.name.endswith(".zmk.yml")):
        continue
      relative = file.relative_to(base).as_posix()
      meta = partition.stream(file)
      if file.suffix in EXT:
        identities[key].add(meta["seal"])
      details[relative] = meta
    families[key] = dict(
      path=path,
      labels=names,
      kind=next(iter(roles)),
      seen=path in seen,
      composite=any(docs[k]["related"] for k in names),
      files=details,
    )
  assigned = {p: set() for p in STAGES}
  for cluster in connect(identities):
    paths = sorted(families[k]["path"] for k in cluster)
    stamp = fingerprint(paths)
    old = any(p in seen for p in paths)
    bucket = int(digest((SEED + stamp).encode())[7:9], 16)
    group = "dev" if old else ("first" if bucket < 128 else "second")
    for k in cluster:
      assigned[group] |= identities[k]
      families[k].update(component=stamp, phase=group)
  check(sum(map(len, assigned.values())) == len(set().union(*assigned.values())), "Non-disjoint metadata")
  summaries = {}
  for group in STAGES:
    rows = {k: v for k, v in families.items() if v["phase"] == group}
    summaries[group] = dict(
      families=len(rows),
      components=len({v["component"] for v in rows.values()}),
      documents=sum(len(v["files"]) for v in rows.values()),
      catalogue=sum(len(v["labels"]) for v in rows.values()),
      previously_used=sum(v["seen"] for v in rows.values()),
      siblings=sum(v["composite"] for v in rows.values()),
      roles=dict(Counter(v["kind"] for v in rows.values())),
    )
    if output:
      dest = output / group
      for k, v in rows.items():
        for name, member in v["files"].items():
          origin = source / v["path"] / name
          check(partition.stream(origin, dest / k / name) == member, "Input changed")
  return dict(
    format="texsys.devices.cohort/1",
    protocol=PLAN,
    entry=ENGINE,
    revision=REV,
    archive=ARCHIVE,
    code=file_sha(Path(__file__)),
    toolchain=TOOL,
    lock=file_sha(lib.HOME / "uv.lock"),
    baseline=BEFORE,
    known=sorted(seen),
    metadata=docs,
    records=families,
    stats=summaries,
  )


def verify(home, pin):
  dest = home / "roster.json"
  check(file_sha(dest) == pin, "Wrong cohort")
  pool = read(dest)
  check(
    pool["code"] == file_sha(Path(__file__))
    and pool["protocol"] == file_sha(HERE / "protocol.md") == PLAN
    and pool["archive"] == file_sha(home.parent / "corpus/zmk.tgz") == ARCHIVE
    and pool["lock"] == file_sha(lib.HOME / "uv.lock"),
    "Cohort support changed",
  )
  for stage in STAGES:
    expected = {
      key + "/" + name: v
      for key, entry in pool["records"].items()
      if entry["phase"] == stage
      for name, v in entry["files"].items()
    }
    check(partition.inventory(home / "originals" / stage)["entries"] == expected, "Incomplete sources")
  return pool


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--repeat")
  a = p.parse_args()
  work = a.home.resolve()
  if a.repeat:
    result = verify(work, a.repeat)
    check(result == inventory(work.parent), "Roster mismatch")
  else:
    check(not (work / "originals").exists(), "Do not replace a roster")
    result = inventory(work.parent, work / "originals")
    write(work / "roster.json", result)
    verify(work, file_sha(work / "roster.json"))
  print(len(result["metadata"]), len(result["known"]), result["stats"], file_sha(work / "roster.json"))
