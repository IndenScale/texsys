"""Account for all issued examples, alternative designs, file corruption and browser downloads."""

from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay  # noqa:E402
from replay import project, verify, authorized, check, fingerprint, file_sha, read  # noqa:E402
from instruments import dump  # noqa:E402


def corrupt(doc):
  for field in ("uid", "role", "format", "identity"):
    d = doc.copy()
    d[field] = "invalid"
    yield d
  yield dict(doc, score=1)
  for path in [
    ("item", "scope"),
    ("item", "phase"),
    ("item", "source"),
    ("item", "task"),
    ("item", "engine"),
    ("item", "form"),
    ("item", "outline"),
    ("item", "profile", "digest"),
    ("item", "profile", "recipe", "observed"),
    ("item", "certificate", "proof"),
    ("result", "view"),
    ("result", "design", "plan"),
    ("result", "merit", "bound"),
    ("result", "decision", "reward"),
    ("result", "decision", "checks"),
    ("result", "decision", "product_release"),
  ]:
    d = deepcopy(doc)
    v = d
    for field in path[:-1]:
      v = v[field]
    v[path[-1]] = "changed"
    yield d


def all_examples(path, stamp):
  check(file_sha(path) == stamp["content"], "Unknown scenario book")
  doc = read(path)
  check(
    stamp["identity"] == doc["identity"] and doc["scenarios"].keys() == stamp["records"].keys(), "Unexpected release"
  )
  for uid, v in doc["scenarios"].items():
    check(v["options"].keys() == stamp["records"][uid]["roles"].keys(), "Missing projection")
    for role in v["options"]:
      yield project.export(doc, uid, role)


def downloads(folder):
  for p in sorted(folder.glob("*.json")):
    yield replay.load_export(p)


def audit(path, result):
  book = replay.registered()
  full = path.is_file()
  stream = all_examples(path, book) if full else downloads(path)
  trace = {}
  counts = Counter()
  kinds = Counter()
  mutations = Counter()
  for document in stream:
    doc = verify(document)
    scope = doc["scope"]
    counts[doc["status"]] += 1
    kinds[scope] += 1
    check(doc["status"] in {"pass", "fail"} and doc["source"] not in trace, "Repeated or misjudged file")
    trace[doc["source"]] = fingerprint(doc)
    if full and kinds[scope] > 3:
      continue
    for other in corrupt(document):
      try:
        authorized(other)
      except ValueError:
        mutations["refused"] += 1
      else:
        raise AssertionError("Admitted a changed observation")
    again = verify(document, document["result"]["design"])
    check(again["decision"] == doc["decision"], "Repeated submission changed")
    check(
      verify(document, {"plan": []})["status"] == "fail" and verify(document, {})["status"] == "indeterminate",
      "Missing and malformed conflated",
    )
    mutations["resubmitted"] += 3
    if full:
      spot = result.parent / "examples" / (scope + "-" + doc["role"] + ".json")
      if not spot.exists():
        dump(spot, document)
  check(kinds.keys() == book["closure"]["evaluators"].keys(), "Missing a scope")
  if full:
    check(sum(len(v["roles"]) for v in book["records"].values()) == sum(counts.values()), "Incomplete exports")
  report = dict(
    format="texsys.action.replay/1",
    approval=replay.PIN,
    mode="all" if full else "download",
    book=book["content"],
    records=len(trace),
    commitment=fingerprint(trace),
    outcomes=dict(counts),
    scopes=dict(kinds),
    checks=dict(mutations),
    replayer=file_sha(Path(replay.__file__)),
    audit=file_sha(Path(__file__)),
  )
  print(dump(result, report), counts, kinds, mutations, flush=True)


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("path", type=Path)
  a.add_argument("result", type=Path)
  args = a.parse_args()
  audit(args.path.resolve(), args.result.resolve())
