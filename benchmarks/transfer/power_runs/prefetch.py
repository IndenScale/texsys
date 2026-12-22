"""Fetch pinned, publicly indexed blobs together. Do not alter the worktree or project any measurements."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from source import inputs, check, c, save, file_sha  # noqa:E402


def fetch(home, code, group):
  if not group["subjects"]:
    return None
  root = c.repo(home, code)
  targets = sorted({oid for s in group["subjects"].values() for _, oid in s["files"].values()})

  def present():
    return set(c.git(root, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").decode().splitlines())

  skipped = present()
  need = [h for h in targets if h not in skipped]
  t = perf_counter()

  def get(items):
    try:
      c.git(
        root,
        "fetch",
        "--no-tags",
        "--no-auto-maintenance",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--filter=blob:none",
        "--stdin",
        "origin",
        data=b"".join(h.encode() + b"\n" for h in items),
      )
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as e:
      if len(items) <= 8:
        print(code, type(e).__name__, (e.stderr or b"").decode(errors="ignore")[-320:], flush=True)
        raise
      mid = len(items) // 2
      get(items[:mid])
      get(items[mid:])

  for i in range(0, len(need), 190):
    get(need[i : i + 190])
  check(set(targets) <= present(), "Missing Git objects")
  data = dict(
    release=code,
    objects=len(targets),
    fetched=len(need),
    seconds=round(perf_counter() - t, 3),
    receipt=file_sha(home / "selection.json"),
    method=file_sha(Path(__file__)),
  )
  print(data, flush=True)
  return data


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("out")
  args = p.parse_args()
  where = args.home.resolve()
  candidates = inputs(where)["batches"]
  with ThreadPoolExecutor(3) as pool:
    by_code = dict(
      (k, pool.submit(fetch, where, k, candidates[k]))
      for k in sorted(candidates, key=lambda k: (candidates[k]["split"], k))
    )
    summary = {k: f.result() for k, f in by_code.items() if f.result() is not None}
  print(save(where / (args.out + ".json"), summary))
