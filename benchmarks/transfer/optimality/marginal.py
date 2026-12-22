"""Reissue an engineering portfolio after adding one raw subject at a time."""

from __future__ import annotations
from argparse import ArgumentParser
from hashlib import sha256
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registration as reg  # noqa:E402
from registration import overlay as opt, check, file_sha, read, save  # noqa:E402
from inventory import outcome, distribution  # noqa:E402

SALT = "texsys/v19/marginal/"


def select(pool):
  def rank(name):
    return sha256((SALT + name).encode()).digest()

  picked = []
  for kind in sorted({v["kind"] for v in pool.values()}):
    picked.extend(sorted((k for k, v in pool.items() if v["kind"] == kind), key=rank)[:3])
  return sorted(picked, key=rank)


def projection(report, src):
  tasks = {}
  for group in report["deliveries"]:
    path = src / "release/harbor" / group
    for task in sorted((path / "tasks").iterdir()):
      tasks[group + "/" + task.name] = opt.digest(opt.inventory(task))
    tasks[group + "/qa"] = opt.digest(read(path / "qa.json")["results"])
  return dict(
    data=opt.digest([report[k] for k in ("compiler", "contracts", "excluded", "summary")]),
    tasks=opt.digest(tasks),
    proofs=opt.digest(opt.inventory(src / "release/proofs")) if report["summary"]["certified"] else None,
  )


def measure(home, seal, pin, label):
  reg.verify(home, seal)
  enhanced, old, _, pool = outcome(home, pin)
  before = read(home / "before/receipt.json")["tree"]["semantic"]
  overlay = projection(enhanced, home / "unseen-first")
  root = home / label
  root.mkdir()
  added = select(pool)
  save(root / "selection.json", dict(groups=added, policy=seal, salt=SALT))
  steps = []

  def copy(k):
    for f, meta in pool[k]["files"].items():
      check(opt.derive.partition.stream(home / "panel/raw" / k / f, raw / k / f) == meta, "Input changed")

  with TemporaryDirectory(dir=root) as tmp:
    stage = Path(tmp)
    raw = stage / "raw"
    for k in sorted(pool.keys() - set(added)):
      copy(k)
    prior = None
    previous = {}
    for i, unit in enumerate([None] + added):
      start = perf_counter()
      if unit:
        copy(unit)
      c = opt.factory.elapsed(start)
      mark = perf_counter()
      base = stage / ("base-" + str(i))
      issued = opt.factory.build(raw, base, reg.st.REVISION, reuse=prior, workers=4)
      hard = opt.factory.elapsed(mark)
      mark = perf_counter()
      out = stage / ("proof-" + str(i))
      proof = opt.supply(raw, base, issued["receipt"], out, reg.ENGINE)
      quality = opt.factory.elapsed(mark)
      elapsed = opt.factory.elapsed(start)
      report = read(base / "run/report.json")
      verdict = read(out / "release/report.json")
      profile = projection(verdict, out)
      measures = {
        k: report["summary"][k] for k in ("groups", "with_tasks", "classes", "contracts", "observed", "verified")
      }
      measures.update({k: proof["summary"][k] for k in ("certified", "forms", "improved", "packages")})
      record = {}
      if unit:
        candidates = [v for v in report["groups"].values() if v["source"] == unit]
        check(len(candidates) == 1 and measures["groups"] == previous["groups"] + 1, "Different insertion set")
        record = candidates[0]
      row = dict(
        key=unit,
        kind=pool[unit]["kind"] if unit else None,
        group=record,
        status=record.get("admission"),
        modes=issued["modes"],
        counts=measures,
        change={k: v - previous[k] for k, v in measures.items()} if unit else {},
        milliseconds=dict(total=elapsed, copy=c, build=hard, proof=quality),
        evidence=profile,
        scope=issued["content"],
      )
      row["receipt"] = save(
        root / f"step-{i:02}.json",
        dict(
          row=row,
          raw=issued,
          proof=proof,
          old_receipt=read(base / "receipt.json"),
          receipt=read(out / "receipt.json"),
          hard_cost=read(base / "metrics.json"),
          cost=read(out / "cost.json"),
        ),
      )
      steps.append(row)
      previous = measures
      prior = base, issued["receipt"]
      print(i, unit, row["kind"], round(elapsed), row["change"], flush=True)
    check(report == old and before == issued["content"] and overlay == profile, "Cold comparison failed")
  reg.verify(home, seal)

  def timings(seq):
    return {k: distribution(v["milliseconds"][k] for v in seq) for k in ("total", "build", "proof", "copy")}

  actual = steps[1:]
  summary = dict(
    format="texsys.optimality.insertion/1",
    registration=seal,
    overlay=pin,
    method=file_sha(Path(__file__)),
    history=steps,
    selection=file_sha(root / "selection.json"),
    overall=timings(actual),
    by_source={kind: timings([v for v in actual if v["kind"] == kind]) for kind in sorted({v["kind"] for v in actual})},
    outcomes=dict(Counter(v["status"] for v in actual)),
    human_seconds=None,
    cold_equal=True,
  )
  print(save(home / (label + ".json"), summary), summary["overall"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("seal")
  p.add_argument("pin")
  p.add_argument("label")
  a = p.parse_args()
  measure(a.home.resolve(), a.seal, a.pin, a.label)
