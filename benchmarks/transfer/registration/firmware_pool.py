"""Rejoin the complete hardware-link and firmware catalogs using only directory ancestry and frozen source bytes."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys
from unicodedata import normalize

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board_views as hardware  # noqa:E402
from board_views import check, file_sha, sign, read, PHASES  # noqa:E402
from register_links import encode, digest  # noqa:E402

REGISTRY = "sha256:e675cab047efa0a4288c61741408f02ce1f851d7143afbde8ce8937cca30cdd0"
QMK = "sha256:655168754dcce33b8bea34f4b2911975d4e01465b8ff54d87e5f78b403b089c0"
PAIRS = "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321"
REACH = "sha256:8b2b24ed3b3977219aa080efc7eecb7d36b6bcc99823ed923bf4b29eb1c888a1"


def signed(path, pin):
  check(pin and not path.is_symlink() and file_sha(path) == pin, "Mismatched source " + path.name)
  return read(path)


def label(text):
  if type(text) is str:
    name = " ".join(normalize("NFKC", text).casefold().split())
    if name and name not in {"unknown", "n/a", "none", "keyboard", "qmk", "default", "not specified", "unbranded", "?"}:
      return name
  return None


def identity(d):
  m = label(d.get("manufacturer"))
  k = label(d.get("keyboard_name"))
  return [m, k] if m and k else None


def architecture(data):
  declarations = data.get("layouts", {})
  variants = [v["layout"] for v in declarations.values() if type(v) is dict and type(v.get("layout")) is list]
  counts = sorted({len(v) for v in variants})
  split = data.get("split") or {}
  state = split.get("enabled") if type(split) is dict else None
  pins = data.get("matrix_pins") or {}
  matrix = sorted(k for k in ("rows", "cols", "direct") if pins.get(k))
  return dict(
    split="enabled" if state is True else "disabled" if state is False else "unknown",
    pins="+".join(matrix) or "unknown",
    diode=data.get("diode_direction") or "unknown",
    variants=len(variants),
    counts=counts,
    processor=data.get("processor"),
    angled=any(bool(c.get("r", 0)) for row in variants for c in row),
  )


def readers(w):
  root = w.parent / "views21"
  pool = signed(root / "pool.json", PAIRS)
  meta = signed(root / "reach.json", REACH)
  check(pool["sources"]["qmk"] == QMK and meta["pool"] == PAIRS, "Catalog changed")
  tasks = defaultdict(list)
  groups = set()
  for p, t in meta["studies"].items():
    data = signed(root / ("indexed-" + p) / "study.json", t)
    check(data["pool"] == PAIRS and data["split"] == p and not groups.intersection(data["groups"]), "Reused group")
    groups.update(data["groups"])
    for k, r in data["groups"].items():
      if r.get("task"):
        links = pool["groups"][k]["firmware"]
        check(len(links) == 1 and links[0] == meta["firmware"][k]["firmware"], "Nonunique previous pair")
        tasks[links[0]].append(dict(group=k, form=r["form"], task=r["task"]))
  check(groups == pool["groups"].keys(), "Incomplete prior")
  return pool, tasks


def mapping(register, pool, catalog):
  by_dir = {}
  by_key = {r["key"]: k for k, r in pool.items()}
  check(by_key.keys() == register["projects"].keys() and len(by_key) == len(pool), "Changed project registry")
  owners = defaultdict(set)
  for key, paths in {**register["projects"], **register["excluded"]}.items():
    for guide, *_ in paths:
      folder = Path(guide).parent
      check(by_dir.setdefault(folder, guide) == guide and guide in register["inventory"], "Ambiguous document")
      if key in by_key:
        owners[guide].add(by_key[key])
  members = defaultdict(list)
  for f in sorted(catalog):
    path = Path(f).relative_to("keyboards")
    check(path.name == "keyboard.json" and ".." not in path.parts, "Invalid configuration path")
    for folder in path.parents:
      if folder in by_dir:
        guide = by_dir[folder]
        if guide in owners:
          members[guide].append(f)
        break
  result = {}
  for name, keys in owners.items():
    phases = {pool[k]["phase"] for k in keys}
    check(len(phases) == 1 and phases <= set(PHASES), "Cross-phase guide")
    result[name] = dict(
      phase=next(iter(phases)), source=register["inventory"][name], documents=sorted(keys), configurations=members[name]
    )
  return result


def view(w, meta):
  path = "qmk/" + meta["token"] + ".json"
  dirs = w.parent / "views21"
  check(file_sha(dirs / "replay" / path) == meta["view"], "Different second decoder run")
  return signed(dirs / "catalog" / path, meta["view"])


def registry(w):
  previous, tasks = readers(w)
  links = signed(w.parent / "stock35/selection.json", REGISTRY)
  pool = signed(w.parent / "stock35/pool.json", hardware.POOL)
  check(pool["selection"] == REGISTRY, "Different acquisition")
  paths = w.parent / "views21/catalog/qmk.json"
  catalog = signed(paths, QMK)
  check(
    links["source"] == "sha256:" + catalog["source"]["sha256"]
    and catalog["entries"].keys() == previous["members"]["qmk"].keys(),
    "Not the same firmware cut",
  )
  membership = mapping(links, pool["entries"], catalog["entries"])
  items = {}
  for guide, info in membership.items():
    for f in info["configurations"]:
      record = catalog["entries"][f]
      check(
        record["token"] == digest(("qmk/" + f).encode())[7:]
        and all(previous["members"]["qmk"][f][k] == v for k, v in record.items()),
        "Stale projection",
      )
      result = view(w, record)
      d = result.get("metadata", {})
      check(f not in items and result["key"] == record["key"], "Duplicate or changed identifier")
      if d:
        check(d["keyboard_folder"] == str(Path(f).parent.relative_to("keyboards")), "Wrong projection path")
      items[f] = dict(
        guide=guide,
        phase=info["phase"],
        name=identity(d),
        source=record,
        declared=architecture(d),
        prior=tasks.get(f, []),
        earlier=previous["members"]["qmk"][f]["prior"],
      )
  return dict(
    format="texsys.hardware.bindings/1",
    program=file_sha(Path(__file__)),
    policy=file_sha(HERE / "protocol.md"),
    reader=file_sha(Path(hardware.__file__)),
    projects=hardware.POOL,
    source=REGISTRY,
    views=QMK,
    earlier=PAIRS,
    reach=REACH,
    links=membership,
    configurations=items,
  )


def cohort(w, pin, phase):
  data = signed(w / "firmware.json", pin)
  check(data == registry(w), "Changed membership")
  return data["links"], {k: r for k, r in data["configurations"].items() if r["phase"] == phase}


def stats(links, items, projects):
  def tally(rows):
    return dict(
      configurations=len(rows),
      products=len({tuple(r["name"]) for r in rows if r["name"]}),
      unnamed=sum(not r["name"] for r in rows),
      architectures={k: dict(Counter(r["declared"][k] for r in rows)) for k in ("split", "pins", "diode", "angled")},
      multiple=sum(r["declared"]["variants"] > 1 for r in rows),
    )

  docs = {k for r in items.values() for k in links[r["guide"]]["documents"]}
  check(docs <= projects.keys(), "Missing source")
  selected = []
  for key, item in items.items():
    ids = links[item["guide"]]["documents"]
    boards = {d["sha"] for x in ids for f, d in projects[x]["files"].items() if f.endswith(".kicad_pcb")}
    if boards:
      selected.append(item)
  return dict(
    sources=len(projects),
    linked=len(docs),
    all=tally(list(items.values())),
    acquired=tally(
      [r for r in items.values() if any(projects[k]["download"] == "acquired" for k in links[r["guide"]]["documents"])]
    ),
    board=tally(selected),
    previous=tally([r for r in items.values() if r["prior"]]),
  )


def survey(w, pin, phase):
  links, items = cohort(w, pin, phase)
  rows = signed(w.parent / "stock35/pool.json", hardware.POOL)["entries"]
  report = stats(links, items, {k: r for k, r in rows.items() if r["phase"] == phase})
  print(
    sign(
      w / "prior" / (phase + ".json"), dict(phase=phase, pool=pin, membership=digest(encode(items)), summary=report)
    ),
    report,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--pool")
  args = p.parse_args()
  root = args.home.resolve()
  if args.phase == "freeze":
    print(sign(root / "firmware.json", registry(root)))
  else:
    survey(root, args.pool, args.phase)
