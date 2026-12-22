"""Measure the unchanged veto on two pre-exposed carriers of each source. No new selection."""

from __future__ import annotations
import sys
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "tools/environment_factory/merit"), str(HERE)]
import admit  # noqa:E402
from admit import file_sha, load, write, check, fingerprint, screen, Outside  # noqa:E402

PIN = "sha256:57a92a3d255e55403b57ff9185bc6a0f474db5b6684cee386b525ca1134751ec"


def pairs(dest):
  receipt = dest / "repeated/receipt.json"
  check(file_sha(receipt) == PIN, "Acquisition drift")
  root = dest.parent / "public9/indexed"
  prior = load(root / "snapshot.json")["records"]
  repeated = load(receipt)["receipts"]
  check(prior.keys() == repeated.keys(), "New or missing records")
  for key, d in sorted(repeated.items()):
    raw = dest / "repeated" / (key + ".response")
    text = root / prior[key]["path"]
    check(
      file_sha(raw) == d["seal"] and file_sha(text) == prior[key]["digest"] and prior[key]["url"] == d["url"],
      "Changed evidence",
    )
    yield key, raw.read_bytes(), text.read_bytes()


def read(blob):
  try:
    obj = screen(blob)
  except Outside as e:
    return dict(blocker=str(e), claims={})
  claims = {k: fingerprint(v["observed"]) for k, v in obj["claims"].items() if v["status"] == "pass"}
  return dict(claims=claims, review=fingerprint(obj["admission"]))


def base(dest):
  data = {k: dict(html=read(raw), index=read(t)) for k, raw, t in pairs(dest)}
  result = dict(prior=fingerprint(admit.freeze()), receipt=PIN, method=file_sha(Path(__file__)), rows=data)
  path = dest / "markup.json"
  if path.exists():
    check(load(path) == result, "Before evidence changed")
  else:
    write(path, result)
  for field in ["html", "index"]:
    print(field, Counter(v[field].get("blocker") or ",".join(v[field]["claims"]) for v in data.values()))
  print(file_sha(path))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("dest", type=Path)
  base(p.parse_args().dest.resolve())
