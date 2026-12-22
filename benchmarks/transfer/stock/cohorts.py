"""Group all attempted sources before deriving features. Never extract an upstream path."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv  # noqa:E402
import retrieve as wire  # noqa:E402
from inventory import acq, check, read, sign, file_sha  # noqa:E402
import partition_links as ingest  # noqa:E402
from partition_links import reader  # noqa:E402


def identities(plan, entries, old, prior):
  owners = {k.split("/")[0] for k in old}
  seen = {f["sha"] for r in prior.values() for f in r["files"].values()}
  seen.update(r["source"] for r in prior.values() if r["source"])
  paths = {loc[0].split("/")[0] for v in plan["excluded"].values() for loc in v}
  links = defaultdict(set)
  fixed = set()
  for uid, r in entries.items():
    k = r["key"]
    owner = k.split("/")[0]
    names = {loc[0] for loc in plan["projects"][k]}
    dirs = {n.split("/")[0] for n in names}
    signatures = {f["sha"] for f in r["files"].values()}
    if r["source"]:
      signatures.add(r["source"])
    tokens = links[uid]
    tokens.add(("owner", owner))
    tokens.update(("bytes", s) for s in signatures)
    tokens.update(("guide", s) for s in names)
    tokens.update(("tree", s) for s in dirs)
    if owner in owners or paths & dirs or signatures & seen:
      fixed.add(uid)
  return reader.assign(links, fixed)


def admitted(w, pin):
  plan = inv.verify(w, wire.REGISTER)
  src = w / "projects.json"
  check(file_sha(src) == pin, "Unregistered acquisitions")
  d = read(src)
  check(
    d["program"] == file_sha(Path(wire.__file__))
    and d["selection"] == wire.REGISTER
    and d["kind"] == "projects"
    and plan["projects"].keys() == d["items"].keys(),
    "Changed denominator",
  )
  check(Counter(r["status"] for r in d["items"].values()) == d["summary"], "Download status drift")
  return plan, d["items"]


def observe(w, item):
  k, info = item
  check(wire.checked(w, k) == info, "Wrong acquisition")
  r = dict(key=k, kind="projects", download=info["status"], source=info.get("sha"), batch=None)
  if info["status"] != "acquired":
    return dict(**r, status="unavailable", files={}, licenses=[], skipped={})
  return dict(**r, **reader.examine(acq.location(w, "projects", k)[1], "projects"))


def program():
  return {
    p.name: file_sha(p) for p in (Path(__file__), Path(reader.__file__), Path(ingest.__file__), Path(wire.__file__))
  }


def split(w, plan, rows):
  old, _ = inv.previous(w)
  mapping = identities(plan, rows, old, read(w.parent / "links32/pool.json")["entries"])
  return reader.shards(
    {
      u: dict(
        **{k: v for k, v in r.items() if k not in ("component", "prior_component", "phase", "batch")},
        batch=None,
        **mapping[u],
      )
      for u, r in rows.items()
    }
  )


def verify(w, pin, stages=reader.PHASES):
  file = w / "pool.json"
  check(pin and file_sha(file) == pin, "Unregistered pool")
  doc = read(file)
  check(doc["scripts"] == program() and doc["selection"] == wire.REGISTER, "Reader changed")
  plan, inputs = admitted(w, doc["projects"])
  entries = doc["entries"]
  check(len(entries) == len(inputs) and set(entries) == {reader.unit(k) for k in inputs}, "Missing source")
  check(split(w, plan, entries) == entries, "Split drift")
  root = w / "originals"
  check(root.is_dir() and not root.is_symlink(), "Missing raw materials")
  expected = {}
  for uid, r in entries.items():
    k = r["key"]
    check(uid == reader.unit(k) and k in inputs, "Source identity changed")
    if r["phase"] not in stages:
      continue
    check(
      wire.checked(w, k) == inputs[k] and r["download"] == inputs[k]["status"] and r["source"] == inputs[k].get("sha"),
      "Unexpected transfer",
    )
    for f, v in r["files"].items():
      expected[Path(r["batch"]) / uid / f] = v["sha"]
  actual = {}
  for batch in root.iterdir():
    check(not batch.is_symlink() and batch.is_dir() and batch.name.split("-")[0] in reader.PHASES, "Unknown batch")
    if batch.name.split("-")[0] not in stages:
      continue
    for f in batch.rglob("*"):
      check(not f.is_symlink(), "Nonlocal media")
      if not f.is_dir():
        actual[f.relative_to(root)] = file_sha(f)
  check(actual == expected, "Changed projection")
  return doc


def run(w, pin, workers=4):
  t = monotonic()
  plan, inputs = admitted(w, pin)
  check(not (w / "originals").exists(), "Choose a fresh directory")
  with ThreadPoolExecutor(workers) as jobs, TemporaryDirectory(dir=w) as tmp:
    rows = {reader.unit(r["key"]): r for r in jobs.map(lambda item: observe(w, item), inputs.items())}
    check(len(rows) == len(inputs), "Identity collision")
    entries = split(w, plan, rows)
    t1 = monotonic()
    target = Path(tmp) / "originals"
    target.mkdir()
    list(jobs.map(lambda item: ingest.project(w, target, item), entries.items()))
    target.rename(w / "originals")
  t2 = monotonic()
  stamp = sign(
    w / "pool.json",
    dict(
      format="texsys.hardware-projects/1",
      scripts=program(),
      selection=wire.REGISTER,
      projects=pin,
      entries=entries,
      members={},
    ),
  )
  verify(w, stamp)
  times = dict(
    pool=stamp,
    workers=workers,
    read_seconds=round(t1 - t, 6),
    rebuild_seconds=round(t2 - t1, 6),
    verify_seconds=round(monotonic() - t2, 6),
  )
  print(stamp, sign(w / "partition-clock.json", times), dict(Counter(r["phase"] for r in entries.values())), times)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  run(a.home.resolve(), a.pin)
