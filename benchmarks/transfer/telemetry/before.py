"""Run both pre-existing intake and capacity commands against opaque publisher bytes."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "tools/environment_factory/sizing"), str(HERE)]
import sizing  # noqa: E402
from capture import check, load, write, valid, file_sha, scripts  # noqa: E402

POOL = "sha256:1b05d60701692f1fe54513e04465c95d5676c6a0f53056ee2f7d6434032cc7d8"
INBOX = "sha256:ddebd960b0b6919ee2966d36d75a2497299bf0ebd2a4017f3a87648bc035ecc2"
CAPACITY = "sha256:f01d82c8dab2d969d406a77843032cbfc230c18108c7e02d6d1d315d2fe1a810"


def scope(work, split):
  source = work / "pool.json"
  check(file_sha(source) == POOL, "Source list changed")
  pool = load(source)
  check(scripts() == pool["programs"], "Acquisition drift")
  items = {}
  folder = work / "originals" / split
  for key, group in pool["sources"].items():
    if group["split"] != split:
      continue
    for i, entry in enumerate(group["selected"]):
      relative = f"{key}/" + entry["path"]
      path = folder / relative
      ok = path.is_file()
      check(not path.is_symlink() and (not ok or valid(path, entry)), "Original not verified")
      items[f"{key}-{i + 1:02d}"] = dict(
        path=relative, group=key, seal=file_sha(path) if ok else None, size=entry["bytes"]
      )
  check(
    {f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()}
    == {x["path"] for x in items.values() if x["seal"]},
    "Untracked material",
  )
  return items


def measure(work, split):
  out = work / ("prior-" + split)
  target = work / ("prior-" + split + ".json")
  check(not out.exists() and not target.exists(), "Do not overwrite earlier evidence")
  inputs = scope(work, split)
  report = {}
  versions = dict(intake=INBOX, capacity=CAPACITY)
  check(
    sizing.fingerprint(sizing.freeze()) == CAPACITY and sizing.fingerprint(sizing.pipeline.freeze()) == INBOX,
    "Baseline changed",
  )
  for key, item in inputs.items():
    row = {"source": item}
    report[key] = row
    if item["seal"] is None:
      continue
    src = work / "originals" / split / item["path"]
    for method, fn in [("intake", sizing.pipeline.build), ("capacity", sizing.build)]:
      start = perf_counter()
      try:
        data = fn(
          src, out / key / method, **({"require_engine": INBOX} if method == "intake" else {"expected": CAPACITY})
        )
        row[method] = dict(
          status="pass" if data["classes"] else "error" if data["admission"].get("error") else "indeterminate",
          result=data,
        )
      except ValueError as e:
        row[method] = dict(
          status="indeterminate" if str(e) == "File too large for the local import policy" else "error",
          reason=str(e)[:100],
        )
      row[method]["elapsed_ms"] = sizing.ms(start)
  check(scope(work, split) == inputs, "Changed source after measurement")
  write(
    target,
    dict(
      format="texsys.thermal.baseline/1",
      pool=POOL,
      engines=versions,
      program=file_sha(Path(__file__)),
      split=split,
      records=report,
    ),
  )
  print(split, file_sha(target))
  if split == "dev":
    print(
      {
        m: [
          sum(1 for z in report.values() if z.get(m, {}).get("status") == q) for q in ("pass", "indeterminate", "error")
        ]
        for m in versions
      }
    )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split", choices=["dev", "reserve", "superseded"])
  args = p.parse_args()
  measure(args.work.resolve(), args.split)
