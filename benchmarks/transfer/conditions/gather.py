"""Collect only the registered public static publications. No document links are followed."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
import csv
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "directory"))
from obtain import check, get, file_sha, digest, read, sign, acq  # noqa:E402
import obtain  # noqa:E402

URLS = "sha256:fccdbd49c79180f060560879fbb6a4939f558bb7e2dcd26b6ed424c7adb024b6"
SEARCH = "sha256:1517bf808c0f6566529d4bfd7d6019f2a8492573667c65c289b5a71e4b9108c1"
SEEN = "sha256:bfee7a544c6f8750c665ce4ca15bebbda3e3bc478d6f3a4d43e780dddd3f4829"
STAGES = ("dev", "first", "second")


def register():
  p = HERE / "operators.tsv"
  q = HERE / "search.tsv"
  check(file_sha(p) == URLS and file_sha(q) == SEARCH, "URL population drift")
  with q.open() as f:
    queries = {r["id"] for r in csv.DictReader(f, delimiter="\t")}
  addresses = {}
  with p.open() as f:
    for row in csv.DictReader(f, delimiter="\t"):
      u = urlsplit(row["url"])
      check(
        (u.scheme, u.netloc, u.fragment) == ("https", row["host"], "")
        and u.path.lower().endswith(".pdf")
        and ("." + u.netloc).endswith("." + row["domain"])
        and not u.username
        and not u.port
        and set(row["queries"].split(",")) <= queries,
        "Invalid static URL",
      )
      key = "L" + digest(row["url"].encode())[7:31]
      check(key not in addresses, "Repeated address")
      addresses[key] = row
  check(len(addresses) == 150 and len({r["domain"] for r in addresses.values()}) == 26, "Missing operator or document")
  return addresses


def partition(rows, known):
  keys = {}
  domains = defaultdict(set)
  for key, r in rows.items():
    name = r["domain"]
    domains[name].add(key)
    if r["sha"]:
      keys.setdefault(r["sha"], set()).add(name)
  components = {d: {d} for d in domains}
  for group in keys.values():
    merged = set.union(*(components[k] for k in group))
    for k in merged:
      components[k] = merged
  blocks = {}
  for comp in components.values():
    token = digest(("texsys-capacity-45/" + "|".join(sorted(comp))).encode())
    members = sorted(set.union(*(domains[x] for x in comp)))
    blocks[token] = dict(domains=sorted(comp), members=members, seen=any(rows[k]["sha"] in known for k in members))
  counts = {x: 0 for x in STAGES}
  for token, group in sorted(blocks.items(), key=lambda kv: (not kv[1]["seen"], -len(kv[1]["members"]), kv[0])):
    phase = "dev" if group["seen"] else min(STAGES, key=lambda x: counts[x] * (1 if x == "dev" else 2))
    group["phase"] = phase
    counts[phase] += len(group["members"])
    for k in group["members"]:
      rows[k].update(phase=phase, component=token)
  return blocks


def collect(w):
  addresses = register()
  old = HERE.parent / "evidence/transfer-38/population.json"
  check(file_sha(old) == SEEN, "Wrong reference collection")
  past = {v["sha"] for r in read(old)["groups"].values() if r["kind"] == "publication" for v in r["files"].values()}
  (w / "archives").mkdir(exist_ok=True, parents=True)
  start = monotonic()

  def fetch(k):
    r = get(w, k, addresses[k]["url"], "facility")
    return {
      **addresses[k],
      **{n: r[n] for n in ("sha", "bytes", "seconds", "status")},
      "receipt": file_sha(w / "archives" / (k + ".json")),
    }

  with ThreadPoolExecutor(5) as pool:
    names = sorted(addresses)
    rows = dict(zip(names, pool.map(fetch, names), strict=True))
  groups = partition(rows, past)
  batches = defaultdict(list)
  for p in STAGES:
    for i, k in enumerate(k for k, r in rows.items() if r["phase"] == p):
      item = rows[k]
      batch = f"{p}-{i // 30:03}"
      item["batch"] = batch
      batches[batch].append(k)
      dest = w / "raw" / batch / k
      dest.mkdir(parents=True, exist_ok=True)
      if item["sha"]:
        if not (dest / "source").exists():
          shutil.copyfile(w / "archives" / (k + ".pdf"), dest / "source")
        check(file_sha(dest / "source") == item["sha"], "Replaced source")
  model = dict(
    format="texsys.capacity.origins/1",
    policy=file_sha(HERE / "protocol.md"),
    sources=URLS,
    search=SEARCH,
    seen=SEEN,
    procedure={q.name: file_sha(q) for q in [HERE / "gather.py", Path(obtain.__file__), Path(acq.__file__)]},
    groups=groups,
    batches=dict(batches),
    records=rows,
  )
  target = w / "population.json"
  if not target.exists():
    sign(target, model)
  check(read(target) == model, "Changed origin or sample assignment")
  token = file_sha(target)
  if not (w / "transfer.json").exists():
    sign(
      w / "transfer.json", dict(population=token, workers=5, elapsed=round(monotonic() - start, 5), manual_seconds=None)
    )
  print(token, Counter(r["status"] for r in rows.values()), Counter(r["phase"] for r in rows.values()))


if __name__ == "__main__":
  arg = ArgumentParser(description=__doc__)
  arg.add_argument("work", type=Path)
  collect(arg.parse_args().work.resolve())
