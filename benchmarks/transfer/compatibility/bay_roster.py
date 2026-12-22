"""Isolate module/bay relationships without exposing individual examples to the design stage."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
from unicodedata import normalize
import sys
import re
import yaml
from networkx.utils import UnionFind

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dispatch"))
import admit as old  # noqa:E402
from admit import engine, inventory, check, dump, file_sha, fingerprint, pinned  # noqa:E402

BASELINE = "sha256:8f52055f3064d23c9a931be19ec7852d03e9d02370340ea34030b0b17f5f5525"
DEVICE = "sha256:4dcec1940da1943258eafd471674cb770491883885658a4ed8b0498abcb7d637"
MODULE = "sha256:16a8c0c1daf9d6cf2112a9b1f26056b3f8a0baea9f4f233ce214688d7adade68"
NETBOX = inventory.OLD["panel31/raw/netbox.tgz"]
PHASES = inventory.PHASES
SPLIT = 400
KINDS = {"module-bay-types": "bay", "device-types": "host", "module-types": "module"}


def closure(home):
  base = home.parent
  policy = pinned(base / "dispatch44/method.json", BASELINE)["policy"]
  check(policy == engine.policy(), "Changed baseline engine")
  return dict(
    format="texsys.bay-registration/1",
    baseline=BASELINE,
    policy=fingerprint(policy),
    devices=DEVICE,
    modules=MODULE,
    sources=NETBOX,
    files={
      p.name: file_sha(p)
      for p in [Path(__file__), Path(old.__file__), Path(inventory.__file__), HERE / "protocol.md", HERE / "before.py"]
    },
  )


def identifier(s):
  return re.sub(r"[\W_]+", "", normalize("NFKC", str(s)).casefold())


def tokens(raw, kind):
  # Conservative groups for separation, never consulted at scoring time.
  tags = set()
  try:
    doc = yaml.load(raw, Loader=yaml.CBaseLoader)
    if not isinstance(doc, dict):
      return tags, True
    if kind == "bay":
      values = [doc.get("slug"), doc.get("name")]
    else:
      if doc.get("manufacturer") and doc.get("model"):
        tags.add(("model", identifier(doc["manufacturer"]), identifier(doc["model"])))
      items = [doc, *doc.get("module-bays", [])]
      values = []
      for item in items:
        links = item.get("module_bay_types", [])
        if not isinstance(links, list):
          return tags, True
        values.extend(links)
    for val in values:
      if isinstance(val, str) and identifier(val):
        tags.add(("type", identifier(val)))
    return tags, False
  except (yaml.YAMLError, AttributeError, TypeError, ValueError, RecursionError):
    return tags, True


def assign(rows, data):
  graph = UnionFind(rows)
  seen = {}
  affected = set()
  unknown = set()
  for k, item in rows.items():
    tags, failed = tokens(data[k], item["kind"])
    tags.add(("sha", item["sha"]))
    for tag in sorted(tags):
      graph.union(k, seen.setdefault(tag, k))
      if tag[0] == "type":
        affected.add(k)
    if failed:
      unknown.add(k)
  units = []
  for group in graph.to_sets():
    tag = fingerprint(sorted(rows[k]["sha"] for k in group))
    label = "unreadable" if group & unknown else "related" if group & affected else "other"
    units.append((-len(group), tag, label, sorted(group)))
  sizes = defaultdict(Counter)
  counts = defaultdict(Counter)
  for negative, component, label, keys in sorted(units):
    phase = "dev" if label == "unreadable" else min(PHASES, key=lambda p: sizes[label][p])
    sizes[label][phase] -= negative
    counts[label][phase] += 1
    for k in keys:
      rows[k].update(component=component, phase=phase, layer=label)
  return dict(sizes=dict(sizes), components=dict(counts))


def make(home):
  start = monotonic()
  lock = closure(home)
  base = home.parent
  old_hosts = pinned(base / "planes43/population.json", DEVICE)["entries"]
  old_modules = pinned(base / "dispatch44/population.json", MODULE)["sources"]
  ids = {}
  for source, kind in ((old_hosts, "declaration"), (old_modules, "module")):
    for k, v in source.items():
      if v["kind"] != kind:
        continue
      (asset,) = v["files"].values()
      path = asset["member"]
      check(path not in ids, "Non-unique historical source")
      ids[path] = (k, asset["sha"])
  archive = base / "panel31/raw/netbox.tgz"
  check(not archive.is_symlink() and file_sha(archive) == NETBOX, "Archive drift")
  files = inventory.members(
    archive,
    inventory.NET,
    r"(?:device-types|module-types|module-bay-types)/[^/]+/[^/]+\.ya?ml|(?:tests/definitions_test\.py|schema/(?:components|modulebaytype|devicetype|moduletype)\.json)",
  )
  rows = {}
  data = {}
  for path, raw in sorted(files.items()):
    name = str(path)
    if path.parts[0] not in KINDS:
      dest = home / "schema" / (path.name + ".txt")
      dest.parent.mkdir(exist_ok=True)
      with dest.open("xb") as f:
        f.write(raw)
      continue
    k = "S" + fingerprint([lock["sources"], name])[7:31]
    sha = inventory.digest(raw)
    prior, saved = ids.pop(name, (None, None))
    kind = KINDS[path.parts[0]]
    check((prior is None and kind == "bay") or (prior and saved == sha and kind != "bay"), "Historical mismatch")
    check(k not in rows, "Input key collision")
    rows[k] = dict(member=name, sha=sha, bytes=len(raw), kind=kind, prior=prior)
    data[k] = raw
  check(not ids and file_sha(archive) == NETBOX, "Missing files or changed archive")
  split = assign(rows, data)
  shards = {}
  for phase in PHASES:
    keys = sorted(k for k, v in rows.items() if v["phase"] == phase)
    for i in range(0, len(keys), SPLIT):
      batch = f"{phase}-{i // SPLIT:03d}"
      shards[batch] = keys[i : i + SPLIT]
      for k in shards[batch]:
        rows[k]["batch"] = batch
        d = home / "raw" / batch / k
        d.mkdir(parents=True)
        with (d / "source").open("xb") as f:
          f.write(data[k])
  check(closure(home) == lock, "Registration drift")
  doc = dict(
    lock=lock,
    shards=shards,
    sources=rows,
    split=split,
    totals=dict(Counter(x["kind"] for x in rows.values())),
    distinct=len({v["sha"] for v in rows.values()}),
  )
  pin = dump(home / "population.json", doc)
  dump(home / "timing.json", dict(seconds=round(monotonic() - start, 6), pin=pin))
  print(pin, doc["totals"], split, flush=True)


def restore(home, pin):
  d = pinned(home / "population.json", pin)
  check(closure(home) == d["lock"], "Tooling drift")
  return d


def raw_folder(home, d, shard):
  p = home / "raw" / shard
  check(not p.is_symlink() and {q.name for q in p.iterdir()} == set(d["shards"][shard]), "Directory changed")
  for k in d["shards"][shard]:
    folder = p / k
    f = folder / "source"
    check(
      not folder.is_symlink()
      and list(folder.iterdir()) == [f]
      and not f.is_symlink()
      and f.is_file()
      and file_sha(f) == d["sources"][k]["sha"],
      "Input changed",
    )
  return p


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  make(a.parse_args().home.resolve())
