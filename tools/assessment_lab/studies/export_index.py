"""Reconstruct every expected offline export from a fixed independent catalogue, including unresolved declarations."""

from __future__ import annotations
from argparse import ArgumentParser
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_sources as sources  # noqa:E402
from review_sources import x, check, read  # noqa:E402

ARCHIVE = sources.LAB / "evidence/delivery"
RECEIPT = ARCHIVE / "catalogue.json"
DATA = "sha256:3d58be84c3d2d1b39be7e6cfe39531fa3558274bca81fa57e86a78ce502f97a5"
FORMAT = "texsys.review.projection/1"


def catalogue(path):
  reference = read(RECEIPT)
  check(x.file_sha(path) == reference["digest"] == DATA, "Expected sealed catalogue")
  book = read(path)
  check(
    book["policy"] == sources.replay.POLICY == reference["policy"]
    and book["engine"] == x.ENGINE
    and book["program"] == x.file_sha(Path(sources.__file__)) == reference["program"]
    and book["counts"] == reference["counts"],
    "Unregistered producer",
  )
  return book


def for_browser(record):
  """ECMAScript JSON serializes integral efficiency, and only that float, as an integer."""
  if "projection" not in record:
    return record
  view = record["projection"]
  merit = view["rewards"]
  eff = merit["efficiency"]
  check(type(eff) in (int, float) and 0 <= eff <= 1, "Reward outside declared range")
  if type(eff) is float and eff.is_integer():
    return dict(record, projection=dict(view, rewards=dict(merit, efficiency=int(eff))))
  return record


def expected(book, uid, role=None):
  record = book["subjects"][uid]
  ex = book["exercises"].get(uid)
  item = dict(
    format=FORMAT,
    producer=DATA,
    source=record,
    method=book["policy"],
    engine=book["engine"],
    library=book["libraries"][record["library"]],
  )
  if not ex:
    check(not role and record["status"] == "indeterminate", "Untraceable unresolved record")
    return item
  check(record["status"] == "pass" and role in ex["views"], "Unknown case")
  family = record["family"]
  scope = book["scopes"][family]
  profile = {k: scope[k] for k in ("format", "budget", "variant", "runtime")}
  study = dict(terms=scope["terms"], form=scope["form"], parameters=ex["parameters"])
  profile.update(
    source=ex["source"],
    digest=ex["contract"],
    recipe=dict(field=ex["field"], family=family, observed=ex["observation"], study=study),
  )
  choice = ex["views"][role]
  return for_browser(
    dict(
      item,
      key=role,
      profile=profile,
      certificate=ex["certificate"],
      origin=ex["origin"],
      choice=choice,
      projection=book["media"][choice["view"]],
    )
  )


def all_records(book):
  for uid in sorted(book["subjects"]):
    ex = book["exercises"].get(uid)
    for role in sorted(ex["views"]) if ex else (None,):
      yield expected(book, uid, role)


def generate(data):
  book = catalogue(data)
  records = sorted(x.fingerprint(rec).split(":")[1] for rec in all_records(book))
  counts = book["counts"]
  check(
    len(records) == len(set(records)) == counts["decisions"] + counts["raw"] - counts["executable"],
    "Unaccounted export variant",
  )
  return dict(
    format="texsys.review.export-index/1",
    policy=book["policy"],
    engine=book["engine"],
    producer=DATA,
    program=x.file_sha(Path(__file__)),
    records=records,
  )


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("catalogue", type=Path)
  p.add_argument("index", type=Path)
  args = p.parse_args()
  obj = generate(args.catalogue)
  body = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode() + b"\n"
  if not args.index.exists():
    with args.index.open("xb") as f:
      f.write(body)
  check(args.index.read_bytes() == body, "Different exports")
  print(x.file_sha(args.index), len(obj["records"]), flush=True)


if __name__ == "__main__":
  main()
