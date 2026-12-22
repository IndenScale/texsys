"""Prepare sealed, anonymous raw groups. No engineering labels reach the compiler."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
BASE = LAB.parents[1]
sys.path[:0] = [str(HERE), str(BASE / "tools/environment_factory/time_series")]
import acquire  # noqa: E402
import series_paths as lib  # noqa: E402
from intake import read_study, materialize, checked_name, file_sha, write, digest  # noqa: E402
import partition  # noqa: E402

SALT = "texsys/portfolio/18/holdout/"
SPLITS = ("dev", "reserve")
INDEX = "sha256:1718b02da4c5036edfdcd66397ed7c83896d73bb1645453dc46bcb1481ff81a4"


def read(p):
  return json.loads(p.read_bytes())


def expect(value, reason="Inventory mismatch"):
  if not value:
    raise ValueError(reason)


def shield_files(p):
  return sorted(x for x in p.iterdir() if x.suffix in (".dtsi", ".overlay") and x.is_file())


def previous():
  used = defaultdict(set)
  for sub in acquire.panel.SOURCES:
    rows, _ = read_study(LAB / sub)
    for d in rows.values():
      if "archive" in d:
        path = Path(d["path"]).relative_to(d["archive"])
        used[d["source"]].add(path.parent if d["source"] == "via" else path)
  for row in read(LAB / "intake/panel.json")["entries"].values():
    if row["kind"] in ("via", "qmk"):
      used[row["kind"]].add(Path(row["path"]).parent)
  return used


def keyboard_plan(root, pinned):
  out = {}
  used = previous()
  for medium, count in (("qmk", 20), ("via", 20), ("zmk", 10)):
    cfg = pinned[medium]
    slug = cfg["repo"].split("/")[-1]
    base = root / "corpus" / slug
    archive = base.with_suffix(".tgz")
    expect(file_sha(archive) == "sha256:" + cfg["sha256"])
    materialize(archive, base, cfg["commit"])
    top = base / cfg["prefix"]
    if medium == "zmk":
      eligible = [p for p in top.iterdir() if p.is_dir() and shield_files(p)]
    else:
      eligible = list(top.rglob("keyboard.json" if medium == "qmk" else "*.json"))
    candidates = []
    for p in eligible:
      rel = p.relative_to(base)
      d = rel if medium == "zmk" else rel.parent
      if d in used[medium] or (medium == "qmk" and any(d in t.parents or t in d.parents for t in used[medium])):
        continue
      candidates.append(rel.as_posix())
    prior_families = {d.relative_to(cfg["prefix"]).parts[0] for d in used[medium] if d != Path(cfg["prefix"])}
    ranked = sorted(candidates, key=lambda x: digest((SALT + x).encode()))
    expect(len(ranked) >= count, "Insufficient holdout")
    for i, rel in enumerate(ranked[:count], 1):
      family = Path(rel).relative_to(cfg["prefix"]).parts[0]
      key = medium.upper()[0] + f"{i:03}"
      out[key] = dict(
        kind=medium,
        path=slug + "/" + rel,
        family=family,
        prior_family=family in prior_families,
        available=len(ranked),
        revision=cfg["commit"],
        repo=cfg["repo"],
      )
  return out


def generate(root, dest):
  begin = perf_counter()
  source = root / "mixed18"
  initial, pinned = read_study()
  allkeys = keyboard_plan(root, pinned)
  origin = source / "additional/receipts.json"
  expect(file_sha(origin) == INDEX, "Snapshot receipt changed")
  supplemental = read(origin)
  expect(acquire.plan(source) == read(source / "additional/plan.json"))
  expect(file_sha(source / "additional/plan.json") == supplemental["selection"])
  systems = acquire.training(source)
  prior = [
    "physical8/batch",
    "geometry10/pool",
    "case11/pool",
    "keys14/downloads",
    "keys14/pool",
    "registry17/downloads",
    "registry17/pool",
    "telemetry12/downloads",
    "public9/indexed/snapshot",
    "intake7/regression",
    "intake7/freeze",
    "intake7/panel",
  ]
  checks = {k: file_sha(root / (k + ".json")) for k in prior}
  policies = [
    HERE / "roster.py",
    HERE / "acquire.py",
    HERE / "protocol.md",
    HERE / "supplement.md",
    HERE / "additional.tsv",
    LAB / "intake/panel.py",
    Path(partition.__file__),
    Path(lib.__file__),
  ]
  plan = dict(
    format="texsys.portfolio.selection/1",
    prior=checks,
    acquired=INDEX,
    archives=pinned,
    more=allkeys,
    salt=SALT,
    ml=acquire.PIN["ml"],
    policies={str(p.relative_to(BASE)): file_sha(p) for p in policies},
  )
  write(dest / "selection.json", plan)
  rows = {}
  byfile = defaultdict(list)

  def add(split, kind, key, items, *, identity=None, info=None, expected=None, within=None):
    ident = split + "/" + kind + "/" + key
    group = "G" + digest(("portfolio/" + ident).encode())[7:27]
    expect(group not in rows)
    slots = {}
    for p in sorted(items):
      rel = p.relative_to(within).as_posix() if within else p.name if len(items) > 1 else "source.raw"
      checked_name(rel)
      expect(rel not in slots)
      src = p.relative_to(root)
      expect(not any(x.is_symlink() for x in (p, *p.parents) if x.is_relative_to(root)))
      meta = partition.stream(p, dest / "raw" / split / group / rel)
      if expected is not None:
        expect(meta["seal"] == expected[p], str(src))
      slots[rel] = dict(meta, original=src.as_posix())
      byfile[meta["seal"]].append([split, group, rel])
    rows[group] = dict(
      split=split,
      kind=kind,
      key=key,
      identity=identity or kind + "/" + key,
      info=info or {},
      files=slots,
      state="received" if slots else "no_scoped_input",
    )

  for key, entry in initial.items():
    p = root / "corpus" / entry["path"]
    kind = entry["source"]
    if kind == "qmk":
      p = p / "keyboard.json"
    items = shield_files(p) if kind == "zmk" else [p]
    add(
      "dev",
      kind if kind not in ("html", "pdf") else "computing" if kind == "html" else "facility",
      key,
      items,
      info=dict(label=entry["label"]),
      expected=None if "archive" in entry else {p: entry["seal"]},
    )
  for key, d in allkeys.items():
    p = root / "corpus" / d["path"]
    add("reserve", d["kind"], key, shield_files(p) if d["kind"] == "zmk" else [p], info=d)
  for i, rel in enumerate(sorted(systems), 1):
    add(
      "reserve",
      "training",
      f"T{i:03}",
      [source / "training" / rel],
      info=dict(path=rel, oid=systems[rel], issuer=rel.split("/")[0]),
    )
  for key, d in supplemental["records"].items():
    folder = source / "additional"
    files = [folder / d["path"]] if d["path"] else []
    kind = "reference" if d["medium"] == "pdf" else "declaration"
    info = {k: d[k] for k in ("url", "product", "seen")}
    add("reserve", kind, key, files, expected={p: d["seal"] for p in files}, info=info)
    if d["medium"] == "page":
      p = folder / (key + ".response")
      add("shadow", kind, key, [p] if d["direct"]["valid"] else [], expected={p: d["direct"]["seal"]}, info=info)
  boards = sorted((root / "intake7/seen/native").glob("*.raw"))
  expect(len(boards) == 4)
  for p in boards:
    add("dev", "board", p.stem, [p])
  for key, d in read(root / "public9/indexed/snapshot.json")["records"].items():
    p = root / "public9/indexed" / d["path"]
    add(
      "dev",
      "declaration",
      key,
      [p],
      identity="declaration/" + d["project"],
      info=dict(url=d["url"]),
      expected={p: d["digest"]},
    )
  stock = read(root / "case11/pool.json")["records"]
  for key, d in stock.items():
    if d["split"] == "catalog":
      continue
    case = root / ("case11/input-" + d["split"])
    parts = sorted(case.glob(key + "-*/*.dxf"))
    known = {e["seal"] for e in d["entries"].values() if "seal" in e}
    expect(all(file_sha(p) in known for p in parts))
    add("dev", "case", key, parts, within=case)
  sites = read(root / "physical8/batch.json")["batches"]
  plates = read(root / "geometry10/pool.json")["records"]
  springs = read(root / "keys14/pool.json")["selected"]
  curves = {
    n: d for study in read(root / "keys14/downloads.json")["measurements"].values() for n, d in study["files"].items()
  }
  dossiers = {d["id"]: d for d in read(root / "registry17/pool.json")["rows"]}
  registers = read(root / "registry17/downloads.json")["files"]
  traces = {
    (r["group"], r["path"]): r["seal"]
    for r in read(root / "telemetry12/downloads.json")["results"]
    if r["status"] == "received"
  }
  counts = Counter()
  for kind, sub in {
    "site": "physical8",
    "plate": "geometry10/intake",
    "component": "keys14/sets",
    "filing": "registry17/originals",
    "telemetry": "telemetry12/originals",
  }.items():
    for split in SPLITS:
      for folder in sorted((root / sub / split).iterdir()):
        key = folder.name
        entries = sorted(folder.iterdir())
        info = {}
        pins = None
        if kind == "site":
          pins = {p: sites[split]["records"][p.name]["digest"] for p in entries}
        if kind == "component":
          pins = {p: curves[p.name]["seal"] for p in entries}
          info = dict(family=springs[key]["family"])
        if kind == "filing":
          pins = {p: registers[key][p.name]["sha"] for p in entries}
          info = dict(registry=dossiers[key]["registry"])
        if kind == "plate":
          info = {k: plates[key][k] for k in ("family", "product", "layout")}
        if kind == "telemetry":
          pins = {p: traces[key, p.name] for p in entries}
        add("dev", kind, key, entries, within=folder, info=info, expected=pins)
        counts[kind] += 1
  expect(counts == dict(site=11, plate=51, component=192, filing=52, telemetry=7))
  numbers = {}
  for split in (*SPLITS, "shadow"):
    items = {k: v for k, v in rows.items() if v["split"] == split}
    index = partition.inventory(dest / "raw" / split)
    expect(
      index["entries"]
      == {k + "/" + n: dict(bytes=e["bytes"], seal=e["seal"]) for k, v in items.items() for n, e in v["files"].items()}
    )
    write(dest / (split + "-inventory.json"), index)
    numbers[split] = dict(
      groups=len(items),
      identities=len({v["identity"] for v in items.values()}),
      files=len(index["entries"]),
      host_bytes=index["bytes"],
      inventory=file_sha(dest / (split + "-inventory.json")),
      held=len(index["held"]),
      kinds=dict(Counter(v["kind"] for v in items.values())),
      received=sum(bool(v["files"]) for v in items.values()),
    )
  write(dest / "roster.json", dict(records=rows, duplicates={h: v for h, v in byfile.items() if len(v) > 1}))
  public = {
    k: dict(
      {a: v[a] for a in ("kind", "key", "split", "identity", "state", "info")},
      members=sorted(s["seal"] for s in v["files"].values()),
    )
    for k, v in rows.items()
  }
  write(
    dest / "pool.json",
    dict(
      format="texsys.portfolio.groups/1",
      selected=file_sha(dest / "selection.json"),
      registry=file_sha(dest / "roster.json"),
      numbers=numbers,
      records=public,
    ),
  )
  print(numbers, file_sha(dest / "pool.json"), round(perf_counter() - begin, 4))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("folder", type=Path)
  a = p.parse_args()
  if a.folder.exists() or a.folder.is_symlink():
    raise ValueError("Choose an unused output")
  with TemporaryDirectory(dir=a.folder.parent) as tmp:
    generate(a.root.resolve(), Path(tmp))
    Path(tmp).rename(a.folder)
