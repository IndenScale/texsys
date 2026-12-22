"""Read published Git objects by path and fetch bounded log prefixes. Nothing from a submission runs."""

from __future__ import annotations
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
LIMIT = 1024**2
REVISIONS = json.loads((HERE / "revisions.json").read_bytes())


def sha(data):
  return "sha256:" + hashlib.sha256(data).hexdigest()


def git(where, *args, data=None):
  return subprocess.run(
    [
      "git",
      "-C",
      str(where),
      "-c",
      "http.version=HTTP/1.1",
      "-c",
      "credential.helper=",
      "-c",
      "core.hooksPath=/dev/null",
      "--literal-pathspecs",
      *args,
    ],
    env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1"),
    capture_output=True,
    check=True,
    timeout=200,
    input=data,
  ).stdout


def records(root, version, revision):
  repo = "mlcommons/training_results_v" + version
  tree = root / "trees" / (version + ".git")
  origin = "https://github.com/" + repo + ".git"
  if not tree.exists():
    tree.mkdir(parents=True)
    git(tree, "init", "--quiet")
    git(tree, "remote", "add", "origin", origin)
    git(tree, "config", "remote.origin.promisor", "true")
    git(tree, "config", "remote.origin.partialclonefilter", "blob:none")
  if git(tree, "remote", "get-url", "origin").decode().strip() != origin:
    raise ValueError("Repository changed")
  try:
    git(tree, "rev-parse", "--verify", revision + "^{commit}")
  except subprocess.CalledProcessError:
    git(tree, "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", revision)
  entries = {}
  for line in git(tree, "ls-tree", "-rz", revision).decode().split("\0"):
    if not line:
      continue
    meta, path = line.split("\t", 1)
    mode, kind, oid = meta.split()
    if not re.fullmatch(r"[^/]+/(?:systems/[^/]+\.json|results/[^/]+/[^/]+/result_[0-9]+\.txt)", path):
      continue
    parts = PurePosixPath(path).parts
    if (
      kind != "blob"
      or mode not in ("100644", "100755")
      or ".." in parts
      or path != str(PurePosixPath(path))
      or any(ord(c) < 32 for c in path)
    ):
      raise ValueError("Unexpected entry")
    entries[path] = oid
  declared = sorted(k for k in entries if k.split("/")[1] == "systems")
  if not declared:
    raise ValueError("Missing system list")
  # Only regular JSON files, restored to a fresh, study-owned shallow repository.
  git(
    tree,
    "restore",
    "--source=" + revision,
    "--worktree",
    "--pathspec-from-file=-",
    "--pathspec-file-nul",
    data=b"\0".join(p.encode() for p in declared) + b"\0",
  )

  def entry(p):
    return dict(
      path=p, git=entries[p], origin=f"https://raw.githubusercontent.com/{repo}/{revision}/" + quote(p, safe="/")
    )

  items = {}
  for i, p in enumerate(declared, 1):
    code = "V" + version.replace(".", "") + f"{i:03d}"
    source = tree / p
    if (
      source.is_symlink()
      or source.stat().st_size > LIMIT
      or git(tree, "hash-object", "--no-filters", "--", p).decode().strip() != entries[p]
    ):
      raise ValueError("Declaration changed")
    vendor = p.split("/")[0]
    name = PurePosixPath(p).stem
    logs = sorted(k for k in entries if k.startswith(f"{vendor}/results/{name}/"))
    config = source.read_bytes()
    target = root / "systems" / (code + ".json")
    target.parent.mkdir(exist_ok=True)
    if target.exists():
      if target.is_symlink() or target.read_bytes() != config:
        raise ValueError("Cached declaration drift")
    else:
      target.write_bytes(config)
    items[code] = dict(
      version=version,
      submitter=vendor,
      revision=revision,
      system=dict(entry(p), seal=sha(config), size=len(config)),
      logs=len(logs),
      run=entry(logs[0]) if logs else None,
    )
  return items


def log_prefix(root, key, item):
  spec = item["run"]
  if spec is None:
    return "no_pair"
  folder = root / "logs"
  folder.mkdir(exist_ok=True)
  path = folder / (key + ".txt")
  receipt = folder / (key + ".json")
  if receipt.exists():
    saved = json.loads(receipt.read_bytes())
    if saved["origin"] != spec["origin"] or saved["git"] != spec["git"] or sha(path.read_bytes()) != saved["seal"]:
      raise ValueError("Wrong prefix")
    spec.update(saved)
    return "cached"
  with TemporaryDirectory(dir=folder) as tmp:
    target = Path(tmp) / "body"
    head = Path(tmp) / "headers"
    try:
      p = subprocess.run(
        [
          "curl",
          "--proto",
          "=https",
          "--silent",
          "--show-error",
          "--fail",
          "--retry",
          "1",
          "--connect-timeout",
          "8",
          "--max-time",
          "36",
          "--range",
          f"0-{LIMIT - 1}",
          "--max-filesize",
          str(LIMIT),
          "-D",
          str(head),
          "-o",
          str(target),
          "--write-out",
          "%{response_code}",
          spec["origin"],
        ],
        capture_output=True,
        timeout=90,
      )
    except subprocess.TimeoutExpired:
      spec["failure"] = "timeout"
      return "failed"
    if p.returncode or p.stdout not in (b"200", b"206"):
      spec["failure"] = f"curl_{p.returncode}_http_{p.stdout.decode('ascii', 'replace')}"
      return "failed"
    data = target.read_bytes()
    if len(data) > LIMIT or not data:
      raise ValueError("Invalid prefix")
    total = len(data)
    if p.stdout == b"206":
      matches = re.findall(rb"(?mi)^content-range: *bytes 0-([0-9]+)/([0-9]+)\s*$", head.read_bytes())
      if len(matches) != 1 or int(matches[0][0]) + 1 != len(data):
        raise ValueError("Wrong range")
      total = int(matches[0][1])
      if len(data) != min(LIMIT, total):
        raise ValueError("Truncated prefix")
    if total == len(data) and git(root, "hash-object", "--stdin", data=data).decode().strip() != spec["git"]:
      spec["failure"] = "wrong_blob"
      return "failed"
    spec.update(seal=sha(data), size=len(data), total=total, complete=len(data) == total)
    target.rename(path)
    path.chmod(0o600)
    receipt.write_text(json.dumps(spec, sort_keys=True))
    return "read"


def collect(root):
  meta = {p: sha((HERE / p).read_bytes()) for p in ("protocol.md", "revisions.json", "collect.py")}
  cohort = {}
  for version, revision in REVISIONS.items():
    cohort.update(records(root, version, revision))
  print("locked", len(cohort), flush=True)

  def fetch(key):
    return log_prefix(root, key, cohort[key])

  counts = Counter()
  with ThreadPoolExecutor(max_workers=3) as pool:
    for i, status in enumerate(pool.map(fetch, cohort), 1):
      counts[status] += 1
      if i % 50 == 0:
        print(i, counts, flush=True)
  return dict(format="texsys.submitted.systems/1", program=meta, subjects=cohort)


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  start = monotonic()
  doc = collect(a.corpus.resolve())
  with a.out.open("x", encoding="utf-8") as f:
    json.dump(doc, f, indent=2, sort_keys=True, ensure_ascii=False)
    f.write("\n")
  print(len(doc["subjects"]), round(monotonic() - start, 3))
