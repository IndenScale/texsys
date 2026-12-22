"""Pre-register independent measurement series and materialize their immutable source bytes."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import defaultdict, Counter
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess
import sys
from time import perf_counter
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/recordings")]
from record_paths import local, check  # noqa: E402

SOURCE = {
  "tg": (
    "ThereminGoat/force-curves",
    "a29a16271a715659970bcaa5a45a0db3ff827aa0",
    "Attribution requested by ThereminGoat",
  ),
  "bp": (
    "bluepylons/Open-Switch-Curve-Meter",
    "af772d91768f48b3223b7d64b3cdbd5cd1ad02eb",
    "CC BY 4.0, bluepylons, https://creativecommons.org/licenses/by/4.0/",
  ),
}
SPLIT = {"dev": 32, "reserve": 64}
seal = local.file_sha
load = local.load
write = local.write


def token(*fields):
  return sha256(("\0".join(("texsys-force-a", *fields))).encode()).hexdigest()


def catalog(home, k):
  repo, ref, license = SOURCE[k]
  dst = home / "catalog" / (k + ".json")
  url = f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1"
  if not dst.exists():
    dst.parent.mkdir(exist_ok=True, parents=True)
    body = subprocess.check_output(
      ["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "2", "--max-time", "60", url]
    )
    json.loads(body)
    with dst.open("xb") as f:
      f.write(body)
  doc = json.loads(dst.read_bytes())
  check(not doc["truncated"] and doc["sha"] == ref, "Partial or wrong catalogue")
  groups = defaultdict(list)
  for item in doc["tree"]:
    path = item["path"]
    ext = Path(path).suffix.lower()
    if item["type"] != "blob":
      continue
    if k == "bp":
      if not path.startswith("Force curve measurements/") or ext != ".ods":
        continue
      name = path
    else:
      if "/" not in path or ext not in (".csv", ".xlsx"):
        continue
      name = path.split("/")[0]
    check(
      item["mode"] == "100644" and re.fullmatch("[0-9a-f]{40}", item["sha"]) and 0 < item["size"] < 64 * 1024**2,
      "Invalid source entry",
    )
    groups[name].append(dict(path=path, blob=item["sha"], bytes=item["size"], suffix=ext))
  if k == "tg":
    groups = {k: rows for k, rows in groups.items() if any(p["suffix"] == ".csv" for p in rows)}
  return groups, dict(
    repo=repo,
    ref=ref,
    license=license,
    api=url,
    receipt=seal(dst),
    population=len(groups),
    documents=sum(map(len, groups.values())),
  )


def index(home):
  selected = {}
  catalogs = {}
  prior = defaultdict(list)
  summary = {}
  for src in SOURCE:
    groups, meta = catalog(home, src)
    catalogs[src] = meta
    cohorts = defaultdict(lambda: defaultdict(list))
    for name in groups:
      label = Path(name).stem if src == "bp" else name
      family = re.search(r"[^\W_]+", label.casefold()).group(0)
      fold = "reserve" if int(token(family)[:2], 16) % 2 else "dev"
      cohorts[fold][family].append(name)
    for split, count in SPLIT.items():
      lines = cohorts[split]
      rank = lambda name: token(src, name)  # noqa: E731
      candidates = sorted(
        (i, rank(name), f, name) for f, items in lines.items() for i, name in enumerate(sorted(items, key=rank))
      )
      check(len(candidates) >= count, "Population too small")
      pool = candidates[:count]
      summary[src + "-" + split] = dict(
        available=len(candidates),
        sample=len(pool),
        families=len({r[2] for r in pool}),
        files=sum(len(groups[y]) for i, r, f, y in pool),
      )
      for _, order, family, name in pool:
        key = "C" + order[:16]
        check(key not in selected, "Ambiguous group")
        parts = {}
        for row in groups[name]:
          file = key + "-" + token(src, row["path"])[:16] + row["suffix"]
          check(file not in parts, "Ambiguous member")
          parts[file] = row
          prior[row["blob"]].append([split, key, file])
        selected[key] = dict(provider=src, fold=split, family=family, series=name, files=parts)
  common = {k: v for k, v in prior.items() if len(v) > 1}
  check(
    {x["family"] for x in selected.values() if x["fold"] == "dev"}.isdisjoint(
      {x["family"] for x in selected.values() if x["fold"] == "reserve"}
    ),
    "Contaminated split",
  )
  return dict(
    format="texsys.force.collection/1",
    catalogs=catalogs,
    summary=summary,
    selected=selected,
    duplicates=common,
    program=seal(Path(__file__)),
    policy=seal(HERE / "protocol.md"),
  )


def locked(home, pin):
  dst = home / "pool.json"
  check(seal(dst) == pin and index(home) == load(dst), "Registry change")
  return load(dst)


def git(repo, args, stdin=None):
  return subprocess.check_output(
    [
      "git",
      "--git-dir=" + str(repo),
      "-c",
      "core.hooksPath=/dev/null",
      "-c",
      "submodule.recurse=false",
      "-c",
      "maintenance.auto=false",
      *args,
    ],
    input=stdin,
    timeout=600,
  )


def fetch(home, src, blobs):
  root = home / "objects" / src
  repo, ref, _ = SOURCE[src]
  url = "https://github.com/" + repo + ".git"
  if not root.exists():
    root.parent.mkdir(exist_ok=True, parents=True)
    git(root, ["init", "--bare", "-q", "--template="])
    git(root, ["remote", "add", "origin", url])
  check(git(root, ["remote", "get-url", "origin"]).decode().strip() == url, "Wrong source")
  git(root, ["-c", "protocol.version=2", "fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags", "origin", ref])
  tree = git(root, ["ls-tree", "-rz", ref])
  items = {z.split(b"\t", 1)[1].decode(): z.split(b"\t", 1)[0].decode() for z in tree.split(b"\0") if z}
  check(all(items.get(r["path"]) == "100644 blob " + r["blob"] for r in blobs.values()), "Published SHA differs")
  oids = sorted(blobs)
  for i in range(0, len(oids), 40):
    group = oids[i : i + 40]
    t = perf_counter()
    git(
      root,
      [
        "-c",
        "fetch.negotiationAlgorithm=noop",
        "fetch",
        "-q",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--filter=blob:none",
        "origin",
        "--stdin",
      ],
      ("\n".join(group) + "\n").encode(),
    )
    print(src, i + len(group), len(oids), round(perf_counter() - t, 3), flush=True)
  return root


def retrieve(home, pin):
  doc = locked(home, pin)
  dst = home / "downloads.json"
  check(not dst.exists(), "Prior delivery")
  reports = {}
  for src in SOURCE:
    files = [
      (k, b["fold"], f, r) for k, b in doc["selected"].items() if b["provider"] == src for f, r in b["files"].items()
    ]
    blobs = {r["blob"]: r for _, _, _, r in files}
    start = perf_counter()
    root = fetch(home, src, blobs)
    elapsed = perf_counter() - start
    info = {}
    for key, split, f, rec in files:
      dest = home / "originals" / split / f
      t = perf_counter()
      raw = git(root, ["cat-file", "blob", rec["blob"]])
      check(
        len(raw) == rec["bytes"] and git(root, ["hash-object", "--stdin"], raw).strip() == rec["blob"].encode(),
        "Different source data",
      )
      if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent) as tmp:
          (Path(tmp) / "part").write_bytes(raw)
          (Path(tmp) / "part").rename(dest)
      check(dest.read_bytes() == raw, "Changed local copy")
      info[f] = dict(
        group=key, split=split, bytes=len(raw), seal=seal(dest), extract_ms=round(1000 * (perf_counter() - t), 4)
      )
    reports[src] = dict(
      fetch_ms=round(elapsed * 1000, 3), elapsed_ms=round(1000 * (perf_counter() - start), 3), files=info
    )
  check(locked(home, pin) == doc, "Registry drift")
  write(dst, dict(format="texsys.force.originals/1", registry=pin, measurements=reports))
  print(seal(dst), sum(len(x["files"]) for x in reports.values()))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("--expect")
  args = parser.parse_args()
  directory = args.home.resolve()
  if args.expect:
    retrieve(directory, args.expect)
  else:
    target = directory / "pool.json"
    check(not target.exists(), "Keep the first selection")
    doc = index(directory)
    write(target, doc)
    print(
      seal(target),
      doc["summary"],
      len(doc["duplicates"]),
      Counter(len({v[0] for v in x}) for x in doc["duplicates"].values()),
    )
