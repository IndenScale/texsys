"""Check frozen browser shards, exported source links, rescoring and edited evidence without a model."""

from pathlib import Path
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import replay as cli  # noqa:E402
from rescore import FORMAT, check, fingerprint, file_sha, projection  # noqa:E402


def attempt(doc):
  try:
    cli.verify(doc)
  except (KeyError, ValueError, TypeError):
    return
  raise ValueError("Reassigned or changed evidence was accepted")


def review(doc):
  decision = cli.verify(doc)
  check(
    not decision["product_release"]
    and (
      decision["status"] == "indeterminate"
      if doc["format"] == cli.SOURCE
      else decision["status"] == doc["result"]["decision"]["status"]
    ),
    "Changed outcome",
  )
  edits = [("group", "phase"), ("group", "uid"), ("group", "label"), ("group", "files")]
  if doc["format"] == FORMAT:
    edits.extend(
      [("item", "task"), ("item", "contract"), ("result", "design"), ("result", "decision"), ("result", "merit")]
    )
  for root, key in edits:
    other = deepcopy(doc)
    other[root][key] = -1
    attempt(other)
  attempt(dict(doc, role="spoof"))
  attempt(dict(doc, receipt="sha256:" + "a" * 64))
  return decision["status"], len(edits) + 2


def run(root, downloads=False):
  log = Counter()
  edits = 0
  alternatives = Counter()
  checked = {}
  if downloads:
    files = sorted(root.glob("*.json"))
    check(files, "Missing user exports")
    for f in files:
      doc = cli.load(f, 8 * 1024**2)
      status, n = review(doc)
      log[status] += 1
      checked[f.name] = file_sha(f)
      edits += n
    return dict(checked=checked, statuses=dict(log), tampering=edits)
  book, pins = cli.registered()
  check(file_sha(root / "catalog.json") == book["catalog"], "Changed catalog")
  data = json.loads((root / "catalog.json").read_bytes())
  entries = data["groups"]
  check(
    entries.keys() == book["origins"].keys()
    and data["index"].keys() == book["items"].keys()
    and data["identity"] == book["identity"],
    "Wrong index",
  )
  tested = set()
  associated = {}
  for uid, r in entries.items():
    check(uid == r["uid"] and fingerprint(r) == book["origins"][uid], "Origin changed")
    origin = dict(group=r, identity=data["identity"], receipt=pins[r["receipt"]])
    if r["links"]:
      for link in r["links"]:
        associated.setdefault(link["id"], origin)
    elif (r["version"], r["phase"], r["reason"]) not in tested:
      tested.add((r["version"], r["phase"], r["reason"]))
      status, n = review(dict(**origin, format=cli.SOURCE))
      log[status] += 1
      edits += n
  check(associated.keys() == book["items"].keys(), "Missing task trace")
  seen = set()
  totals = Counter()
  for label, token in book["parts"].items():
    path = root / (label + ".json")
    check(file_sha(path) == token, "Missing block")
    for k, obj in json.loads(path.read_bytes()).items():
      check(
        k not in seen and data["index"][k] == label and projection.freeze(obj) == book["items"][k], "Mismatched option"
      )
      seen.add(k)
      totals.update(v["decision"]["status"] for v in obj["options"].values())
      origin = associated[k]
      for role, result in obj["options"].items():
        item = obj["item"]
        tag = (origin["group"]["version"], origin["group"]["phase"], item["scope"], role)
        if tag in tested:
          continue
        tested.add(tag)
        doc = dict(**origin, format=FORMAT, item=item, role=role, result=result)
        status, n = review(doc)
        log[status] += 1
        edits += n
        other = obj["options"][
          "reference"
          if status == "fail"
          else next(j for j, v in obj["options"].items() if v["decision"]["status"] == "fail")
        ]
        response = cli.verify(doc, other["design"])
        check(
          response["alternate"]
          and response["status"] != status
          and response["decision"]["digest"] == other["decision"]["digest"],
          "Stale alternative",
        )
        alternatives[response["status"]] += 1
  check(totals == book["decisions"] and seen == book["items"].keys(), "Incomplete task coverage")
  return dict(
    files=len(book["parts"]),
    count=len(entries),
    items=len(seen),
    totals=dict(totals),
    statuses=dict(log),
    tampering=edits,
    resubmitted=dict(alternatives),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("source", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--downloads", action="store_true")
  a = p.parse_args()
  data = run(a.source, a.downloads)
  result = dict(
    format="texsys.lineage.audit/1",
    register=cli.REGISTER,
    checker=file_sha(Path(__file__)),
    verifier=file_sha(Path(cli.__file__)),
    **data,
  )
  with a.out.open("x", encoding="utf-8") as output:
    print(json.dumps(result, ensure_ascii=False, sort_keys=True), file=output)
  print(file_sha(a.out), {k: v for k, v in data.items() if k != "checked"})
