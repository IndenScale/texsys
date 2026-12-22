"""Verify the exact input group and replay a downloaded design, optionally scoring an alternate candidate."""

from argparse import ArgumentParser
from functools import lru_cache
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rescore as h  # noqa:E402
from rescore import EVIDENCE, check, file_sha, fingerprint  # noqa:E402

REGISTER = "sha256:7a16d4e386986c5b92db96361488f4668a22f355c3a8de30ab92100f2b2b6ae5"
MISSING = object()
STATES = {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}
LEDGER = EVIDENCE / "delivery/lineage"
SOURCE = "texsys.lineage.source/1"


@lru_cache(maxsize=1)
def registered():
  p = LEDGER / "manifest.json"
  check(not p.is_symlink() and p.is_file() and file_sha(p) == REGISTER, "Unexpected registration")
  doc = json.loads(p.read_bytes())
  summary = EVIDENCE / "reporting/summary.json"
  pin = doc["summary"]
  check(
    doc["closure"] == h.closure()
    and doc["code"] == file_sha(HERE / "binder.py")
    and file_sha(summary) == pin
    and not summary.is_symlink()
    and file_sha(p) == REGISTER,
    "Changed ledger or evaluator",
  )
  return doc, json.loads(summary.read_bytes())["inputs"]


@lru_cache(maxsize=512)
def receipt(name, stamp):
  path = EVIDENCE / name
  check(path.is_file() and not path.is_symlink() and file_sha(path) == stamp, "Missing adjudication receipt")


def authorize(doc):
  registry, inputs = registered()
  check(type(doc) is dict and doc["identity"] == registry["identity"], "Unknown material binding")
  record = doc["group"]
  h.projection.portable(doc)
  uid = record["uid"]
  check(
    type(uid) is str and uid in registry["origins"] and fingerprint(record) == registry["origins"][uid],
    "Different input group",
  )
  rel = record["receipt"]
  check(doc["receipt"] == inputs[rel], "Incorrect phase receipt")
  receipt(rel, inputs[rel])
  keys = {"format", "identity", "group", "receipt"}
  if doc["format"] == SOURCE:
    check(doc.keys() == keys and not record["links"] and record["reason"], "Scored item marked unresolved")
    return None
  check(doc["format"] == h.FORMAT and doc.keys() == keys | {"role", "item", "result"}, "Unexpected submission shape")
  item, role = doc["item"], doc["role"]
  key = item["scope"] + "/" + item["contract"]
  links = [v for v in record["links"] if v["id"] == key]
  check(len(links) == 1 and links[0]["task"] == item["task"] and key in registry["items"], "Wrong scope or task")
  control = registry["items"][key]
  check(
    type(role) is str
    and role in control["roles"]
    and fingerprint(item) == control["item"]
    and fingerprint(doc["result"]) == control["roles"][role],
    "Modified task or outcome",
  )
  return item


def verify(doc, candidate=MISSING):
  item = authorize(doc)
  imported = dict(
    format="texsys.lineage.result/1",
    register=REGISTER,
    key=doc["group"]["uid"],
    source=fingerprint(doc),
    alternate=candidate is not MISSING,
    product_release=False,
  )
  if item is None:
    check(candidate is MISSING, "Source has no executable contract")
    return dict(**imported, status="indeterminate", reason=doc["group"]["reason"])
  original = doc["result"]
  value = h.score(item, original["design"], render=doc["role"] != "overbook")
  check(fingerprint(value) == fingerprint(original), "Historical verdict changed")
  submission = value if candidate is MISSING else h.score(item, candidate, render=False)
  return dict(
    **imported,
    scope=item["scope"],
    contract=item["contract"],
    task=item["task"],
    role=doc["role"],
    control=value["decision"]["status"],
    status=submission["decision"]["status"],
    decision=submission["decision"],
    merit=submission["merit"],
  )


def load(path, limit):
  check(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, "Invalid file or size")
  return h.traced.lib.load(path, max_bytes=limit)


def cli():
  p = ArgumentParser(description=__doc__)
  p.add_argument("export", type=Path)
  p.add_argument("--candidate", type=Path)
  args = p.parse_args()
  try:
    doc = load(args.export, 8 * 1024**2)
    alt = load(args.candidate, 262144) if args.candidate else MISSING
    result = verify(doc, alt)
  except (ValueError, TypeError, OSError, OverflowError, RecursionError, KeyError, IndexError, AttributeError) as ex:
    result = dict(status="error", product_release=False, reason=str(ex)[:160])
  print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
  return STATES[result["status"]]


if __name__ == "__main__":
  raise SystemExit(cli())
