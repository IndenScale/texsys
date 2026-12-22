"""Rejudge a portable review export using the pinned evaluator, or try a different candidate on the same contract."""

from __future__ import annotations
from argparse import ArgumentParser
from functools import cache
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_index as index  # noqa:E402
from export_index import x, check, for_browser  # noqa:E402
from texsys.strict_json import load  # noqa:E402

INDEX = "sha256:4aa53bca7800f46af8cf358f558d53ae4f80c187c1368a7febafbdf91115077e"
ABSENT = object()


@cache
def pins():
  path = index.ARCHIVE / "exports.json"
  check(
    x.file_sha(path) == INDEX and x.fingerprint(x.factory.current()) == x.ENGINE,
    "Catalogue index or evaluation software changed",
  )
  d = load(path)
  check(
    d["format"] == "texsys.review.export-index/1"
    and d["producer"] == index.DATA
    and d["engine"] == x.ENGINE
    and d["policy"] == index.sources.replay.POLICY
    and d["program"] == x.file_sha(Path(index.__file__)),
    "Wrong export domain",
  )
  return frozenset(d["records"]), x.factory.modules()


def recompute(item, driver, candidate):
  hard, merit = driver.judge(item["profile"], item["certificate"], candidate)
  check(
    hard["product_release"] is False and (hard["status"] == "pass") == merit["quality_available"],
    "Out of scope judgement",
  )
  return hard, merit


def verify(item, candidate=ABSENT):
  records, drivers = pins()
  seal = x.fingerprint(item)
  check(seal.removeprefix("sha256:") in records, "Unregistered or altered export")
  subject = item["source"]
  common = dict(record=seal, source=subject["id"], method=item["method"], product_release=False)
  if subject["status"] == "indeterminate":
    check(candidate is ABSENT and "projection" not in item, "Cannot score an unresolved source")
    return dict(common, status=subject["status"], reason=subject["issue"])
  driver = drivers[subject["family"]]
  profile = item["profile"]
  choice = item["choice"]
  view = item["projection"]
  plan = view["plan"]
  hard, merit = recompute(item, driver, dict(plan=plan))
  position = index.sources.assignment(profile["recipe"], plan, hard["checks"])
  fresh = dict(
    plan=plan,
    status=hard["status"],
    checks=hard["checks"],
    quality=hard["quality"],
    rewards=merit["rewards"],
    candidate=hard["candidate"],
    **position,
  )
  check(
    choice == dict(view=x.fingerprint(fresh), decision=hard["digest"], merit=merit["digest"])
    and x.fingerprint(for_browser(dict(item, projection=fresh))) == seal,
    "Export disagrees with re-evaluation",
  )
  result = dict(
    common,
    status=hard["status"],
    decision=hard["digest"],
    merit=merit["digest"],
    choice=item["key"],
    quality=hard["quality"],
  )
  if candidate is not ABSENT:
    alternate, score = recompute(item, driver, candidate)
    result["alternate"] = dict(decision=alternate, merit=score)
  return result


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("record", type=Path)
  p.add_argument("--candidate", type=Path, help='A different design as {"plan":[a,b,c,d,e,f]}')
  args = p.parse_args()
  try:
    source = load(args.record, max_bytes=512 * 1024)
    alt = load(args.candidate, max_bytes=64 * 1024) if args.candidate else ABSENT
    r = verify(source, alt)
    print(json.dumps(r, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False))
    state = r["status"] if alt is ABSENT else r["alternate"]["decision"]["status"]
    return {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}[state]
  except (ValueError, OSError, KeyError, TypeError, OverflowError, RecursionError, RuntimeError) as e:
    print(json.dumps(dict(status="error", product_release=False, message=str(e)[:260]), ensure_ascii=False))
    return 2


if __name__ == "__main__":
  sys.exit(main())
