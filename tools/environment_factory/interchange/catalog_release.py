"""Compile mixed source folders to signed component records and independently scoreable Harbor releases."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import catalog_study as study  # noqa:E402
from catalog_study import lib, decode, check, fingerprint  # noqa:E402
from source_units import records  # noqa:E402
from intake import write, encode, digest, file_sha  # noqa:E402
from material import regular, separate  # noqa:E402
from harbor_pack import inventory  # noqa:E402
import partition  # noqa:E402

FORMAT = "texsys.catalog/1"
batches = lib.batches


def read(path):
  return lib.load(path, max_bytes=128 * 1024**2)


def modules():
  return {form["project"]: study.Driver(form) for form in study.tables()[0].values()}


def current():
  return dict(
    format=FORMAT,
    driver=file_sha(Path(__file__)),
    scanner=file_sha(Path(partition.__file__)),
    support={k: fingerprint(batches.freeze(d)) for k, d in modules().items()},
  )


def inputs(roots):
  check(0 < len(roots) <= 64 and len({s.resolve() for s in roots}) == len(roots), "Supply distinct source directories")
  check(all(not a.resolve().is_relative_to(b.resolve()) for a in roots for b in roots if a != b), "Overlapping roots")
  docs = {}
  paths = {}
  for i, root in enumerate(roots):
    index = partition.inventory(root)
    for key, item in sorted(index["entries"].items()):
      entry = f"{i:02}/" + key
      docs[entry] = item
      paths[entry] = root / key
  check(sum(d["bytes"] for d in docs.values()) <= 1024**3, "Raw data capacity exceeded")
  return docs, paths


def pieces(blob):
  # Use the same table rule for individual entries and complete multi-product registers.
  if blob.startswith((b"%PDF-", b"\x89PNG", b"%!PS", b"PK\x03\x04")) or b"\0" in blob:
    return [], "ancillary_or_binary"
  try:
    first = blob.decode("utf-8-sig").strip().split("\n", 1)[0]
  except UnicodeError:
    return [], "unsupported_encoding"
  if "," in first and not first.startswith(("#", "---")) and ":" not in first:
    try:
      parts = [([left, right], raw) for left, right, raw, _ in records(blob)]
    except (ValueError, IndexError, csv.Error, StopIteration, RuntimeError):
      return [], "malformed_table"
    if not 1 <= len(parts) <= 65536:
      return [], "empty_or_large_table"
    return parts, None
  return [(None, blob)], None


def scan(roots, prior=None):
  docs, locations = inputs(roots)
  chunks = {}
  links = {}
  evidence = {}
  excluded = {}
  seen = {}
  if prior:
    for v in read(prior / "raw.json").values():
      if v["read"]:
        seen[v["source"]] = v
  for key, ref in docs.items():
    if not 0 < ref["bytes"] <= 16 * 1024**2:
      excluded[key] = "empty_or_over_limit"
      continue
    blob = regular(locations[key])
    check(digest(blob) == ref["seal"], "Source changed during scan")
    fragments, issue = pieces(blob)
    if issue:
      excluded[key] = issue
      continue
    for coords, body in fragments:
      source = digest(body)
      name = fingerprint([key, coords])
      check(name not in links, "Duplicate source locator")
      links[name] = dict(path=key, lines=coords, source=source)
      if source in seen:
        evidence[name] = seen[source]
      elif blob.startswith((b"<svg", b"<?xml")):
        evidence[name] = dict(source=source, issues=["ancillary_xml"], read=False, facts={})
      else:
        chunks[name] = body
  ids = sorted(chunks)
  for j in range(0, len(ids), 256):
    block = {k: chunks[k] for k in ids[j : j + 256]}
    evidence.update(decode.raw_batch(block))
  check(set(evidence) == set(links), "Missing projection")
  support = decode.reconcile(evidence)
  return dict(docs=docs, links=links, raw=evidence, readings=support, unhandled=excluded), sum(
    1 for d in links.values() if d["source"] in seen
  )


def reference(data):
  rows = data["readings"]
  eligible = {r["source"]: r for r in rows.values() if r["status"] == "pass"}
  return dict(
    format=FORMAT,
    engine=fingerprint(current()),
    inputs=fingerprint(data["docs"]),
    fixtures=study.anchors(eligible, study.tables()[1]["cabinets"]),
  )


def load_anchors(path, pin):
  check(file_sha(path) == pin, "Changed anchors")
  info = read(path)
  check(info["format"] == FORMAT and info["engine"] == fingerprint(current()), "Mismatched component environment")
  return info["fixtures"]


def link(r, stack, program):
  if r["status"] != "pass":
    return None, None, r["issues"][0]
  source = r["namespace"]
  pair = {"device": "rack", "rack": "device"}.get(source)
  if pair and pair not in stack:
    return None, None, "missing_reference_component"
  try:
    rule = study.recipe(source, r["facts"], stack, program)
  except lib.Outside as e:
    return None, None, str(e)
  lineage = {k: r[k] for k in ("source", "schema", "entity", "support", "coordinates", "signals")}
  component = {k: stack[pair][k] for k in ("source", "support")} if pair else None
  item = dict(kind="texsys.interchange/1", facts=rule["observed"], lineage=lineage, component=component, role=source)
  return rule["family"], item, None


def project(data, refs, root):
  program = study.tables()
  store = defaultdict(dict)
  joins = {}
  for key, row in sorted(data["readings"].items()):
    name, doc, issue = link(row, refs, program)
    if not name:
      joins[key] = dict(status="indeterminate", issue=issue)
      continue
    blob = encode(doc)
    code = digest(blob)[7:]
    stores = store[name]
    if code not in stores:
      file = root / "materials" / name / code
      file.parent.mkdir(exist_ok=True, parents=True)
      with file.open("xb") as f:
        f.write(blob)
      stores[code] = key
    joins[key] = dict(project=name, material=code)
  return joins, store


def aggregate(joins, data, root, used):
  heads = {}
  for name in used:
    path = root / "products" / name / "release"
    index = read(path / "inputs.json")["entries"]
    report = read(path / "report.json")
    for mid, reg in index.items():
      source = reg["subject"]
      item = report["subjects"][source]
      heads[(name, mid)] = dict(
        source=source,
        status=item["admission"],
        stage=item["stage"],
        issue=item.get("blocker"),
        task=item.get("task"),
        form=item.get("form"),
        contract=item.get("contract"),
      )
  for value in joins.values():
    if "material" in value:
      value.update(heads[(value["project"], value["material"])])
  summary = {}
  for label in sorted({r.get("namespace", "unknown") for r in data["readings"].values()}):
    records = [k for k, r in data["readings"].items() if r.get("namespace", "unknown") == label]
    local = [joins[k] for k in records]
    passed = [k for k in records if joins[k]["status"] == "pass"]
    summary[label] = dict(
      entries=len(records),
      read=sum(data["readings"][k]["read"] for k in records),
      projected=sum(data["readings"][k]["status"] == "pass" for k in records),
      linked=sum("material" in r for r in local),
      admission=dict(Counter(r["status"] for r in local)),
      issues=dict(Counter(r["issue"] for r in local if r.get("issue"))),
      entities=len({data["readings"][k]["entity"] for k in passed}),
      tasks=len({joins[k]["task"] for k in passed}),
      forms=len({joins[k]["form"] for k in passed}),
    )
  return summary


def durable(out):
  tree = inventory(out)
  # Check all bytes on read. Semantic comparison substitutes deterministic child pins for their timings.
  semantic = {
    k: v
    for k, v in tree.items()
    if k != "clock.json"
    and not (
      k.startswith("products/") and len(k.split("/")) == 3 and k.split("/")[-1] in {"receipt.json", "timing.json"}
    )
  }
  return dict(tree=fingerprint(tree), semantic=fingerprint(semantic), files=len(tree))


def trusted(out, pin, roots=None):
  check(
    pin
    and not out.is_symlink()
    and {p.name for p in out.iterdir()} == {"run", "receipt.json"}
    and file_sha(out / "receipt.json") == pin,
    "Run does not match external receipt",
  )
  doc = read(out / "receipt.json")
  run = out / "run"
  check(
    doc["format"] == FORMAT and doc["engine"] == fingerprint(current()) and doc["inventory"] == durable(run),
    "Engine or evidence drift",
  )
  if roots is not None:
    check(read(run / "docs.json") == inputs(roots)[0], "Source materials changed")
  return run


def build(roots, out, anchor=None, prior=None, expected=None):
  t = perf_counter()
  for root in roots:
    separate(root, out)
  for registered in (prior, anchor):
    if registered:
      separate(registered[0], out)
  check(not out.exists() and not out.is_symlink(), "Use a new result directory")
  policy = current()
  engine = fingerprint(policy)
  check(not expected or expected == engine, "Wrong engine pin")
  refs = load_anchors(*anchor) if anchor else {}
  previous = trusted(*prior) if prior else None
  old = read(previous / "summary.json")["batches"] if previous else {}
  start = perf_counter()
  data, copied = scan(roots, previous)
  decoded = perf_counter()
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    temp = Path(tmp) / "product"
    work = temp / "run"
    for name, rows in data.items():
      f = work / (name + ".json")
      f.parent.mkdir(parents=True, exist_ok=True)
      with f.open("xb") as stream:
        stream.write(encode(rows) + b"\n")
    write(work / "engine.json", policy)
    write(work / "references.json", refs)
    joins, store = project(data, refs, work)
    linked = perf_counter()
    results = {}
    drivers = modules()
    clocks = {}
    for name, items in sorted(store.items()):
      check(len(items) <= 4096, "Split overlarge coupled inputs before release")
      base = None
      if name in old:
        base = (previous / "products" / name, old[name]["content"])
      info = batches.build(
        drivers[name], work / "materials" / name, work / "products" / name, policy["support"][name], base
      )
      clocks[name] = {k: info.pop(k) for k in ("cached", "elapsed_ms")}
      results[name] = info
    loaded = perf_counter()
    rollup = aggregate(joins, data, work, results)
    write(work / "decisions.json", joins)
    summary = dict(
      engine=engine,
      anchors=anchor[1] if anchor else None,
      source_count=len(data["docs"]),
      unhandled=len(data["unhandled"]),
      records=len(joins),
      stages=rollup,
      batches=results,
    )
    write(work / "summary.json", summary)
    check(policy == current() and data["docs"] == inputs(roots)[0], "Data or compiler changed during build")
    if anchor:
      check(refs == load_anchors(*anchor), "References changed")
    if prior:
      trusted(*prior)
    end = perf_counter()
    times = dict(
      read_s=decoded - start,
      project_s=linked - decoded,
      solve_release_s=loaded - linked,
      rehash_s=end - loaded,
      total_before_seal_s=end - t,
      previous=prior[1] if prior else None,
      cached_rows=copied,
      batches=clocks,
    )
    write(work / "clock.json", times)
    check(not out.exists() and not out.is_symlink(), "Destination appeared")
    doc = dict(format=FORMAT, engine=engine, inventory=durable(work))
    write(temp / "receipt.json", doc)
    temp.rename(out)
  return dict(
    pin=file_sha(out / "receipt.json"), seconds=perf_counter() - t, semantic=doc["inventory"]["semantic"], **summary
  )


def score(roots, out, pin, name, task, design):
  run = trusted(out, pin, roots)
  driver = modules()[name]
  child = read(run / "summary.json")["batches"][name]
  verdict = batches.score(driver, run / "materials" / name, run / "products" / name, child["content"], task, design)
  trusted(out, pin, roots)
  return verdict


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("action", choices=["freeze", "reference", "build", "verify", "score"])
  parser.add_argument("paths", type=Path, nargs="*")
  parser.add_argument("--out", type=Path)
  parser.add_argument("--expect")
  parser.add_argument("--reference", type=Path)
  parser.add_argument("--reference-pin")
  parser.add_argument("--reuse", type=Path)
  parser.add_argument("--reuse-pin")
  parser.add_argument("--project")
  parser.add_argument("--task")
  parser.add_argument("--submission", type=Path)
  a = parser.parse_args()
  status = 0
  try:
    if a.action == "freeze":
      result = dict(engine=fingerprint(current()))
    elif not a.paths or not a.out:
      parser.error("Specify sources and --out")
    elif a.action == "reference":
      data, _ = scan(a.paths)
      write(a.out, reference(data))
      result = dict(reference=file_sha(a.out))
    elif a.action == "build":

      def pair(x, y):
        check(bool(x) == bool(y), "Specify both path and digest")
        return (x, y) if x else None

      result = build(a.paths, a.out, pair(a.reference, a.reference_pin), pair(a.reuse, a.reuse_pin), a.expect)
      admitted = [r["admission"] for r in result["stages"].values()]
      status = 2 if any(r.get("error") for r in admitted) else (0 if any(r.get("pass") for r in admitted) else 3)
    elif a.action == "score":
      result = score(a.paths, a.out, a.expect, a.project, a.task, a.submission)
      status = {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}[result["status"]]
    else:
      result = read(trusted(a.out, a.expect, a.paths) / "summary.json")
      status = 2 if any(r["admission"].get("error") for r in result["stages"].values()) else 0
  except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError) as err:
    result = dict(status="error", reason=str(err)[:240], kind=type(err).__name__)
    status = 2
  print(encode(result).decode())
  return status


if __name__ == "__main__":
  raise SystemExit(main())
