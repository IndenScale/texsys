"""Companion plan sheet discovery by same manufacturer directory. No name-based geometry claims."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.parse import unquote
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from obtain import BASE, COMMIT, REPO, pick, tracked, file_sha, transfer, write, HERE  # noqa: E402

POOL = "sha256:b14d3c8746055d3170d8a9645b6e84b038e03f778ccd1a8aed7099f0fa52cd14"
SHEET = re.compile(re.escape(BASE) + r"[-A-Za-z0-9_.,()&+/%~]+?\.pdf\b", re.I)


def run(work, folder):
  if file_sha(work / "pool.json") != POOL or folder.exists():
    raise ValueError("New run with pinned source required")
  pool = json.loads((work / "pool.json").read_bytes())
  index = tracked(work / "source", REPO, COMMIT, pick)
  queue = []
  missing = []
  for key, record in pool["records"].items():
    if index[record["issuer"]] != record["git"]:
      raise ValueError("Stale intake")
    text = (work / "source" / record["issuer"]).read_text("utf-8")
    links = sorted({u for u in SHEET.findall(text) if "plate" in unquote(u.rsplit("/", 1)[1]).lower()})
    rows = [s for s in text.splitlines() if re.search(r"https?://\S*?plate\S*?\.pdf\b", s, re.I)]
    if len(links) != len(rows) or any(".." in unquote(u).split("/") for u in links):
      raise ValueError("Ambiguous PDF links " + key)
    if not links:
      missing.append(key)
    queue.extend((folder / record["split"], key, url) for url in links)
  start = perf_counter()
  with ThreadPoolExecutor(max_workers=2) as ex:
    result = list(ex.map(transfer, queue))
  write(
    folder / "receipt.json",
    dict(
      source=POOL,
      records=result,
      missing=missing,
      program=file_sha(Path(__file__)),
      acquisition=file_sha(HERE / "obtain.py"),
      elapsed_ms=(perf_counter() - start) * 1e3,
    ),
  )
  print(len(missing), Counter(v["status"] for v in result), file_sha(folder / "receipt.json"))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("directory", type=Path)
  a = p.parse_args()
  run(a.work, a.directory)
