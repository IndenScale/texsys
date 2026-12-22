"""Seal configuration membership before cell selection. No product name enters an evaluator."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from posixpath import normpath
import re
import sys
import tarfile
from time import monotonic
import unicodedata

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path.insert(0, str(TOOLS / "collection"))
import assemble as incumbent  # noqa:E402
from assemble import check, read, fingerprint, dump, file_sha, traced  # noqa:E402
from file_policy import cluster  # noqa:E402

ARCHIVE = "sha256:d9fab55f86c1c6459b1008c0abe54b1c36c492dd931d342aba56912a8f64cb4a"
COMMIT = "2eae1fafaf7f55ac60918b6fdefafbb1fdd3b18b"
PRIOR = "sha256:b040d34f2d4c67b9813361825856491b257c50a1f52806d0a00e4bf09ba4a642"
COMPILER = "sha256:14f36fbeab12caf58a9daa95c7c789c551c19776556a56eb1f62a020d48604ad"
NATIVE = "sha256:81fdea19ebc5372d05fdcd32a5aceabc8fce2e7b3659aa0db8e342a1797e9e3f"
PHASES = ("dev", "first", "second")
TYPES = ("port_config.ini", "hwsku.json", "platform.json")


def pinned(path, pin):
  check(pin and path.is_file() and not path.is_symlink() and file_sha(path) == pin, "Changed input " + path.name)
  return cluster.read(path)


def supplier(name):
  key = re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKC", name).casefold())
  check(key, "Unknown supplier key")
  return key


def collect(w):
  archive = w / "hardware-ports.tar.gz"
  check(file_sha(archive) == ARCHIVE, "Unknown build archive")
  prefix = "sonic-buildimage-" + COMMIT + "/"
  static = defaultdict(list)
  common = defaultdict(list)
  with tarfile.open(archive, "r:gz") as repo:
    members = {}
    for f in repo:
      check(f.name == prefix[:-1] or f.name.startswith(prefix), "Wrong source commit")
      name = f.name[len(prefix) :]
      if name.startswith("device/") or name.endswith("/sonic-config-engine/portconfig.py"):
        check(name not in members and normpath(name) == name, "Unstable archive name")
        members[name] = f

    def data(name):
      link = []
      while name in members and name not in link and len(link) < 12:
        f = members[name]
        link.append(name)
        if f.isreg():
          check(0 <= f.size <= 4 * 1024 * 1024, "Oversized input")
          return repo.extractfile(f).read(), link
        if not f.issym() or f.linkname.startswith("/"):
          break
        name = normpath(str(PurePosixPath(name).parent / f.linkname))
        if not name.startswith("device/"):
          break
      return None, link

    locked, _ = data("src/sonic-config-engine/portconfig.py")
    check(traced.lib.digest(locked) == NATIVE, "Different offline reader")
    with (w / "upstream.py.txt").open("xb") as out:
      out.write(locked)
    stats = Counter()
    for name in sorted(members):
      path = PurePosixPath(name)
      if path.name not in TYPES:
        continue
      stats[path.name] += 1
      value, chain = data(name)
      row = (name, value, dict(chain=chain, role=path.name))
      base = path.parts[1:3]
      if path.name == "platform.json" and len(path.parts) == 4:
        common[base].append(row)
      else:
        key = path.parts[1:4] if len(path.parts) >= 5 else (*base, "")
        static[key].append(row)
    check(stats == dict(zip(TYPES, (439, 226, 179), strict=True)), "Inventory changed")
  for platform in common:
    if not any(k[:2] == platform for k in static):
      static[(*platform, "")] = []
  for info, parts in sorted(static.items()):
    yield "ports", info, parts + common[info[:2]], None, None


def catalog(w):
  root = w.parent / "panel31"
  data = pinned(root / "index.json", PRIOR)
  for k, r in data["entries"].items():
    source = r["source"]
    if source["kind"] != "device":
      continue
    name = source["member"]
    folder = PurePosixPath(name)
    check(folder.parts[0] == "device-types" and len(r["files"]) == 1, "Unknown catalog structure")
    (file,) = r["files"]
    path = root / "originals" / r["batch"] / k / file
    check(not path.is_symlink() and file_sha(path) == source["seal"] == r["files"][file]["sha"], "Catalog drift")
    yield (
      "declaration",
      (folder.parts[1], folder.stem),
      [(name, path.read_bytes(), dict(role="template", chain=[name]))],
      k,
      r["phase"],
    )


def assign(rows):
  parents = {}

  def find(k):
    parents.setdefault(k, k)
    while parents[k] != k:
      parents[k] = parents[parents[k]]
      k = parents[k]
    return k

  def join(a, b):
    a, b = find(a), find(b)
    if a != b:
      parents[max(a, b)] = min(a, b)

  for k, r in sorted(rows.items()):
    join(k, "m/" + supplier(r["identity"][0]))
    for f in r["files"].values():
      join(k, "f/" + f["sha"])
  blocks = defaultdict(list)
  for k in sorted(rows):
    blocks[find(k)].append(k)
  sizes = defaultdict(Counter)
  for members in sorted(blocks.values(), key=lambda a: (-len(a), fingerprint(a))):
    tag = fingerprint(members)
    source = "ports" if any(rows[k]["kind"] == "ports" for k in members) else "catalog"
    if any(rows[k]["earlier"] == "dev" for k in members):
      phase = "dev"
    else:
      phase = min(PHASES[1:], key=lambda v: sizes[source][v])
    sizes[source][phase] += len(members)
    for k in members:
      rows[k].update(phase=phase, component=tag)


def materialize(w):
  from itertools import chain

  t = monotonic()
  root = w / "originals"
  root.mkdir()
  cases = {}
  contents = {}
  for kind, identity, items, prior, phase in chain(collect(w), catalog(w)):
    key = "P" + fingerprint([kind, identity, prior])[7:31]
    check(key not in cases and items, "Unexpected object")
    units = {}
    missing = []
    for name, body, details in items:
      if body is None:
        missing.append(name)
        continue
      sha = traced.lib.digest(body)
      check(contents.setdefault(sha, body) == body, "Identity conflict")
      units["file%03d" % len(units)] = dict(sha=sha, member=name, bytes=len(body), **details)
    cases[key] = dict(kind=kind, identity=list(identity), prior=prior, earlier=phase, files=units, missing=missing)
  assign(cases)
  batches = {}
  stats = defaultdict(Counter)
  for phase in PHASES:
    for kind in ("ports", "declaration"):
      keys = sorted(k for k, v in cases.items() if v["phase"] == phase and v["kind"] == kind)
      stats[phase][kind] = len(keys)
      for i in range(0, len(keys), 750):
        label = f"{phase}-{kind}-{i // 750:03d}"
        batch = keys[i : i + 750]
        batches[label] = batch
        for k in batch:
          folder = root / label / k
          folder.mkdir(parents=True)
          cases[k]["batch"] = label
          for n, r in cases[k]["files"].items():
            with (folder / n).open("xb") as f:
              f.write(contents[r["sha"]])
  check(sum(r["declaration"] for r in stats.values()) == 18109, "Omitted devices")
  meta = dict(
    format="texsys.port.inventory/1",
    catalog=PRIOR,
    archive=ARCHIVE,
    commit=COMMIT,
    reader=NATIVE,
    membership=file_sha(Path(__file__)),
    protocol=file_sha(HERE / "protocol.md"),
    stats=dict(stats),
    batches=batches,
    entries=cases,
  )
  key = dump(w / "population.json", meta)
  dump(
    w / "preparation.json",
    dict(
      input=key,
      seconds=round(monotonic() - t, 6),
      files=len(contents),
      bytes=sum(len(v) for v in contents.values()),
      manual_seconds=None,
    ),
  )
  print(key, dict(stats), flush=True)


def confirm(raw, rows, group):
  check(not raw.is_symlink() and {f.name for f in raw.iterdir()} == set(group), "Different groups")
  for k in group:
    path = raw / k
    check(
      not path.is_symlink()
      and {p.name: file_sha(p) for p in path.iterdir() if not p.is_symlink()}
      == {name: f["sha"] for name, f in rows[k]["files"].items()}
      and not any(p.is_symlink() for p in path.iterdir()),
      "Different input",
    )


def run(w, pin):
  start = monotonic()
  m = pinned(w / "population.json", pin)
  check(
    m["membership"] == file_sha(Path(__file__))
    and m["protocol"] == file_sha(HERE / "protocol.md")
    and m["catalog"] == PRIOR
    and m["archive"] == ARCHIVE
    and fingerprint(incumbent.freeze()) == COMPILER,
    "Registration changed",
  )
  reports = {}
  for name, group in m["batches"].items():
    t = monotonic()
    raw = w / "originals" / name
    confirm(raw, m["entries"], group)
    output = w / "baseline" / name
    try:
      built = incumbent.build(raw, output, engine=COMPILER, workers=2)
      incumbent.verify(raw, output, built["receipt"])
      visible = read(output / "run/index.json")
      rows = visible["groups"]
      check(rows.keys() == set(group), "Group missing")
      data = dict(
        issued=built["receipt"], content=built["content"], summary=built["summary"], groups=rows, tasks=visible["tasks"]
      )
    except Exception as e:
      data = dict(
        error=type(e).__name__,
        diagnosis=str(e)[:384],
        groups={k: dict(admission="error", issues=["batch_error"], tasks=[]) for k in group},
      )
    confirm(raw, m["entries"], group)
    reports[name] = dump(
      w / "original" / (name + ".json"),
      dict(batch=name, population=pin, compiler=COMPILER, seconds=round(monotonic() - t, 6), **data),
    )
    print(name, len(group), "sealed", round(monotonic() - t, 4), flush=True)
  check(
    pinned(w / "population.json", pin) == m and fingerprint(incumbent.freeze()) == COMPILER, "Source or tools changed"
  )
  print(
    dump(
      w / "original.json",
      dict(compiler=COMPILER, population=pin, shards=reports, seconds=round(monotonic() - start, 6)),
    ),
    flush=True,
  )


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("--input")
  args = a.parse_args()
  (run(args.home.resolve(), args.input) if args.input else materialize(args.home.resolve()))
