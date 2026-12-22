"""Assemble signed raw directories once. No per-asset specifications, scored data or upstream executable files."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
import json
import networkx as nx
import sys
import tarfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "registration")]
import obtain  # noqa:E402
from obtain import file_sha, digest, check, sign, read  # noqa:E402
import firmware_pool as old  # noqa:E402
from intake import checked_name  # noqa:E402

FIRMWARE = "sha256:6f25c27007b2bf2a83d19f324526c47cced86a7c2ed1a02a9795a0f5353f97b5"
CATALOG = "sha256:655168754dcce33b8bea34f4b2911975d4e01465b8ff54d87e5f78b403b089c0"
PROJECTS = "sha256:4d91d0aa9f48d0419edb902a70f9427d38ad30147ee578ebd41e1cfb8046de74"
PAPERS = "sha256:8449ddc64767013960e80cd7a07dd1255f85aa05674f1800b6a9e34589407e46"
ORIGINS = "sha256:d42dbcf313a72db370c77c548a73e4b9359ff62cd27a726a7a03a70db05a86ae"
BANDS = ("archives", "guides", "same", "first", "second")


def pinned(path, sha):
  check(file_sha(path) == sha, "Changed corpus " + path.name)
  return read(path)


def qmk(base):
  q = base / "corpus/qmk_firmware"
  facts = pinned(base / "align37/firmware.json", FIRMWARE)
  repos = pinned(base / "stock35/pool.json", PROJECTS)["entries"]
  for guide, row in facts["links"].items():
    sources = {}
    for item in row["configurations"]:
      x = facts["configurations"][item]
      sources["qmk/" + item] = (x["source"]["raw"], q / item)
    for doc in row["documents"]:
      r = repos[doc]
      for f, meta in r["files"].items():
        if f.endswith(".kicad_pcb"):
          sources[doc + "/" + f] = (meta["sha"], base / "stock35/originals" / r["batch"] / doc / f)
    yield "guides", "keyboard", guide, dict(group=row["phase"], documents=row["documents"]), sources


def pdfs(base):
  root = base / "pages34"
  for stage, seal in pinned(root / "merged.json", PAPERS)["phases"].items():
    for k, r in pinned(root / ("added/" + stage + ".json"), seal)["records"].items():
      home = root / "added" if r["added"] else root
      files = {"pdf": (r["source"], home / "originals" / stage / k / "f000.pdf")} if r["source"] else {}
      yield "archives", "publication", k, dict(group=stage, scope=r["group"], canonical=r["canonical"]), files


def extra(w):
  pool = pinned(w / "origins.json", ORIGINS)
  check(pool["method"] == file_sha(Path(obtain.__file__)), "Acquisition changed")
  for k, r in obtain.entries().items():
    item = pool["records"][k]
    check(item["address"] == r["url"], "Different address")
    files = {"pdf": (item["sha"], w / "archives" / (k + ".pdf"))} if item["sha"] else {}
    yield r["phase"], "publication", k, dict(group=r["host"], status=item["status"]), files


def lineage(blob):
  try:
    raw = json.loads(blob)
  except (ValueError, UnicodeError):
    return None
  name = old.identity(raw) if isinstance(raw, dict) else None
  return tuple(name) if name else None


def keyboards(w):
  path = w / "archives/vial.tgz"
  check(file_sha(path) == obtain.VIAL, "Different Vial archive")
  past = pinned(w.parent / "views21/catalog/qmk.json", CATALOG)["entries"]
  raw = {}
  with tarfile.open(path) as tar:
    for item in tar:
      name = Path(item.name)
      if not item.isfile() or name.name not in {"keyboard.json", "vial.json"} or name.parts[1:2] != ("keyboards",):
        continue
      check(name.parts[0] == "vial-qmk-" + obtain.REVISION and 0 < item.size <= 4 * 1024**2, "Untrusted member")
      rel = str(checked_name(name.relative_to(name.parts[0]).as_posix()))
      check(rel not in raw, "Repeated member")
      raw[rel] = tar.extractfile(item).read()
  check(file_sha(path) == obtain.VIAL, "Vial changed during extraction")
  configs = {p for p in raw if p.endswith("/keyboard.json")}
  new = configs - past.keys()
  check(len(configs) == 3717 and len(new) == 94, "Different archive selection")
  parts = defaultdict(list)
  for name in raw:
    if name.endswith("/vial.json"):
      parent = next((str(v / "keyboard.json") for v in Path(name).parents if str(v / "keyboard.json") in configs), None)
      if parent in new:
        parts[parent].append(name)
  prior = set()
  for p, r in past.items():
    data = old.view(w, r)
    ident = old.identity(data.get("metadata", {}))
    if ident:
      prior.add(("name", *ident))
    prior.add(("sha", r["raw"]))
  known = {p.split("/")[1] for p in past}
  graph = nx.Graph()
  ids = {}
  for p in sorted(new):
    ident = ids[p] = lineage(raw[p])
    tags = [("root", p.split("/")[1]), *(("sha", digest(raw[q])) for q in [p, *parts[p]])]
    if ident:
      tags.append(("name", *ident))
    for tag in tags:
      graph.add_edge(p, tag)
  for component in nx.connected_components(graph):
    members = sorted(v for v in component if type(v) is str)
    pin = digest(("texsys.directory/1/" + members[0]).encode())
    phase = "same" if prior & component else ("first", "second")[int(pin[-1], 16) % 2]
    for f in members:
      variant = {p: (digest(raw[p]), raw[p]) for p in [f, *parts[f]]}
      yield phase, "keyboard", f, dict(component=pin, known_root=f.split("/")[1] in known, product=ids[f]), variant


def assignment(inventory):
  batches = {}
  for stage in BANDS:
    packets = []
    rows = []
    total = 0
    for k, v in sorted(inventory.items()):
      if v["stage"] != stage:
        continue
      size = sum(r["bytes"] for r in v["files"].values())
      if total and (len(rows) >= 60 or total + size > 512 * 1024**2):
        packets.append(rows)
        rows = []
        total = 0
      total += size
      rows.append(k)
    if rows:
      if total:
        packets.append(rows)
      else:
        check(packets, "Empty band")
        packets[-1].extend(rows)
    for i, chunk in enumerate(packets):
      batches[stage + "-" + str(i).zfill(3)] = chunk
  return batches


def prepare(w):
  t = monotonic()
  entries = {}
  inputs = {}
  for source in (qmk(w.parent), pdfs(w.parent), extra(w), keyboards(w)):
    for stage, kind, label, notes, sources in source:
      uid = "S" + digest((stage + "/" + kind + "/" + label).encode())[7:31]
      check(uid not in entries, "Ambiguous input")
      files = {}
      for i, (origin, (pin, blob)) in enumerate(sorted(sources.items())):
        n = "d" + str(i).zfill(4)
        files[n] = dict(name=origin, sha=pin, bytes=len(blob) if type(blob) is bytes else blob.stat().st_size)
        inputs[uid, n] = blob
      entries[uid] = dict(stage=stage, kind=kind, key=label, notes=notes, files=files)
  assignments = assignment(entries)
  root = w / "originals"
  for batch, chunk in assignments.items():
    for k in chunk:
      entry = entries[k]
      entry["batch"] = batch
      group = root / batch / k
      group.mkdir(parents=True, exist_ok=True)
      for n, meta in entry["files"].items():
        origin = inputs[k, n]
        blob = origin if type(origin) is bytes else origin.read_bytes()
        check(digest(blob) == meta["sha"], "Changed original")
        path = group / n
        if not path.exists():
          with path.open("xb") as stream:
            stream.write(blob)
        check(file_sha(path) == meta["sha"], "Substituted original")
      check(set(p.name for p in group.iterdir()) == entry["files"].keys(), "Extra member")
    check({f.name for f in (root / batch).iterdir()} == set(chunk), "Directory drift")
  check(
    {p.name for p in root.iterdir()} == assignments.keys() and all("batch" in v for v in entries.values()),
    "Incomplete partition",
  )
  receipt = sign(
    w / "population.json",
    dict(
      format="texsys.input.groups/1",
      selection=ORIGINS,
      archives=[CATALOG, FIRMWARE, PROJECTS, PAPERS],
      files={
        p.name: file_sha(p) for p in [Path(__file__), HERE / "protocol.md", HERE / "search.tsv", Path(old.__file__)]
      },
      groups=entries,
      batches=assignments,
    ),
  )
  if not (w / "intake-clock.json").exists():
    sign(w / "intake-clock.json", dict(population=receipt, seconds=round(monotonic() - t, 5)))
  print(receipt, len(entries), len(assignments), Counter((e["stage"], e["kind"]) for e in entries.values()), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  prepare(p.parse_args().home.resolve())
