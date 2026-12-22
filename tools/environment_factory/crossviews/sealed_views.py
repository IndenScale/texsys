"""Check original groups and every materialized projection even on cache hits and standalone scoring."""

from __future__ import annotations
from argparse import ArgumentParser
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import indexed  # noqa:E402
from paired_input import Collection, check, grouped, source_batch, fingerprint, file_sha, address  # noqa:E402

POOL = "sha256:caf12d144b709bdf1e94a49215d8477b03c61d70f43380d1ef2124d86e671321"
ENGINE = "sha256:12ab7f4c753bab64ff4a32fdf470491c76890c3095a92c563f2853daba20b6c4"


def checked_projection(root, kind, entry):
  file = root / "catalog" / kind / (entry["token"] + ".json")
  check(file.resolve() == file and file.is_file() and file_sha(file) == entry["view"], "Changed decoded projection")


class Study:
  def __init__(self, origin):
    self.root = origin.resolve()
    self.driver = Collection(indexed, self.root, POOL)
    check(fingerprint(source_batch.freeze(self.driver)) == ENGINE, "Unavailable evaluator version")

  def check(self, raw):
    _, groups = grouped.index(raw)
    for label, members in groups.items():
      check(label in self.driver.groups, "Unknown subject")
      meta = self.driver.groups[label]
      inputs = [("via", meta["layout"]), *(("qmk", p) for p in meta["firmware"])]
      expected = {}
      for medium, path in inputs:
        data = self.driver.members[medium][path]
        checked_projection(self.root, medium, data)
        expected[address(data)] = data["raw"]
      check(
        len(expected) == len(inputs) and expected == {key: v["seal"] for key, v in members.items()},
        "Different raw source",
      )
    return fingerprint(groups)

  def invoke(self, raw, op):
    stamp = self.check(raw)
    output = op()
    check(stamp == self.check(raw), "Inputs changed during evaluation")
    return output

  def build(self, raw, out, reuse=None):
    return self.invoke(raw, lambda: grouped.build(self.driver, raw, out, ENGINE, reuse))

  def verify(self, raw, out, pin):
    self.invoke(raw, lambda: grouped.trusted(self.driver, raw, out, pin))
    return dict(content=pin, inputs=self.check(raw), engine=ENGINE)

  def score(self, raw, out, pin, task, design):
    return self.invoke(raw, lambda: grouped.score(self.driver, raw, out, pin, task, design))


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("inventory", type=Path)
  parser.add_argument("raw", type=Path)
  parser.add_argument("out", type=Path)
  sub = parser.add_subparsers(dest="action", required=True)
  build = sub.add_parser("build")
  build.add_argument("--reuse", type=Path)
  build.add_argument("--expect")
  for key in ("verify", "score"):
    action = sub.add_parser(key)
    action.add_argument("pin")
    if key == "score":
      action.add_argument("task")
      action.add_argument("design", type=Path)
  a = parser.parse_args()
  worker = Study(a.inventory)
  raw = a.raw.absolute()
  target = a.out.absolute()
  if a.action == "build":
    if bool(a.reuse) != bool(a.expect):
      parser.error("Specify both previous run and expected digest")
    result = worker.build(raw, target, (a.reuse.absolute(), a.expect) if a.reuse else None)
  elif a.action == "verify":
    result = worker.verify(raw, target, a.pin)
  else:
    result = worker.score(raw, target, a.pin, a.task, a.design.absolute())
  print(json.dumps(result, sort_keys=True, allow_nan=False))
  if result.get("decisions", {}).get("error") or result.get("status") == "error":
    return 2
  return 0 if result.get("status", "pass") == "pass" and result.get("classes", 1) else 3


if __name__ == "__main__":
  raise SystemExit(main())
