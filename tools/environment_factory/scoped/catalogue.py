"""Publish one reusable engineering question for an entire unlabelled collection.

The caller fixes a reader, study and tool bytes. Only complete groups with equal
multisets of raw bytes share a reading. No catalogue name is a solver argument.
"""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "redelivery")]
import cluster  # noqa:E402
from cluster import check, read, seal, fingerprint, file_sha, traced, lib  # noqa:E402
import selective  # noqa:E402
import trial_set  # noqa:E402
import material  # noqa:E402
import harbor_pack  # noqa:E402

FORMAT = "texsys.catalogue/1"


def policy(reader, study, paths=()):
  files = [Path(m.__file__) for m in (material, harbor_pack, lib.batches, sys.modules[__name__])]
  return dict(
    format=FORMAT,
    reader=reader.method(),
    family=study.SCOPE["family"],
    engine=traced.policy(traced.Driver(study, [])),
    delivery=selective.producer(),
    programs=trial_set.programs([*files, *paths]),
  )


def snapshot(roots, missing):
  """A source is a flat directory. Preserve duplicate files and declared gaps."""
  marks = {}
  contents = {}
  rows = {}
  for shard, root in sorted(roots.items()):
    check(shard and "/" not in shard and root.is_dir() and not root.is_symlink(), "Invalid collection root")
    for obj in sorted(root.iterdir()):
      key = shard + "/" + obj.name
      check(obj.is_dir() and not obj.is_symlink() and key not in rows, "Expected directories of original files")
      files = {}
      for f in sorted(obj.iterdir()):
        b = material.regular(f)
        h = lib.digest(b)
        if h not in contents:
          contents[h] = b
        check(contents[h] == b, "Byte identity collision")
        files[f.name] = h
      absent = key in missing
      digests = sorted(files.values())
      label = fingerprint(dict(sources=digests, missing=absent))
      rows[key] = dict(files=files, missing=absent, source=label)
      check(marks.setdefault(label, (digests, absent)) == (digests, absent), "Group collision")
  check(rows and set(missing) <= rows.keys(), "Unattached missing input")
  return rows, {k: [contents[t] for t in hs] for k, (hs, absent) in marks.items() if not absent}


def selected(spec, data):
  items = {}
  for k, v in sorted(data.items()):
    if v["status"] != "pass":
      check(
        v["status"] in ("error", "indeterminate", "fail") and v.get("reason") and "facts" not in v,
        "Unresolved material carries an observation",
      )
      continue
    witness = {name: field for name, field in v.items() if name not in {"status", "facts"}}
    items[k] = traced.material(spec["family"], k, spec["family"], v["facts"], fingerprint(spec["reader"]), witness)
  return items


def attach(rows, data, stamp):
  links = {}
  for k, r in rows.items():
    src = r["source"]
    d = data[src]
    if r["missing"]:
      check(d == dict(status="indeterminate", reason="missing_member"), "Declared companion lost")
    entry = stamp["entries"].get(src)
    check((d["status"] == "pass") == (entry is not None), "Unidentified material")
    if entry:
      check(("task" in entry) == (entry["admission"] == "pass") and entry["admission"] != "error", "Unbound admission")
      links[k] = dict(
        source=src,
        read="pass",
        status=entry["admission"],
        stage=entry["stage"],
        reason=entry.get("blocker"),
        task=entry.get("task"),
        form=entry.get("form"),
      )
    else:
      links[k] = dict(
        source=src, read=d["status"], status=d["status"], stage="reading", reason=d["reason"], task=None, form=None
      )
  check(
    {r["source"] for r in rows.values()} == data.keys()
    and {v["task"] for v in links.values() if v["task"]}
    == {d["task"] for d in stamp["entries"].values() if "task" in d},
    "Extra observation or stranded task",
  )
  return links


def trusted(out, pin, spec, study, inputs=None):
  check(
    out.is_dir() and not out.is_symlink() and {f.name for f in out.iterdir()} == {"data", "receipt.json", "clock.json"},
    "Invalid collection layout",
  )
  path = out / "receipt.json"
  check(pin and file_sha(path) == pin, "Missing external receipt")
  body = read(path)
  root = out / "data"
  check(
    body["method"] == fingerprint(spec)
    and body["product_release"] is False
    and body["clock"] == file_sha(out / "clock.json")
    and body["tree"] == fingerprint(harbor_pack.inventory(root)),
    "Unexpected artefact or reader",
  )
  rows = read(root / "sources.json")
  if inputs:
    check(snapshot(*inputs)[0] == rows, "Source collection changed")
  data = read(root / "observations.json")
  g = cluster.Group(study, selected(spec, data), root / "scope", spec["engine"])
  stamp = read(root / "scope.json")
  g.restored(stamp)
  links = attach(rows, data, stamp)
  check(
    body["release"] == stamp["release"]
    and body["identity"] == fingerprint([spec, rows, data, stamp])
    and links == read(root / "links.json")
    and file_sha(path) == pin,
    "Changed problem binding",
  )
  return g, stamp, data, links, body


def seconds(t):
  return round(monotonic() - t, 6)


def build(roots, missing, out, adapter, tools, method, previous=None):
  start = monotonic()
  spec = adapter.policy()
  check(fingerprint(spec) == method and not out.exists() and not out.is_symlink(), "Wrong policy or output exists")
  for root in roots.values():
    lib.batches.separate(root, out)
  old = {}
  reuse = None
  if previous:
    lib.batches.separate(previous[0], out)
    prior, old_stamp, old, _, _ = trusted(*previous, spec, adapter.study)
    if old_stamp["release"]:
      reuse = (prior.result, old_stamp["release"])
  rows, parts = snapshot(roots, missing)
  active = {k: v for k, v in parts.items() if k not in old or old[k]["status"] == "error"}
  prepared = seconds(start)
  t = monotonic()
  fresh = adapter.reader.read_many(active, tools)
  check(fresh.keys() == active.keys(), "Reader response omitted a material")
  data = {k: (fresh[k] if k in active else old[k]) for k in parts}
  for row in rows.values():
    if row["missing"]:
      data[row["source"]] = dict(status="indeterminate", reason="missing_member")
  reading = seconds(t)
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as temp:
    work = Path(temp) / "build"
    root = work / "data"
    root.mkdir(parents=True)
    seal(root / "sources.json", rows)
    seal(root / "observations.json", data)
    t = monotonic()
    items = selected(spec, data)
    g = cluster.Group(adapter.study, items, root / "scope", spec["engine"])
    perf = selective.build(g.driver, g.src, g.result, g.engine, spec["delivery"], reuse) if items else None
    stamp = g.assemble(False)
    seal(root / "scope.json", stamp)
    links = attach(rows, data, stamp)
    seal(root / "links.json", links)
    solving = seconds(t)
    check(adapter.policy() == spec and snapshot(roots, missing)[0] == rows, "Input or toolset changed during issue")
    if previous:
      trusted(*previous, spec, adapter.study)
    clock = seal(
      work / "clock.json",
      dict(
        prepared=prepared,
        reading=reading,
        solving=solving,
        seconds=seconds(start),
        read=len(active),
        reused=len(parts) - len(active),
        build=perf,
        human_seconds=None,
        prior=previous[1] if previous else None,
      ),
    )
    receipt = seal(
      work / "receipt.json",
      dict(
        method=method,
        format=FORMAT,
        identity=fingerprint([spec, rows, data, stamp]),
        tree=fingerprint(harbor_pack.inventory(root)),
        release=stamp["release"],
        clock=clock,
        groups=len(rows),
        states=dict(Counter(v["status"] for v in links.values())),
        summary=stamp["summary"],
        product_release=False,
      ),
    )
    trusted(work, receipt, spec, adapter.study)
    check(not out.exists() and not out.is_symlink(), "Output exists")
    work.rename(out)
  return receipt


def score(roots, missing, out, receipt, adapter, key, design):
  spec = adapter.policy()
  inputs = (roots, missing)
  g, stamp, data, links, _ = trusted(out, receipt, spec, adapter.study, inputs)
  entry = links[key]
  check(entry["task"] and entry["status"] == "pass", "No admitted problem for this material")
  report = lib.batches.score(g.driver, g.src, g.result, stamp["release"], entry["task"], design)
  hard = report["decision"]
  check(
    hard["contract"] == stamp["entries"][entry["source"]]["contract"] and not hard["product_release"], "Wrong scope"
  )
  result = dict(receipt=receipt, group=key, source=entry["source"], task=entry["task"], product_release=False, **report)
  if hard["status"] == "pass" and hasattr(adapter, "deliver"):
    candidate = traced.loads(lib.qualified.candidate(design).decode())
    check(fingerprint(candidate) == hard["candidate"], "Design changed after judgement")
    result["deliverable"] = adapter.deliver(data[entry["source"]], candidate, hard)
  trusted(out, receipt, adapter.policy(), adapter.study, inputs)
  return result
