"""Verify the exported engineering scenario and independently rescore its design or an alternate plan."""

from argparse import ArgumentParser
from functools import lru_cache
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import projection as project  # noqa:E402
from instruments import EVIDENCE, check, fingerprint, file_sha, read, evaluate, traced  # noqa:E402

PIN = "sha256:b8b161dc19b387dfd0f5e89eed5ef15b28e54e687f68a5cf47babad5750ad348"
ROOT = EVIDENCE / "delivery/scenarios"
UNCHANGED = object()
STATES = {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}


@lru_cache(maxsize=1)
def registered():
  path = ROOT / "approval.json"
  check(path.is_file() and not path.is_symlink() and file_sha(path) == PIN, "Changed ledger")
  book = read(path)
  check(
    book["closure"] == project.closure()
    and book["identity"] == fingerprint({k: book[k] for k in ("closure", "inputs", "issuer")})
    and file_sha(path) == PIN,
    "Renderer or evaluator changed",
  )
  return book


def authorized(document):
  stamp = registered()
  check(
    type(document) is dict
    and document.keys() == {"format", "identity", "uid", "role", "item", "result"}
    and document["format"] == stamp["closure"]["format"]
    and document["identity"] == stamp["identity"],
    "Not a registered export",
  )
  uid, role = document["uid"], document["role"]
  check(type(uid) is str and uid in stamp["records"] and type(role) is str, "Unknown record")
  record = stamp["records"][uid]
  check(
    role in record["roles"]
    and record["item"] == fingerprint(document["item"])
    and record["roles"][role] == fingerprint(document["result"]),
    "Modified or reassigned export",
  )
  return document["item"], document["result"]


def verify(document, candidate=UNCHANGED):
  item, report = authorized(document)
  scope = item["scope"]
  faces = project.geometry(item["outline"])
  replay = project.display(evaluate(scope, item["profile"], item["certificate"], report["design"], faces=faces))
  check(fingerprint(replay) == fingerprint(report), "Presentation or score changed")
  status = report
  if candidate is not UNCHANGED:
    status = project.display(evaluate(scope, item["profile"], item["certificate"], candidate, visual=False))
  return dict(
    format="texsys.action.review/1",
    registration=PIN,
    source=fingerprint(document),
    uid=document["uid"],
    scope=scope,
    task=item["task"],
    role=document["role"],
    control=report["decision"]["status"],
    status=status["decision"]["status"],
    alternate=candidate is not UNCHANGED,
    product_release=False,
    decision=status["decision"],
    merit=status["merit"],
  )


def load_export(path):
  check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 8 * 1024**2, "Unsupported export path")
  return traced.lib.load(path, max_bytes=8 * 1024**2)


def main():
  a = ArgumentParser(description=__doc__)
  a.add_argument("export", type=Path)
  a.add_argument("--candidate", type=Path)
  args = a.parse_args()
  try:
    doc = load_export(args.export)
    new = UNCHANGED
    if args.candidate:
      path = args.candidate
      check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 262144, "Candidate size limit")
      new = traced.lib.load(path, max_bytes=262144)
    result = verify(doc, new)
  except (ValueError, OSError, TypeError, RecursionError, OverflowError) as e:
    print(json.dumps(dict(status="error", product_release=False, reason=str(e)[:200]), ensure_ascii=False))
    raise SystemExit(2) from e
  print(json.dumps(result, sort_keys=True, ensure_ascii=False))
  raise SystemExit(STATES[result["status"]])


if __name__ == "__main__":
  main()
