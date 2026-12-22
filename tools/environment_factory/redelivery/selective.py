"""Build a complete, externally verifiable scoped batch while reissuing only changed representatives."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / n) for n in ("scoped", "incremental")]
import traced  # noqa:E402
import delta  # noqa:E402
from traced import check, fingerprint, file_sha, lib  # noqa:E402

batches = lib.batches


def producer():
  check(batches is delta.batches and lib.delivery is delta.delivery, "Inconsistent task environment")
  return fingerprint(dict(driver=file_sha(Path(__file__)), reuse=delta.implementation()))


def capture(driver, previous, expected, src, dest):
  old = delta.Tree()
  if previous:
    path, pin = previous
    batches.separate(src, path)
    batches.separate(path, dest)
    # The external pin authenticates the earlier complete population. A new population may drop approved units.
    folder = batches.trusted(driver, path, pin)
    old.capture(delta.BATCH, folder)
    old.validate()
    check(
      fingerprint(old.under(delta.BATCH)) == pin and old.read(delta.BATCH + "/engine.json") == expected,
      "Previous delivery changed",
    )
  return old


def integrity(tree, inputs, report):
  tree.validate()
  batch = delta.BATCH
  check(tree.read(batch + "/inputs.json") == inputs, "Unexpected input index")
  check(delta.packed(tree.read(batch + "/report.json")) == delta.packed(report), "Report changed")
  check(not any(m["admission"] == "error" for m in report["subjects"].values()), "Evaluation error blocks publication")
  representatives = {name for name, info in report["tasks"].items() if info["representative"] == name}
  roster, checks = delta.manifest(tree)
  check(roster.keys() == checks.keys() == representatives, "Incomplete delivery")
  for name, info in report["tasks"].items():
    packet = tree.read(batch + "/parts/" + info["source"] + "/packet.json")
    lead = report["tasks"][info["representative"]]
    check(
      packet["name"] == name and packet["profile"]["digest"] == info["contract"] and lead["form"] == info["form"],
      "Changed contract or representative",
    )
    if name in representatives:
      check(checks[name]["contract"] == info["contract"], "Stale environment")
  return fingerprint(tree.under(batch))


def build(driver, source, out, engine, method, previous=None, *, expected=None):
  t = monotonic()
  batches.separate(source, out)
  batches.valid_out(out)
  policy = batches.freeze(driver)
  check(
    isinstance(driver, traced.Driver) and producer() == method and fingerprint(policy) == engine,
    "Unexpected evaluator or exporter",
  )
  units, inputs = batches.discover(source)
  driver.check_sources(inputs)
  check(
    inputs["files"] == inputs["documents"] == len(units) and all(not u.log for u in units.values()),
    "Unregistered companions or duplicate observation",
  )
  old = capture(driver, previous, policy, source, out)
  prepared = monotonic()
  with TemporaryDirectory(dir=out.parent) as d:
    work = Path(d)
    tree = delta.Tree()
    report, clock = delta.evaluate(driver, units, inputs, engine, old, tree, work, policy)
    pin = integrity(tree, inputs, report)
    check(expected is None or pin == expected, "Output does not match the approved release")
    compiled = monotonic()
    result = work / "complete"
    tree.publish(delta.BATCH, result / "release")
    clock.update(
      scan_ms=(prepared - t) * 1000,
      total_ms=(monotonic() - t) * 1000,
      producer=method,
      binding_ms=(compiled - prepared) * 1000,
    )
    lib.write(result / "timing.json", clock)
    lib.write(
      result / "receipt.json",
      dict(format=batches.VERSION, content=pin, engine=engine, timing=file_sha(result / "timing.json")),
    )
    driver.trusted(result, pin)
    if previous:
      batches.trusted(driver, *previous)
    check(
      policy == batches.freeze(driver) and method == producer() and inputs == batches.discover(source)[1],
      "Input or method changed",
    )
    check(not out.exists() and not out.is_symlink(), "Unexpected output")
    result.rename(out)
  return dict(
    content=pin,
    seconds=round(monotonic() - t, 6),
    reuse=len(clock["cached"]),
    minted=clock["minted"],
    retained=clock["retained"],
    core_ms=clock["total_ms"],
    export_ms=clock["harbor_ms"],
    method=method,
  )
