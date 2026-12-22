"""Bind every reference, including a failed transfer, to a source-disjoint trial."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import acquire_links as acq  # noqa:E402
import register_links as reg  # noqa:E402
from register_links import check, read, file_sha, sign  # noqa:E402

sys.path.insert(0, str(reg.FACTORY / "linkage"))
import materials as reader  # noqa:E402


def fetch(home, kind, pin, selection):
  path = home / (kind + ".json")
  check(file_sha(path) == pin, "Acquisition changed")
  d = read(path)
  check(
    d["kind"] == kind
    and d["selection"] == acq.SELECTION
    and d["program"] == file_sha(Path(acq.__file__))
    and d["items"].keys() == selection[kind].keys(),
    "Unpaired acquisition",
  )
  check(Counter(m["status"] for m in d["items"].values()) == d["summary"], "Unexpected counts")
  return d["items"]


def tick(home, info):
  kind, key = info["kind"], info["key"]
  check(acq.checked(home, kind, key) == info, "Mismatched download")
  i = dict(key=key, kind=kind, download=info["status"], source=info.get("sha"), batch=None)
  if info["status"] != "acquired":
    return dict(**i, status="unavailable", files={}, licenses=[], skipped={})
  item = reader.examine(acq.location(home, kind, key)[1], kind)
  return {**i, **item}


def cohort(index, entries):
  previous, _ = reg.known()
  owners = {k.split("/")[0] for k in previous}
  fixed = set()
  links = defaultdict(set)
  locations = {}
  for uid, r in entries.items():
    key = r["key"]
    host = "repository/" + key if r["kind"] == "projects" else "document/" + key
    locations[uid] = host
    if r["kind"] == "projects":
      owner = index["projects"][key]["owner"]
      links[host].add(("owner", owner))
      if owner in owners:
        fixed.add(host)
    else:
      links[host].add(("link", key))
    if r["source"]:
      links[host].add(("bytes", r["source"]))
    links[host].update(("bytes", f["sha"]) for f in r["files"].values())
  members = {}
  for k, m in index["members"].items():
    ref = "member/" + k
    links[ref].update({("vendor", m["vendor"]), ("bytes", m["source"])})
    links[ref].update(("link", url) for url in m["urls"])
    check(all(k in index["documents"][url] for url in m["urls"]), "Orphan declaration")
  mapping = reader.assign(links, fixed)
  for uid, r in entries.items():
    r.update(mapping[locations[uid]])
  for k, m in index["members"].items():
    members[k] = dict(
      **mapping["member/" + k], kind=m["kind"], source=m["source"], documents=sorted(reader.unit(u) for u in m["urls"])
    )
    check(all(entries[z]["component"] == members[k]["component"] for z in members[k]["documents"]), "Split declaration")
  return reader.shards(entries), members


def project(home, tmp, item):
  uid, r = item
  if r["batch"] is None:
    return
  folder = tmp / r["batch"] / uid
  target = acq.location(home, r["kind"], r["key"])[1]
  data = reader.examine(target, r["kind"], folder)
  check(all(r[k] == v for k, v in data.items()) and file_sha(target) == r["source"], "Projection drift")


def code():
  return {p.name: file_sha(p) for p in (Path(__file__), Path(reader.__file__), HERE / "projection.md")}


def verify(home, pin, stages=reader.PHASES):
  path = home / "pool.json"
  check(pin and file_sha(path) == pin, "Unsigned pool")
  pool = read(path)
  check(pool["scripts"] == code() and pool["selection"] == acq.SELECTION, "Changed reader")
  index = reg.verify(home, acq.SELECTION)
  items = pool["entries"]
  originals = home / "originals"
  check(originals.is_dir() and not originals.is_symlink(), "Missing batch")
  expected = {}
  for kind in acq.KINDS:
    d = fetch(home, kind, pool["pins"][kind], index)
    for k, r in d.items():
      unit = reader.unit(k)
      check(unit not in expected, "Identity collision")
      expected[unit] = r
  check(items.keys() == expected.keys(), "Population changed")
  for uid, r in items.items():
    meta = expected[uid]
    check(
      r["key"] == meta["key"]
      and r["download"] == meta["status"]
      and r["source"] == meta.get("sha")
      and r["kind"] == meta["kind"]
      and reader.unit(r["key"]) == uid,
      "Ledger changed",
    )
    if r["phase"] not in stages:
      continue
    check(acq.checked(home, r["kind"], r["key"]) == meta, "Original changed")
  manifests = {
    Path(r["batch"]) / uid / f: m["sha"]
    for uid, r in items.items()
    if r["phase"] in stages
    for f, m in r["files"].items()
  }
  actual = {}
  for p in originals.iterdir():
    check(not p.is_symlink() and p.is_dir() and p.name.split("-")[0] in reader.PHASES, "Unexpected projection")
    if p.name.split("-")[0] not in stages:
      continue
    for f in p.rglob("*"):
      check(not f.is_symlink(), "Nonlocal media")
      if not f.is_dir():
        actual[f.relative_to(originals)] = file_sha(f)
  check(actual == manifests, "Projection modified")
  return pool


def run(home, pins, workers):
  t = monotonic()
  index = reg.verify(home, acq.SELECTION)
  check(reg.index(home) == index, "Source selection changed")
  items = [v for kind in acq.KINDS for v in fetch(home, kind, pins[kind], index).values()]
  check(not (home / "originals").exists(), "Refusing to replace originals")
  with ThreadPoolExecutor(workers) as jobs, TemporaryDirectory(dir=home) as tmp:
    records = {reader.unit(r["key"]): r for r in jobs.map(lambda m: tick(home, m), items)}
    check(len(records) == len(items), "Identity collision")
    entries, members = cohort(index, records)
    t1 = monotonic()
    print("registered", len(entries), len(members), round(t1 - t, 3), flush=True)
    target = Path(tmp) / "originals"
    list(jobs.map(lambda pair: project(home, target, pair), entries.items()))
    target.rename(home / "originals")
  t2 = monotonic()
  pool = dict(
    format="texsys.linked-pool/1", scripts=code(), selection=acq.SELECTION, pins=pins, entries=entries, members=members
  )
  pin = sign(home / "pool.json", pool)
  verify(home, pin)
  times = dict(
    pool=pin,
    read_seconds=round(t1 - t, 6),
    rebuild_seconds=round(t2 - t1, 6),
    verify_seconds=round(monotonic() - t2, 6),
    workers=workers,
  )
  print(pin, sign(home / "partition-clock.json", times), times)
  for p in reader.PHASES:
    print(p, dict(Counter(r["kind"] for r in [*entries.values(), *members.values()] if r["phase"] == p)))


if __name__ == "__main__":
  args = ArgumentParser(description=__doc__)
  args.add_argument("home", type=Path)
  for name in acq.KINDS:
    args.add_argument("--" + name, required=True)
  args.add_argument("--workers", type=int, choices=range(1, 9), default=4)
  a = args.parse_args()
  run(a.home.resolve(), {k: getattr(a, k) for k in acq.KINDS}, a.workers)
