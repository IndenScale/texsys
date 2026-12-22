"""Compare producing a complete release after one extra signed observation, holding intake fixed."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from statistics import median
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory/incremental"))
import delta  # noqa:E402
from delta import check, fingerprint, timer, batches, raw, Tree  # noqa:E402


def previous(driver, source, target, prior):
  started = perf_counter()
  stats = batches.build(driver, source, target, prior=prior)
  batches.trusted(driver, target, stats["content"])
  return dict(
    elapsed=timer(started),
    content=stats["content"],
    groups=stats["classes"],
    retained=stats["cached"],
    records=stats["records"],
  )


def reusable(driver, source, target, cache, prior):
  started = perf_counter()
  policy = batches.freeze(driver)
  if prior:
    check(fingerprint(cache.under(delta.BATCH)) == prior, "Untrusted insertion base")
    cache.validate()
  tree = Tree()
  units, index = raw.discover(source)
  with TemporaryDirectory(dir=target.parent) as tmp:
    report, work = delta.evaluate(driver, units, index, fingerprint(policy), cache, tree, Path(tmp), policy)
  tree.validate()
  token = fingerprint(tree.under(delta.BATCH))
  check(raw.discover(source)[1] == index and batches.freeze(driver) == policy, "Mutable experiment")
  ready = timer(started)
  tree.publish(delta.BATCH, target)
  return tree, dict(
    elapsed=timer(started),
    content=token,
    groups=work["minted"] + work["retained"],
    retained=len(work["cached"]),
    records=len(report["tasks"]),
    in_memory=ready,
    packages=work["retained"],
    issued=work["minted"],
  )


def compare(driver, projection, archive, space, salt, count=12):
  items = raw.partition.inventory(projection)["entries"]
  sequence = sorted(items, key=lambda k: fingerprint([salt, k, items[k]["seal"]]))
  check(0 < count < len(sequence) and all("/" not in k for k in items), "Expected a flat projected collection")
  inputs = space / "items"
  inputs.mkdir()
  for key in sequence[count:]:
    shutil.copyfile(projection / key, inputs / key)
  steps = []
  prior = None
  cache = Tree()
  for i, key in enumerate([None, *sequence[:count]]):
    step = space / f"s{i}"
    step.mkdir()
    t = perf_counter()
    if key is not None:
      shutil.copyfile(projection / key, inputs / key)
    copied = timer(t)
    stock = step / "ordinary"
    target = step / "reuse"
    if i % 2 == 0:
      old = previous(driver, inputs, stock, prior)
    snapshot, new = reusable(driver, inputs, target, cache, prior[1] if prior else None)
    if i % 2 == 1:
      old = previous(driver, inputs, stock, prior)
    check(all(old[v] == new[v] for v in ("content", "groups", "retained", "records")), "Unequal hydrated release")
    if prior:
      check(len(sequence) - count + i - 1 == old["retained"], "Existing work was dropped")
    if key:
      subject = raw.discover(inputs)[1]["entries"][key]["subject"]
      added = snapshot.read(delta.BATCH + "/report.json")["subjects"][subject]["admission"]
      check(added in {"pass", "indeterminate"}, "Cannot count execution failures")
    else:
      subject = added = None
    steps.append(dict(copy_ms=copied, subject=subject, admission=added, source=key, stock=old, incremental=new))
    prior = stock, old["content"]
    cache = snapshot
  check(
    prior[1] == archive and raw.partition.inventory(projection) == raw.partition.inventory(inputs),
    "Final receipt changed",
  )
  cases = steps[1:]
  stats = {}
  for policy in ("stock", "incremental"):
    values = [row[policy]["elapsed"] + row["copy_ms"] for row in cases]
    stats[policy] = dict(median_ms=median(values), total_ms=sum(values), min_ms=min(values), max_ms=max(values))
  stats.update(
    improved=sum(t["incremental"]["elapsed"] < t["stock"]["elapsed"] for t in cases),
    passed=sum(t["admission"] == "pass" for t in cases),
    runs=count,
    reused=sum(x["incremental"]["packages"] for x in cases),
    packages=sum(x["stock"]["groups"] for x in cases),
  )
  return dict(
    format="texsys.delivery.signed-insertion/1",
    delta=delta.implementation(),
    program=delta.file_sha(Path(__file__)),
    reference=archive,
    salt=salt,
    measurements=steps,
    stats=stats,
  )
