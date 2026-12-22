"""Append- or replace-by-receipt design production. Each new source unit is independently compiled and sealed."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import os
import re
import unicodedata

from catalog_paths import lib, raw, partition, check, fingerprint, separate, valid_out, identity

FORMAT = "texsys.design.catalogue/1"
LIMIT = 64 * 1024**2
write = lib.write
seal = lib.file_sha
load = lib.load


def fingerprint_of(driver):
  from catalog_paths import HOME

  return fingerprint(
    dict(
      format=FORMAT,
      driver=raw.freeze(driver),
      programs={f: seal(HOME / f) for f in ("catalog_paths.py", "segments.py", "production.py")},
    )
  )


def code(pin):
  check(type(pin) is str and re.fullmatch("sha256:[0-9a-f]{64}", pin), "Invalid external receipt")
  return pin[7:]


def clean(name):
  return unicodedata.normalize("NFC", name).casefold()


def name_ok(label):
  check(
    isinstance(label, str)
    and label
    and len(label.encode()) <= 256
    and label.strip() == label
    and not any(ord(c) < 32 for c in label),
    "Enter an explicit lot label",
  )


def roots(store):
  check(store.is_dir() and not store.is_symlink(), "Select the catalogue directory")
  for sub in ("history", "pieces"):
    p = store / sub
    check(p.is_dir() and not p.is_symlink(), "Invalid catalogue layout")


def union(entries):
  items = {}
  names = set()
  labels = set()
  observations = 0
  size = 0
  for label, part in entries.items():
    name_ok(label)
    check(clean(label) not in labels, "Lot identifier collision")
    labels.add(clean(label))
    observations += part["observations"]
    for member, metadata in part["inputs"].items():
      key = clean(member)
      check(key not in names, "Two lots cannot own the same relative name")
      names.add(key)
      items[member] = metadata
      size += metadata["bytes"]
  check(
    len(items) <= partition.COUNT and observations <= 4096 and size <= partition.TOTAL,
    "Partition the library before release",
  )
  check(
    not any(parent.as_posix() in names for name in names for parent in Path(name).parents),
    "File and directory collide across lots",
  )
  return items


def signed(document):
  return fingerprint(document)


def read(driver, store, pin):
  roots(store)
  path = store / "history" / (code(pin) + ".json")
  check(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1, "Untrusted index file")
  value = load(path, max_bytes=LIMIT)
  check(
    value["format"] == FORMAT and value["engine"] == fingerprint_of(driver) and signed(value) == pin,
    "Index, compiler or protocol changed",
  )
  union(value["lots"])
  return value


def commit(store, document):
  token = signed(document)
  output = store / "history" / (code(token) + ".json")
  with TemporaryDirectory(dir=store) as tmp:
    staged = Path(tmp) / "index.json"
    write(staged, document)
    check(staged.stat().st_size <= LIMIT, "Increase catalogue partitioning")
    # Concurrent forks cannot overwrite a cursor. Each commit has its own immutable receipt.
    try:
      os.link(staged, output)
    except FileExistsError:
      check(load(output, max_bytes=LIMIT) == document, "Unexpected index collision")
  return token


def start(driver, store):
  valid_out(store)
  with TemporaryDirectory(dir=store.parent) as tmp:
    folder = Path(tmp) / "catalogue"
    for p in ("history", "pieces"):
      (folder / p).mkdir(parents=True)
    record = dict(format=FORMAT, engine=fingerprint_of(driver), previous=None, lots={})
    pin = commit(folder, record)
    folder.rename(store)
  return pin


def coordinates(projection):
  info = load(projection / "report.json", max_bytes=LIMIT)
  check(not info["decisions"].get("error"), "Do not index failed compiler executions")
  rows = {}
  for path, entry in info["sources"].items():
    for o in entry["objects"]:
      if o["admission"] != "pass":
        continue
      k = o["task"]
      note = dict(subject=o["subject"], form=o["form"])
      check(rows.setdefault(k, note) == note, "Conflicting task id")
  return dict(
    inputs=load(projection / "index.json")["entries"],
    decisions=info["decisions"],
    observations=info["projections"],
    tasks=rows,
  )


def descriptor(driver, store, pin, probe=None):
  folder = store / "pieces" / code(pin)
  projection = raw.trusted(driver, folder, pin, probe)
  record = coordinates(projection)
  return dict(
    content=pin,
    receipt=seal(folder / "receipt.json"),
    batch=seal(folder / "batch/receipt.json") if (folder / "batch").exists() else None,
    **record,
  )


def verified(driver, store, record, probe=None):
  check(record == descriptor(driver, store, record["content"], probe), "Different unit, release or material inventory")
  return store / "pieces" / code(record["content"])


def links(entries):
  tasks = {}
  forms = {}
  for label, part in entries.items():
    for task, note in part["tasks"].items():
      if task in tasks:
        check(tasks[task]["record"] == note, "Task collision")
      tasks[task] = dict(record=note, owners=sorted({*tasks.get(task, {}).get("owners", []), label}))
      forms.setdefault(note["form"], set()).add((note["subject"], task))
  return tasks, {min(members)[1] for members in forms.values()}


def counts(entries):
  tasks, reps = links(entries)
  states = Counter()
  for v in entries.values():
    states.update(v["decisions"])
  return dict(
    lots=len(entries),
    documents=sum(states.values()),
    decisions=dict(states),
    effective=sum(bool(x["tasks"]) for x in entries.values()),
    tasks=len(tasks),
    classes=len(reps),
  )


def elapsed(start):
  return round(1000 * (perf_counter() - start), 4)


def add(driver, src, store, pin, key, replace=False):
  """Trust the preceding index digest for membership only. Validation here covers the incoming lot only."""
  t = perf_counter()
  separate(src, store)
  name_ok(key)
  old = read(driver, store, pin)
  entries = old["lots"].copy()
  check((key in entries) == replace, "Use replace for an existing lot only")
  former = entries.pop(key, None)
  items = partition.inventory(src)["entries"]
  before = counts(old["lots"])
  scan = elapsed(t)
  if former and former["inputs"] == items:
    verified(driver, store, former, src)
    return dict(
      previous=pin, content=pin, counts=before, validated_scope="incoming", reused=True, scan_ms=scan, ms=elapsed(t)
    )
  union(dict(entries, **{key: dict(inputs=items, observations=0)}))
  with TemporaryDirectory(dir=store) as tmp:
    path = Path(tmp) / "unit"
    result = raw.build(driver, src, path)
    check(not result["decisions"].get("error"), "Compilation failed")
    raw.trusted(driver, path, result["content"], src)
    piece = store / "pieces" / code(result["content"])
    if not piece.exists():
      path.rename(piece)
    latest = descriptor(driver, store, result["content"], src)
    check(latest["inputs"] == items, "Input changed while adding lot")
    entries[key] = latest
    union(entries)
    after = counts(entries)
    check(read(driver, store, pin) == old, "Prior receipt drift")
    node = dict(format=FORMAT, engine=old["engine"], previous=pin, lots=entries)
    token = commit(store, node)
    check(read(driver, store, token) == node, "Unstable commitment")
    return dict(
      previous=pin,
      content=token,
      lot=key,
      unit=result["content"],
      counts=after,
      validated_scope="incoming",
      delta={k: after[k] - before[k] for k in ("effective", "classes", "tasks", "documents")},
      scan_ms=scan,
      compile_ms=result["total_ms"],
      reused=False,
      ms=elapsed(t),
    )


def score(driver, src, store, pin, key, task, candidate):
  index = read(driver, store, pin)
  check(key in index["lots"], "Unknown lot")
  lot = index["lots"][key]
  check(task in lot["tasks"], "Task does not belong to this lot")
  separate(src, store)
  folder = verified(driver, store, lot, src)
  result = raw.score(driver, src, folder, lot["content"], task, candidate)
  verified(driver, store, lot, src)
  check(index == read(driver, store, pin), "Catalog drift")
  return dict(result, lot=key, index=pin, scope="cited_lot")


def validate(driver, src, store, pin):
  separate(src, store)
  initial = read(driver, store, pin)
  check(partition.inventory(src)["entries"] == union(initial["lots"]), "Original source collection changed")
  for item in initial["lots"].values():
    verified(driver, store, item)
  check(read(driver, store, pin) == initial, "Index changed")
  return initial


def assemble(driver, src, store, pin, dest):
  """Read every sealed lot against the original collection. Reuse the official Harbor bundler exactly once."""
  t = perf_counter()
  separate(src, dest)
  separate(store, dest)
  valid_out(dest)
  index = validate(driver, src, store, pin)
  checked = elapsed(t)
  tasks, primary = links(index["lots"])
  packets = []
  for task in sorted(primary):
    row = tasks[task]
    parent = index["lots"][row["owners"][0]]
    path = store / "pieces" / code(parent["content"]) / "batch/release/parts" / row["record"]["subject"] / "packet.json"
    packet = load(path)
    check(packet["name"] == task, "Package identity drift")
    packets.append(packet)
  measure = counts(index["lots"])
  with TemporaryDirectory(dir=dest.parent) as tmp:
    work = Path(tmp) / "merged"
    build = perf_counter()
    delivery = lib.delivery.bundle(
      work / "harbor/primary",
      packets,
      fingerprint(lib.batches.freeze(driver)),
      project=driver.SCOPE["project"],
      version=driver.SCOPE["version"],
      title=driver.SCOPE["title"],
      kernel=driver.kernel,
      checker=driver.proof,
      instruction=driver.prompt,
    )
    packaging = elapsed(build)
    check((delivery["classes"] if delivery else 0) == measure["classes"], "Missing design family")
    if delivery:
      check(identity(work / "harbor/primary") == delivery["content"], "Delivery material changed")
    check(index == validate(driver, src, store, pin), "Originals changed during publication")
    write(
      work / "index.json",
      dict(
        format=FORMAT,
        external=pin,
        counts=measure,
        delivery=delivery,
        assignments=tasks,
        representatives=sorted(primary),
      ),
    )
    digest = identity(work)
    work.rename(dest)
  return dict(
    index=pin,
    content=digest,
    counts=measure,
    delivery=delivery,
    initial_verify_ms=checked,
    harbor_ms=packaging,
    ms=elapsed(t),
  )
