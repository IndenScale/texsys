"""Create file-only presentation sets. No parser, judge, product-specific filter or source mutation."""

from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from time import perf_counter
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
ROOT = STUDY.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools/environment_factory"), str(STUDY)]
from intake import file_sha, read_study, write, digest, materialize  # noqa: E402
from structured.collect import git  # noqa: E402

RANK = "texsys-07/"
REPO = "mlcommons/inference_results_v6.1"
COMMIT = "6623c6c8bac460c46a8768ac261bc0889c9c7f13"
SOURCES = ["", "replication", "external", "unseen", "wiring", "expansion", "facilities", "columns", "systems"]


def tracked(root, repo, revision, match):
  origin = "https://github.com/" + repo + ".git"
  if not root.exists():
    root.mkdir(parents=True)
    git(root, "init", "--quiet")
    git(root, "remote", "add", "origin", origin)
    git(root, "config", "remote.origin.promisor", "true")
    git(root, "config", "remote.origin.partialclonefilter", "blob:none")
  if git(root, "remote", "get-url", "origin").decode().strip() != origin:
    raise ValueError("Remote changed")
  try:
    git(root, "rev-parse", "--verify", revision + "^{commit}")
  except subprocess.CalledProcessError:
    git(root, "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", revision)
  entries = {}
  for line in git(root, "ls-tree", "-rz", revision).decode("utf8").split("\0"):
    if not line:
      continue
    info, rel = line.split("\t", 1)
    if not match(rel):
      continue
    path = PurePosixPath(rel)
    mode, kind, oid = info.split()
    if (
      kind != "blob"
      or mode not in {"100644", "100755"}
      or path.is_absolute()
      or ".." in path.parts
      or path.as_posix() != rel
      or any(ord(c) < 32 for c in rel)
    ):
      raise ValueError("Unexpected repository entry")
    entries[rel] = oid
  if not entries:
    raise ValueError("Missing records")
  paths = sorted(entries)
  for start in range(0, len(paths), 1200):
    batch = paths[start : start + 1200]
    git(
      root,
      "restore",
      "--source=" + revision,
      "--worktree",
      "--pathspec-from-file=-",
      "--pathspec-file-nul",
      data=b"".join(x.encode() + b"\0" for x in batch),
    )
    checked = (
      git(root, "hash-object", "--no-filters", "--stdin-paths", data=b"".join(x.encode() + b"\n" for x in batch))
      .decode()
      .splitlines()
    )
    if checked != [entries[x] for x in batch]:
      raise ValueError("Working copy differs from repository")
  return entries


def settle(source, corpus, name):
  dest = corpus / name
  dest.parent.mkdir(parents=True, exist_ok=True)
  data = source.read_bytes()
  if dest.is_symlink() or dest.exists() and dest.read_bytes() != data:
    raise ValueError("Different material " + name)
  if not dest.exists():
    with dest.open("xb") as f:
      f.write(data)
  return file_sha(dest)


def make(corpus, out):
  begin = perf_counter()
  metadata = {
    p.name: file_sha(p)
    for p in [
      HERE / "protocol.md",
      HERE / "panel.py",
      STUDY / "structured/collect.py",
      ROOT / "tools/environment_factory/intake.py",
    ]
  }
  seen = {}
  original = {}
  for sub in SOURCES:
    rows, archives = read_study(STUDY / sub)
    for code, d in rows.items():
      if code in original and original[code] != d:
        raise ValueError("Reused identifier with incompatible source")
      original[code] = d
      if d["source"] in ("via", "qmk"):
        path = Path(d["path"])
        base = Path(d["archive"])
        p = path.relative_to(base)
        seen.setdefault(d["source"], set()).add(p.parent if d["source"] == "via" else p)
  _, blob = read_study()
  records = {}
  for kind, key in [("qmk", "Q"), ("via", "T")]:
    spec = blob[kind]
    slug = spec["repo"].split("/")[-1]
    package = corpus / (slug + ".tgz")
    if file_sha(package) != "sha256:" + spec["sha256"]:
      raise ValueError("Unpinned input archive")
    base = corpus / slug
    materialize(package, base, spec["commit"])
    paths = []
    for f in sorted((base / spec["prefix"]).rglob("keyboard.json" if kind == "qmk" else "*.json")):
      p = f.relative_to(base)
      if p.parent in seen[kind] or (
        kind == "qmk" and any(p.parent in t.parents or t in p.parent.parents for t in seen[kind])
      ):
        continue
      paths.append(p.as_posix())
    if len(paths) < 124:
      raise ValueError("No reserve")
    records[key] = (kind, spec["repo"], spec["commit"], base, paths, {})
  base = out / "inference"
  entries = tracked(base, REPO, COMMIT, lambda p: re.fullmatch(r"(?:closed|open)/[^/]+/systems/[^/]+\.json", p))
  records["I"] = ("inference", REPO, COMMIT, base, list(entries), entries)
  rows = {}
  for prefix, (kind, repo, commit, base, paths, git_ids) in records.items():
    ordered = sorted(paths, key=lambda x: digest((RANK + x).encode()))
    for i, path in enumerate(ordered if prefix == "I" else ordered[:124], 1):
      code = prefix + str(i).zfill(4)
      split = "dev" if i <= 24 else "blind"
      dest = f"{split}/{code}.raw"
      f = base / path
      marker = settle(f, out, dest)
      rows[code] = dict(
        kind=kind,
        path=path,
        project=repo,
        revision=commit,
        git=git_ids.get(path),
        seal=marker,
        member=dest,
        split=split,
        origin="https://raw.githubusercontent.com/" + repo + "/" + commit + "/" + quote(path, safe="/"),
      )
  counts = Counter(x["kind"] + "/" + x["split"] for x in rows.values())
  result = dict(
    format="texsys.intake.panel/1",
    program=metadata,
    rank=RANK,
    counts=dict(counts),
    available={k: len(v[4]) for k, v in records.items()},
    entries=rows,
  )
  write(out / "panel.json", result)
  print(counts, round(perf_counter() - begin, 3), file_sha(out / "panel.json"))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  make(a.corpus.resolve(), a.out.resolve())
