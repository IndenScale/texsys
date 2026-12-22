"""Acquire exact, public inputs. Never execute code from a subject or follow links embedded in it."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STUDY = ROOT / "benchmarks/transfer"


def digest(data):
  return "sha256:" + sha256(data).hexdigest()


def file_sha(path):
  import hashlib

  if path.is_symlink() or not path.is_file():
    raise ValueError("Missing regular input: " + path.name)
  with path.open("rb") as stream:
    return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def encode(obj):
  return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def write(path, obj):
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("x") as stream:
    json.dump(obj, stream, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
    stream.write("\n")


def checked_name(rel):
  path = PurePosixPath(rel)
  if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in rel or str(path) != rel:
    raise ValueError("Invalid relative path.")
  return path


def read_study(study=STUDY):
  manifest = json.loads((study / "sources.json").read_text())
  pages = {}
  for row in (study / "pages.sha256").read_text().splitlines():
    if not row.strip():
      continue
    checksum, name = row.split("  ", 1)
    if not re.fullmatch(r"[a-f0-9]{64}", checksum) or name in pages:
      raise ValueError("Ambiguous checksum list.")
    pages[name] = checksum
  failures = {}
  if (study / "retrieval.json").is_file():
    log = json.loads((study / "retrieval.json").read_bytes())
    if log["manifest"] != file_sha(study / "sources.json"):
      raise ValueError("retrieval manifest drift")
    failures = {d["id"]: d for d in log["rows"] if d["status"] in ("unavailable", "wrong_type")}
  items = {}
  for item in manifest["subjects"]:
    code, kind = item["id"], item["source"]
    if (
      not re.fullmatch(r"[A-Z][0-9]{2,6}", code) or code in items or item["split"] not in {"dev", "reserve", "external"}
    ):
      raise ValueError(code)
    if kind in manifest["archives"]:
      record = manifest["archives"][kind]
      rel = record["prefix"] + item["locator"]
      checked_name(rel)
      name = record["repo"].split("/")[1]
      items[code] = dict(
        item,
        archive=name,
        path=name + "/" + rel,
        seal="sha256:" + record["sha256"],
        origin=f"https://github.com/{record['repo']}/tree/{record['commit']}/{rel}",
      )
    elif kind in ("html", "pdf"):
      name = "pages/" + code + "." + kind
      if not item["locator"].startswith("https://"):
        raise ValueError(code)
      if code in failures and name not in pages:
        failure = failures[code]
        if failure["origin"] != item["locator"] or failure["name"] != name or "digest" in failure:
          raise ValueError("retrieval evidence drift")
        items[code] = dict(
          item, path=name, origin=item["locator"], seal=None, retrieval_failure=failure.get("http", "")
        )
      else:
        items[code] = dict(item, path=name, seal="sha256:" + pages[name], origin=item["locator"])
    else:
      raise ValueError("Unsupported input format " + kind)
  return items, manifest["archives"]


def acquire(root, name, url, checksum, allow):
  target = root / checked_name(name)
  if not target.exists() and allow:
    target.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=root) as stage:
      temp = Path(stage) / "new"
      subprocess.run(
        [
          "curl",
          "--proto",
          "=https",
          "--proto-redir",
          "=https",
          "-fLsS",
          "--retry",
          "2",
          "--max-time",
          "240",
          "--max-filesize",
          "100000000",
          "-o",
          str(temp),
          url,
        ],
        check=True,
        timeout=760,
      )
      if checksum != file_sha(temp):
        raise ValueError("Source revision differs; preserve the previous snapshot and evaluate as a new input.")
      temp.rename(target)
  if checksum != file_sha(target):
    raise ValueError("Changed source " + name)
  return target


def materialize(archive, folder, commit):
  """Pinned source packages are the authority. Reject traversal, duplicate members and links."""
  folder.mkdir(exist_ok=True)
  if folder.is_symlink():
    raise ValueError("Linked package.")
  seen = set()
  with tarfile.open(archive, "r:gz") as files:
    for entry in files:
      prefix, _, rel = entry.name.partition("/")
      if not prefix.endswith("-" + commit):
        raise ValueError("Archive does not identify its revision.")
      if entry.isdir():
        continue
      if not entry.isfile() or rel in seen:
        raise ValueError("Nonregular or duplicate input.")
      seen.add(rel)
      path = folder / checked_name(rel)
      if any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(folder)):
        raise ValueError("Linked source path.")
      path.parent.mkdir(parents=True, exist_ok=True)
      raw = files.extractfile(entry).read()
      if path.exists():
        if path.read_bytes() != raw:
          raise ValueError("Extraction differs from archive: " + rel)
      else:
        with path.open("xb") as stream:
          stream.write(raw)
  # Case-preserving APFS can share directories such as YMDK and ymdk. Never merge two files.
  index = {key.casefold(): key for key in seen}
  if len(index) != len(seen):
    raise ValueError("Two archive files collide on a case-insensitive volume.")
  extra = []
  for p in folder.rglob("*"):
    if p.is_symlink():
      raise ValueError("Linked extracted input.")
    if p.is_dir():
      continue
    rel = p.relative_to(folder).as_posix()
    expected = index.get(rel.casefold())
    if not expected or not p.samefile(folder / expected) or p.stat().st_nlink != 1:
      extra.append(str(p))
  if extra:
    raise ValueError("Unexpected files in extracted source: " + str(extra[:3]))
  return len(seen)


def prepare(root, *, online=False, study=STUDY):
  start = perf_counter()
  root.mkdir(parents=True, exist_ok=True)
  subjects, archives = read_study(study)
  receipts = {}
  for name, info in archives.items():
    repo, commit = info["repo"], info["commit"]
    short = repo.split("/")[1]
    url = f"https://codeload.github.com/{repo}/tar.gz/{commit}"
    data = acquire(root, short + ".tgz", url, "sha256:" + info["sha256"], online)
    count = materialize(data, root / short, commit)
    receipts[name] = dict(files=count, bytes=data.stat().st_size, checksum=file_sha(data), url=url)
  for code, item in subjects.items():
    if item["seal"] is None:
      continue
    if "archive" not in item:
      acquire(root, item["path"], item["origin"], item["seal"], online)
    if not (root / item["path"]).exists():
      raise FileNotFoundError(item["path"])
  return dict(
    format="texsys.sources/1",
    archives=receipts,
    subjects=subjects,
    manifest=file_sha(study / "sources.json"),
    pages=file_sha(study / "pages.sha256"),
    wall_s=round(perf_counter() - start, 6),
  )


def configure():
  import sys

  if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
  os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


if __name__ == "__main__":
  import argparse

  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("output", type=Path)
  p.add_argument("--fetch", action="store_true")
  args = p.parse_args()
  result = prepare(args.corpus.resolve(), online=args.fetch)
  write(args.output, result)
  print(len(result["subjects"]), result["wall_s"])
