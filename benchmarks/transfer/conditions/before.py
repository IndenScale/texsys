"""Snapshot a whole registered pool using the unchanged collection compiler, without exposing future results."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys
import traceback

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "directory")]
import reception as lab  # noqa:E402
import gather  # noqa:E402
from reception import app, bank, freeze, fingerprint, read, file_sha, pinned, check, dump  # noqa:E402


def case(k, r):
  files = {"source": dict(name="pdf", sha=r["sha"], bytes=r["bytes"])} if r["sha"] else {}
  return dict(key=k, stage=r["phase"], kind="publication", notes=dict(group=r["domain"], scope="facility"), files=files)


def check_study(w, token):
  book = pinned(w / "population.json", token)
  check(
    book["sources"] == gather.URLS
    and book["seen"] == lab.POOL
    and book["policy"] == file_sha(HERE / "protocol.md")
    and book["procedure"]["gather.py"] == file_sha(HERE / "gather.py"),
    "New selection",
  )
  past = {
    v["sha"]
    for r in pinned(HERE.parent / "evidence/transfer-38/population.json", lab.POOL)["groups"].values()
    if r["kind"] == "publication"
    for v in r["files"].values()
  }
  rows = book["records"]
  check(
    gather.register() == {k: {n: r[n] for n in ("domain", "host", "url", "queries")} for k, r in rows.items()},
    "Wrong origins",
  )
  projected = {k: r.copy() for k, r in rows.items()}
  check(gather.partition(projected, past) == book["groups"] and projected == rows, "Leaking component")
  keys = set()
  for batch, members in book["batches"].items():
    check(
      0 < len(members) <= 30 and sorted(set(members)) == members and not keys.intersection(members),
      "Duplicate or empty batch",
    )
    keys.update(members)
    for k in members:
      item = rows[k]
      r = pinned(w / "archives" / (k + ".json"), item["receipt"])
      check(
        batch == item["batch"]
        and batch.split("-")[0] == item["phase"]
        and r["address"] == item["url"]
        and all(item[t] == r[t] for t in ("status", "sha", "bytes", "seconds"))
        and bool(item["sha"]) == (item["status"] == "acquired"),
        "Unbound document",
      )
    lab.verify_raw(w / "raw" / batch, {k: case(k, rows[k]) for k in members})
  check(
    keys == rows.keys() and {k.name for k in (w / "raw").iterdir()} == book["batches"].keys(), "Incomplete population"
  )
  return book


def one(w, batch, members, book, policy):
  start = monotonic()
  raw = w / "raw" / batch
  stage = w / "original" / batch
  result = app.build(raw, stage, engine=lab.EPOCH, workers=4)
  token = result["receipt"]
  root, record, index = app.trusted(stage, token, policy, raw)
  old = read(root / "portfolio/run/report.json")
  plan = read(root / "plan.json")
  cases = {k: case(k, book["records"][k]) for k in members}
  prior = {
    "results": {
      k: dict(
        roles=plan["groups"][k]["roles"],
        tasks=old["groups"][bank.classify.alias(k)]["tasks"],
        admission=index["groups"][k]["old"],
      )
      for k in members
    }
  }
  rec = lab.analyze(raw, stage, token, cases, prior, policy)
  check(
    result["content"] == rec["content"] == record["content"]
    and rec["summary"] == result["summary"]
    and set(members) == rec["rows"].keys(),
    "Unbound compiler result",
  )
  lab.verify_raw(raw, cases)
  return dict(batch=batch, compiler=lab.EPOCH, elapsed=round(monotonic() - start, 6), **rec)


def baseline(w, token):
  book = check_study(w, token)
  policy = freeze()
  check(fingerprint(policy) == lab.EPOCH, "Wrong baseline")
  start = monotonic()
  receipts = {}
  errors = {}
  root = w / "prior"
  check(not root.exists(), "Preserve original trial")
  root.mkdir()
  for batch, members in sorted(book["batches"].items()):
    try:
      body = one(w, batch, members, book, policy)
    except Exception as exc:
      trace = root / (batch + ".error")
      trace.write_text(traceback.format_exc())
      body = dict(batch=batch, compiler=lab.EPOCH, groups=members, error=type(exc).__name__, trace=file_sha(trace))
      errors[batch] = body["error"]
    receipts[batch] = dump(root / (batch + ".json"), body)
    print(batch, len(members), errors.get(batch, "complete"), flush=True)
    if batch.startswith("dev") and "rows" in body:
      print(Counter(v["admission"] for v in body["rows"].values()), len(body["tasks"]), flush=True)
  check(book == check_study(w, token) and freeze() == policy, "Changed materials or compiler")
  digest = dump(
    w / "baseline.json",
    dict(
      format="texsys.capacity.before/1",
      workers=4,
      elapsed=round(monotonic() - start, 6),
      compiler=lab.EPOCH,
      population=token,
      procedure=file_sha(HERE / "before.py"),
      attribution=file_sha(Path(lab.__file__)),
      shards=receipts,
      errors=errors,
    ),
  )
  print(digest, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--population", required=True)
  a = p.parse_args()
  baseline(a.home.resolve(), a.population)
