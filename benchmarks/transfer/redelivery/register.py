"""Pin whole repositories of existing material batches and select complete-source restoration events."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(TOOLS / n) for n in ("scoped", "plant", "observations", "linkage")]
import cluster  # noqa:E402
from cluster import check, file_sha, read, seal, fingerprint, traced  # noqa:E402
import panel_study  # noqa:E402
import plant_study  # noqa:E402
import dualfeed_study  # noqa:E402
import primary_study  # noqa:E402

STUDIES = {"panel": panel_study, "cooling": plant_study, "thermal": primary_study, "ups": dualfeed_study}
ORIGINAL = {
  "board-dev": ["panel", "links32/sheets/dev", "d93ea6813155799db0fb48fad7a59fbbe12509906bcb963de067c4760386be32"],
  "cooling-dev": [
    "cooling",
    "survey33/resilient/dev",
    "9a97fee7e6a50470d7b8dfc24cbe1478cb688b2cdeca44ade9f4701466489a90",
  ],
  "power-dev": [
    "ups",
    "pages34/release/dualfeed/dev",
    "05169ac917d6dfd4674be4c8e3a408fd127c5182d4fe293ab7acd8d7e781ce4d",
  ],
  "heat-dev": [
    "thermal",
    "pages34/release/central/dev",
    "31ca4b9abaa5d950dabb5d3fba3c1807cd76749211788dc88e8a7b898c7f5829",
  ],
  "board-first": ["panel", "links32/sheets/first", "1f7c94b6069964a48130ebc6ff443763a4b14c649746cef7b83e8c698d9be69e"],
  "board-second": [
    "panel",
    "links32/sheets/second",
    "c12d11f4accb96c6b2ad929ccda892790d4e9777ae4d650deb1679dd3de010e5",
  ],
  "heat-other": [
    "thermal",
    "patterns34/release/central/dev",
    "ea7ed358fe984f97d27daa4dd53c4a93eba92ea4ae6ee10021b88e74c3238c44",
  ],
  "power-other": [
    "ups",
    "patterns34/release/dualfeed/dev",
    "56bbf56de010e8bce932ddbed7be8c92d8b707e64f2c8a773352e5220efe7548",
  ],
}
NEW = {
  "board-first-new": ("panel", "stock35/sheets/first"),
  "board-second-new": ("panel", "stock35/sheets/second"),
  "heat-site": ("thermal", "pages34/release/central/second"),
  "power-site": ("ups", "pages34/release/dualfeed/second"),
  "heat-phrase": ("thermal", "patterns34/release/central/second"),
  "power-phrase": ("ups", "patterns34/release/dualfeed/second"),
}


def open_group(base, kind, path, pin):
  root = base / path
  f = root.with_suffix(".json")
  check(not f.is_symlink() and file_sha(f) == pin, "Unauthenticated group")
  record = read(f)
  stamp = record["group"]
  check(stamp["engine"] == traced.policy(traced.Driver(STUDIES[kind], [])), "Mismatched engine")
  blobs = {}
  for k in stamp["entries"]:
    m = root / "materials" / fingerprint(k)[7:39]
    check(not m.is_symlink() and m.is_file() and m.stat().st_size <= 2**20, "Missing approved material")
    blobs[k] = m.read_bytes()
  check(bool(blobs) == bool(stamp["release"]) and (not blobs or (root / "batch").is_dir()), "Missing signed run")
  g = cluster.Group(STUDIES[kind], blobs, root, stamp["engine"])
  check(g.selection == stamp["selection"], "Unapproved materials")
  g.restored(stamp)
  return g, stamp


def select(name, stamp, items):
  records = stamp["entries"]
  all_forms = Counter(v["form"] for v in records.values() if v.get("task"))
  grouped = defaultdict(list)
  for k, raw in items.items():
    grouped[traced.loads(raw.decode())["source"]].append(k)
  bins = defaultdict(list)
  details = {}
  for origin, keys in grouped.items():
    own = Counter(records[k]["form"] for k in keys if records[k].get("task"))
    extra = {u for u, n in own.items() if n == all_forms[u]}
    details[origin] = dict(removed=sorted(keys), new=len(extra), classes=len(own), tasks=sum(own.values()))
    if len(keys) == len(items):
      continue
    bins["multiple" if len(keys) > 1 else "single"].append(origin)
    bins["new" if extra else "existing" if own else "unsolved"].append(origin)
  choices = {}
  for label, candidates in bins.items():
    choices[label] = sorted(candidates, key=lambda k: fingerprint([name, label, k]))[:2]
  if choices:
    choices["largest"] = [min(grouped, key=lambda k: (-len(grouped[k]), k))]
  events = {}
  for k in sorted(set(x for row in choices.values() for x in row)):
    order = ["standard", "selective"]
    if int(fingerprint([name, k])[-2:], 16) & 1:
      order.reverse()
    events[k] = dict(**details[k], order=order)
  return dict(
    origins=len(grouped),
    classes=len(all_forms),
    tasks=sum(all_forms.values()),
    materials=len(records),
    selection=choices,
    events=events,
  )


def sources(pins):
  if pins is None:
    return {k: (u, v, "sha256:" + p) for k, (u, v, p) in ORIGINAL.items()}
  check(pins.keys() == NEW.keys(), "Unexpected prospective cohort")
  return {k: (u, v, pins[k]) for k, (u, v) in NEW.items()}


def index(w, pins):
  versions = {
    p.name: file_sha(p) for p in [Path(__file__), HERE / "protocol.md", Path(cluster.__file__), Path(traced.__file__)]
  }
  output = {}
  for label, (kind, path, pin) in sources(pins).items():
    g, stamp = open_group(w.parent, kind, path, pin)
    output[label] = dict(
      kind=kind,
      source=path,
      pin=pin,
      material_set=g.selection,
      engine=g.engine,
      release=stamp["release"],
      **select(label, stamp, g.items),
    )
    print(label, len(g.items), len(output[label]["events"]), flush=True)
  return dict(format="texsys.delivery.roster/1", programs=versions, groups=output, prospective=pins)


def admitted(w, manifest, name):
  doc = read(manifest[0])
  check(
    file_sha(manifest[0]) == manifest[1]
    and doc["programs"]
    == {
      p.name: file_sha(p) for p in [Path(__file__), HERE / "protocol.md", Path(cluster.__file__), Path(traced.__file__)]
    },
    "Changed registration",
  )
  data = doc["groups"][name]
  source = sources(doc["prospective"])[name]
  check((data["kind"], data["source"], data["pin"]) == source, "Changed cohort")
  g, stamp = open_group(w.parent, *source)
  check(
    data["material_set"] == g.selection
    and data["engine"] == g.engine
    and data["release"] == stamp["release"]
    and all(data[k] == v for k, v in select(name, stamp, g.items).items()),
    "Changed membership",
  )
  return g, stamp, data


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--next", nargs=6, metavar="PIN", help=", ".join(NEW))
  a = p.parse_args()
  w = a.home.resolve()
  doc = index(w, dict(zip(NEW, a.next, strict=True)) if a.next else None)
  print(seal(w / ("unseen.json" if a.next else "groups.json"), doc))
