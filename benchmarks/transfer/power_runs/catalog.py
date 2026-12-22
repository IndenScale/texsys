"""Freeze public power-file scopes by repository history before inspecting measurements."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intake"))
from panel import git, file_sha, write  # noqa:E402
from texsys.strict_json import load  # noqa:E402

REPOS = {
  "t40": ["training_results_v4.0", "6fe954378efe4a1a1bd665550b18ff8f26018def"],
  "t41": ["training_results_v4.1", "b87b9e396f771345d4ef122ba33456304f15228d"],
  "i51": ["inference_results_v5.1", "5ea4f62ef62536e6bf4d78a9b440fb9035ddfb4a"],
  "t50": ["training_results_v5.0", "d7e703fccc1c86e70cb31bac108f99072e34dba0"],
  "t51": ["training_results_v5.1", "441d65f4445cd59687466533fd9f55399136e7a4"],
  "t60": ["training_results_v6.0", "eabf23a07b2a0c60a289ff871dc3a46fff0d0421"],
  "i41": ["inference_results_v4.1", "198fc46799b3328b36ee4bcbdebfa2db5a8e6183"],
  "i50": ["inference_results_v5.0", "0bc17ab3f4b33f730d7869e04cc29cb70835e513"],
  "i60": ["inference_results_v6.0", "4d3916ac9cf474b679cdfcf492d43a0559418ad1"],
  "i61": ["inference_results_v6.1", "6623c6c8bac460c46a8768ac261bc0889c9c7f13"],
}
DEV = {"t40", "t41", "i51"}


def check(ok, msg):
  if not ok:
    raise ValueError(msg)


def save(path, v):
  if path.exists():
    check(load(path, max_bytes=64 * 1024**2) == v, "Refusing to replace " + str(path))
  else:
    write(path, v)
  return file_sha(path)


def repo(home, key):
  name, commit = REPOS[key]
  remote = "https://github.com/mlcommons/" + name + ".git"
  root = home / "repositories" / key
  if not root.exists():
    root.mkdir(parents=True)
    git(root, "init", "--quiet")
    git(root, "remote", "add", "origin", remote)
    git(root, "config", "remote.origin.promisor", "true")
    git(root, "config", "remote.origin.partialclonefilter", "blob:none")
  check(git(root, "remote", "get-url", "origin").decode().strip() == remote, "Incorrect origin")
  try:
    git(root, "rev-parse", "--verify", commit + "^{commit}")
  except subprocess.CalledProcessError:
    git(root, "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", commit)
  check(git(root, "rev-parse", "--verify", commit + "^{commit}").decode().strip() == commit, "Mismatched revision")
  return root


def index(home, key):
  name, commit = REPOS[key]
  root = repo(home, key)
  records = defaultdict(dict)
  systems = {}
  candidates = Counter()
  kind = "training" if key[0] == "t" else "inference"
  prefix = r"(?P<org>[^/]+)" if kind == "training" else r"(?P<org>[^/]+/[^/]+)"
  syskey = re.compile(prefix + r"/systems/(?P<system>[^/]+)\.json")
  result = re.compile(
    prefix + r"/results/(?P<system>[^/]+)/(?P<scenario>[^/]+/power/[^/]+|[^/]+/[^/]+/performance/[^/]+)/(?P<file>[^/]+)"
  )
  data = git(root, "ls-tree", "-rz", commit)
  for info in data.decode("utf-8").split("\0"):
    if not info:
      continue
    entry, path = info.split("\t", 1)
    e = syskey.fullmatch(path)
    r = result.fullmatch(path)
    if not (r or e):
      continue
    mode, typ, oid = entry.split()
    if mode not in ("100644", "100755") or typ != "blob":
      continue
    candidate = PurePosixPath(path)
    check(
      not candidate.is_absolute()
      and ".." not in candidate.parts
      and candidate.as_posix() == path
      and not any(ord(c) < 32 or c == "\\" for c in path),
      "Unsafe member",
    )
    m = r or e
    system = m["org"] + "/" + m["system"]
    if e:
      systems[system] = [path, oid]
    else:
      f = r["file"].casefold()
      if kind == "training" and "/power/" in path:
        candidates[re.sub(r"[0-9]+", "#", f)] += 1
        if f.endswith(".txt"):
          records[system][path] = oid
      elif kind == "inference" and f == "spl.txt":
        candidates[r["scenario"].rsplit("/", 1)[-1]] += 1
        records[system][path] = oid
  return dict(
    key=key,
    repo="mlcommons/" + name,
    release=commit,
    protocol=kind,
    split="dev" if key in DEV else "reserve",
    tree=git(root, "rev-parse", commit + "^{tree}").decode().strip(),
    systems=len(systems),
    meters=sum(map(len, records.values())),
    counts=dict(candidates),
    projects={s: dict(profile=systems.get(s), files=f) for s, f in sorted(records.items())},
  )


def main(home):
  def run(k):
    try:
      row = index(home, k)
    except subprocess.CalledProcessError as ex:
      print(k, ex.stderr.decode(errors="ignore")[-320:], flush=True)
      raise
    d = save(home / (k + "-index.json"), row)
    print(k, row["systems"], len(row["projects"]), row["meters"], str(row["counts"])[:170], flush=True)
    return k, d

  with ThreadPoolExecutor(3) as workers:
    versions = dict(workers.map(run, sorted(REPOS)))
  print(save(home / "register.json", dict(method=file_sha(Path(__file__)), releases=REPOS, source=versions)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  main(p.parse_args().home.resolve())
