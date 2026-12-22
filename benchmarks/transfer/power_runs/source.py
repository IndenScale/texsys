"""Materialize anonymous group and run boundaries only. Never execute input files."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
from time import perf_counter
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import catalog as c  # noqa:E402
from catalog import file_sha, check, load, save, DEV  # noqa:E402
from panel import tracked  # noqa:E402

PIN = "sha256:b801fde62154eb0aa0232d283515843309116ade2a6b68f4c0e80c8f821b5b80"
FIRST = {"t50", "i30", "i31", "i41", "i50"}


def split(k):
  return "dev" if k in DEV else "first" if k in FIRST else "second"


def token(value):
  return hashlib.sha256(("texsys.power.20/" + value).encode()).hexdigest()[:24]


def inputs(home):
  f = home / "full.json"
  check(file_sha(f) == PIN, "Different roster")
  table = load(f)
  check(table["method"] == file_sha(Path(c.__file__)) and table["releases"] == c.REPOS, "Catalogue changed")
  batches = {}
  for k, pin in sorted(table["source"].items()):
    p = home / (k + "-index.json")
    check(file_sha(p) == pin, "Replaced tree")
    d = load(p)
    check(d["key"] == k and d["split"] == ("dev" if k in DEV else "reserve"), "Batch changed")
    groups = {}
    for title, parts in sorted(d["projects"].items()):
      key = "G" + token(k + "/" + title)
      files = {}
      if parts["profile"]:
        files["system.json"] = parts["profile"]
      trials = set()
      for path, oid in sorted(parts["files"].items()):
        file = Path(path)
        if k.startswith("i") and file.parent.name == "ranging":
          continue
        phase = "R" + token(file.parent.as_posix())
        target = f"{phase}/{file.name}"
        check(target not in files, "Repeated anonymous meter")
        files[target] = [path, oid]
        trials.add(phase)
      check(key not in groups, "Repeated scope")
      groups[key] = dict(path=title, files=files, samples=len(trials), profile=bool(parts["profile"]))
    batches[k] = dict(split=split(k), tree=d["tree"], system_count=d["systems"], subjects=groups)
  return dict(
    format="texsys.power.cohort/1",
    source=PIN,
    definition=file_sha(HERE / "protocol.md"),
    method=file_sha(Path(__file__)),
    batches=batches,
  )


def receive(home, config, k):
  entries = config["batches"][k]
  root = home / "repositories" / k
  name, commit = c.REPOS[k]
  blob = {n: oid for g in entries["subjects"].values() for n, oid in g["files"].values()}
  location = home / "inputs" / k
  start = perf_counter()

  def download(src):
    if blob:
      check(tracked(root, "mlcommons/" + name, commit, blob.__contains__) == blob, "Unexpected git checkout")
    receipts = {}
    for key, group in entries["subjects"].items():
      for alias, (n, oid) in group["files"].items():
        orig = root / n
        check(
          not orig.is_symlink() and orig.resolve().is_relative_to(root) and orig.stat().st_size <= 2**31,
          "Unsupported object",
        )
        content = orig.read_bytes()
        check(
          hashlib.sha1(b"blob " + str(len(content)).encode() + b"\x00" + content).hexdigest() == oid,
          "Raw object changed",
        )
        rel = key + "/" + alias
        p = src / rel
        if p.exists():
          check(not p.is_symlink() and p.is_file() and p.read_bytes() == content, "Earlier material differs")
        else:
          check(src != location, "Incomplete previous delivery")
          p.parent.mkdir(parents=True, exist_ok=True)
          p.write_bytes(content)
        receipts[rel] = dict(seal=file_sha(p), bytes=len(content))
    if blob:
      check(
        len(receipts) == len(blob)
        and {p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()} == receipts.keys(),
        "Incomplete delivery",
      )
    return receipts

  if location.exists() or not blob:
    manifest = download(location)
  else:
    with TemporaryDirectory(dir=home / "inputs") as tmp:
      scratch = Path(tmp) / "stage"
      manifest = download(scratch)
      scratch.rename(location)
  state = dict(
    split=entries["split"],
    systems=entries["system_count"],
    scopes=len(entries["subjects"]),
    runs=sum(v["samples"] for v in entries["subjects"].values()),
    profiles=sum(v["profile"] for v in entries["subjects"].values()),
    files=len(manifest),
    bytes=sum(x["bytes"] for x in manifest.values()),
  )
  output = dict(**state, manifest=manifest)
  pin = save(home / "receipts" / (k + ".json"), output)
  elapsed = round(perf_counter() - start, 4)
  cost = home / "cost" / (k + ".json")
  if not cost.exists():
    save(cost, dict(receipt=pin, seconds=elapsed, human_seconds=None))
  print(k, pin, state, round(elapsed, 2), flush=True)
  return k, dict(**state, digest=pin, cost=file_sha(cost))


def main(home, step):
  for f in ("inputs", "receipts", "cost"):
    (home / f).mkdir(exist_ok=True)
  registry = inputs(home)
  pin = save(home / "selection.json", registry)
  expected = Counter()
  for b in registry["batches"].values():
    expected[b["split"]] += len(b["subjects"])
  print(pin, dict(expected), flush=True)
  if step == "plan":
    return
  order = sorted((k for k in registry["batches"] if step == "all" or split(k) == step), key=lambda k: (split(k), k))
  with ThreadPoolExecutor(3) as pool:
    received = dict(pool.map(lambda k: receive(home, registry, k), order))
  info = dict(selection=pin, records=received)
  print(save(home / ("reception-" + step + ".json"), info), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["plan", "all", "dev", "first", "second"])
  a = p.parse_args()
  main(a.home.resolve(), a.phase)
