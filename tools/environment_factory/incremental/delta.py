"""Compile only changed subjects and missing representatives. Export to the unmodified evaluator format."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import snapshots as transport  # noqa:E402
import domains  # noqa:E402
from domains import raw, grouped, fingerprint, check, file_sha, write  # noqa:E402
from snapshots import BATCH, HARBOR, Tree  # noqa:E402
import harbor_pack  # noqa:E402
import material  # noqa:E402
import intake  # noqa:E402
from pipeline import valid_out  # noqa:E402

batches = raw.batches
delivery = batches.delivery


def timer(t):
  return 1000 * (perf_counter() - t)


def implementation():
  paths = [
    Path(m.__file__) for m in (transport, domains, grouped, material, intake, harbor_pack, raw, batches, delivery)
  ]
  paths.extend(
    [Path(__file__), domains.FACTORY / "time_series/uv.lock", domains.FACTORY / "time_series/pyproject.toml"]
  )
  return fingerprint({str(p.relative_to(domains.lib.ROOT)): file_sha(p) for p in paths})


def anchor(domain, source):
  # A long-lived process must also reject on-disk replacement of the index it already holds in memory.
  if domain.guard:
    reader = domain.driver
    check(file_sha(reader.root / "pool.json") == reader.pin, "Changed group registry")
    for kind, v in reader.versions.items():
      check(file_sha(reader.root / "catalog" / (kind + ".json")) == v, "Changed projection index")
  return domain.check(source)


def packed(obj):
  return (json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()


def manifest(snapshot):
  if HARBOR not in snapshot.paths:
    return {}, {}
  doc = tomllib.loads(snapshot.get(HARBOR + "/dataset.toml").decode())
  roster = {t["name"].rsplit("/", 1)[-1]: t for t in doc["tasks"]}
  entries = snapshot.read(HARBOR + "/qa.json")["results"]
  check(len(roster) == len(doc["tasks"]) and roster.keys() == entries.keys(), "Duplicate or incomplete release")
  return roster, entries


def harbor(driver, old, tree, report, engine, tmp):
  reused, received = manifest(old)
  pending = []
  chosen = {k: v for k, v in report["tasks"].items() if k == v["representative"]}
  if not chosen:
    return None, 0, 0
  for name, item in chosen.items():
    if name in reused and received[name]["contract"] == item["contract"]:
      continue
    unit = tree.read(BATCH + "/parts/" + item["source"] + "/packet.json")
    check(unit["name"] == name and unit["profile"]["digest"] == item["contract"], "Changed grouping")
    pending.append(unit)
  scope = driver.SCOPE
  fresh = Tree()
  if pending:
    out = tmp / "delta"
    delivery.bundle(
      out,
      pending,
      engine,
      project=scope["project"],
      version=scope["version"],
      title=scope["title"],
      kernel=driver.kernel,
      checker=driver.proof,
      instruction=driver.prompt,
    )
    fresh.capture(HARBOR, out)
  minted, published = manifest(fresh)
  dataset = delivery.DatasetManifest(
    dataset=dict(
      name="texsys/" + scope["project"], version=scope["version"] + "-" + engine[7:23], description=scope["title"]
    )
  )
  checks = {}
  for name, item in sorted(chosen.items()):
    new = name in minted
    task = (minted if new else reused)[name]
    row = (published if new else received)[name]
    check(row["contract"] == item["contract"], "Reassigned task")
    dataset.tasks.append(delivery.DatasetTaskRef(**task))
    tree.graft(fresh if new else old, HARBOR + "/tasks/" + name)
    checks[name] = row
  tree.file(HARBOR + "/dataset.toml", (dataset.to_toml().rstrip() + "\n").encode())
  tree.file(HARBOR + "/qa.json", packed(dict(receipt=engine, results=checks)))
  return dict(classes=len(chosen), content=fingerprint(tree.under(HARBOR))), len(pending), len(chosen) - len(pending)


def evaluate(driver, units, inputs, engine, old, tree, tmp, policy):
  start = perf_counter()
  previous = old.read(BATCH + "/report.json")["subjects"] if BATCH in old.paths else {}
  subjects = {}
  results = {}
  representatives = {}
  cached = []
  costs = {}
  for code, unit in units.items():
    base = BATCH + "/parts/" + code
    before = previous.get(code)
    if before and before["source"] == unit.signature and before["admission"] != "error":
      t = perf_counter()
      row = before
      if base in old.paths:
        tree.graft(old, base)
      cached.append(code)
      costs[code] = dict(reuse_ms=timer(t))
    else:
      path = tmp / "parts" / code
      row, costs[code] = batches.one(driver, unit, path, engine)
      if path.exists():
        tree.capture(base, path)
    subjects[code] = row
    if row["admission"] != "pass":
      continue
    name = row["task"]
    rep = representatives.setdefault(row["form"], name)
    check(name not in results, "Repeated task")
    results[name] = dict(source=code, form=row["form"], representative=rep, contract=row["contract"])
  report = dict(format=batches.VERSION, engine=engine, subjects=subjects, tasks=results)
  start_pack = perf_counter()
  published, new, retained = harbor(driver, old, tree, report, engine, tmp)
  counts = dict(
    format=batches.VERSION,
    engine=engine,
    materials=len(subjects),
    documents=inputs["documents"],
    files=inputs["files"],
    stages=dict(Counter(v["stage"] for v in subjects.values())),
    admission=dict(Counter(v["admission"] for v in subjects.values())),
    blockers=dict(Counter(v["blocker"] for v in subjects.values() if "blocker" in v)),
    records=len(results),
    classes=len(representatives),
    delivery=published,
    product_releases=0,
  )
  for key, data in (("summary", counts), ("report", report), ("inputs", inputs), ("engine", policy)):
    tree.file(BATCH + "/" + key + ".json", packed(data))
  return report, dict(
    cached=cached, measurements=costs, harbor_ms=timer(start_pack), total_ms=timer(start), minted=new, retained=retained
  )


def compile_group(driver, origin, old, tree, tmp):
  setup = raw.freeze(driver)
  engine = fingerprint(setup)
  catalog = raw.partition.inventory(origin)
  prior = None
  if old.paths:
    prior = tmp / "existing"
    old.publish("projection", prior)
  stage = tmp / "projection"
  write(stage / "engine.json", setup)
  write(stage / "index.json", catalog)
  items, intervals, reused = raw.populate(driver, origin, catalog, stage, engine, prior)
  timing = None
  if (stage / "data").exists():
    units, inputs = raw.discover(stage / "data")
    report, timing = evaluate(driver, units, inputs, fingerprint(setup["domain"]), old, tree, tmp, setup["domain"])
    summary = raw.summarize(items, report, inputs["entries"])
    check(raw.discover(stage / "data")[1] == inputs, "Changed physical inputs")
  else:
    summary = raw.summarize(items, dict(tasks={}), {})
  check(not summary["decisions"].get("error"), "Failed evaluation must be investigated")
  write(stage / "report.json", summary)
  tree.capture("projection", stage)
  check(raw.freeze(driver) == setup and raw.partition.inventory(origin) == catalog, "Changing input")
  return summary, dict(sources=intervals, reused=reused), timing


def create(domain, source, dest, previous=None):
  start = perf_counter()
  material.separate(source, dest)
  valid_out(dest)
  policy = implementation()
  original = anchor(domain, source)
  old = Tree()
  if previous:
    material.separate(source, previous[0])
    material.separate(previous[0], dest)
    old, _ = transport.read_snapshot(previous[0], previous[1], policy, domain.pin)
  scan = timer(start)
  current = Tree()
  with TemporaryDirectory(dir=dest.parent) as temp:
    tmp = Path(temp)
    with grouped.view(domain.driver, source) as (adapted, origin):
      summary, intervals, work = compile_group(adapted, origin, old, current, tmp)
    info = dict(scan_ms=scan, total_ms=timer(start), **intervals)
    stage = tmp / "archive.zip"
    result = current.pack(stage, policy, domain.pin, dict(projection=info, domain=work))
    if previous:
      check(file_sha(previous[0]) == previous[1], "Cache changed before finalization")
    check(original == anchor(domain, source) and implementation() == policy, "Input or producer changed")
    check(not dest.exists() and not dest.is_symlink(), "Destination no longer fresh")
    stage.rename(dest)
  return dict(
    **result,
    cached=info["reused"],
    classes=summary["classes"],
    tasks=summary["tasks"],
    counts=summary["decisions"],
    work=work
    and dict(minted=work["minted"], retained=work["retained"], cached=len(work["cached"]), pack_ms=work["harbor_ms"]),
    elapsed_ms=timer(start),
  )


def verify(domain, source, archive, pin, *, destination=None):
  material.separate(source, archive)
  if destination:
    material.separate(source, destination)
    material.separate(archive, destination)
    valid_out(destination)
  marker = anchor(domain, source)
  method = implementation()
  tree, obj = transport.read_snapshot(archive, pin, method, domain.pin)
  # Full export goes through the original checker, which already compares the raw index.
  if destination:
    with TemporaryDirectory(dir=destination.parent) as tmp:
      out = Path(tmp) / "published"
      tree.publish("projection", out / "projection")
      write(out / "timing.json", obj["timing"]["projection"])
      write(
        out / "receipt.json",
        dict(format=raw.FORMAT, body=obj["body"], content=obj["content"], timing=file_sha(out / "timing.json")),
      )
      if obj["body"]["batch"]:
        batch = out / "batch"
        tree.publish(BATCH, batch / "release")
        write(batch / "timing.json", obj["timing"]["domain"])
        write(
          batch / "receipt.json",
          dict(
            format=batches.VERSION,
            content=obj["body"]["batch"],
            engine=fingerprint(batches.freeze(domain.driver)),
            timing=file_sha(batch / "timing.json"),
          ),
        )
      grouped.trusted(domain.driver, source, out, obj["content"])
      check(
        marker == anchor(domain, source) and method == implementation() and file_sha(archive) == pin,
        "Inputs changed before publication",
      )
      check(not destination.exists() and not destination.is_symlink(), "Existing publication")
      out.rename(destination)
  else:
    with grouped.view(domain.driver, source) as (adapted, current):
      check(
        tree.read("projection/index.json") == raw.partition.inventory(current)
        and tree.read("projection/engine.json") == raw.freeze(adapted),
        "Changed source collection",
      )
    check(
      marker == anchor(domain, source) and method == implementation() and file_sha(archive) == pin,
      "Changed during verification",
    )
  return obj["content"], tree.read("projection/report.json")
