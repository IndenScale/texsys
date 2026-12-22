"""Take a reproducible data-only snapshot of the preassigned engineering records. No extraction at acquisition."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit, quote
import hashlib
import subprocess
import sys
import json
import shutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intake"))
from panel import file_sha, write, tracked  # noqa: E402
from texsys.strict_json import load  # noqa: E402

ESIF = ("M-D-Murphy/Data-Centre-Waste-Heat", "f2f733afb2e788a7a8ba1145f2f4d0762ecff133")
GROUPS = {
  "frontier": "dev",
  "esif": "dev",
  "z14163174": "reserve",
  "z19398358": "reserve",
  "z24831920": "reserve",
  "z23237930": "reserve",
  "z7588815": "reserve",
  "z22797095": "superseded",
}
INFO = {
  "frontier": "https://api.figshare.com/v2/articles/24391240",
  "z19398358": "https://zenodo.org/api/records/19398358",
  "z24831920": "https://zenodo.org/api/records/24831920",
  "z22797095": "https://zenodo.org/api/records/22797095",
  "z23237930": "https://zenodo.org/api/records/23237930",
  "z7588815": "https://zenodo.org/api/records/7588815",
  "z14163174": "https://zenodo.org/api/records/14163174",
}


def check(c, reason):
  if not c:
    raise ValueError(reason)


def scripts():
  return {
    p.name: file_sha(p)
    for p in [
      HERE / "capture.py",
      HERE / "protocol.md",
      HERE.parent / "intake/panel.py",
      HERE.parent / "structured/collect.py",
    ]
  }


def git_index(work):
  paths = tracked(work / "esif", *ESIF, lambda s: s.endswith(".csv") or s == "README.md")
  rows = []
  for name, oid in sorted(paths.items()):
    if not name.endswith(".csv"):
      continue
    p = work / "esif" / name
    rows.append(dict(path=name, object=oid, seal=file_sha(p), bytes=p.stat().st_size, links=[]))
  return rows


def files(key, data):
  info = data.get("metadata", data)
  records = data["files"]
  selected = sorted(records, key=lambda r: (r["size"], r.get("key", "")))
  if key == "z7588815":
    selected = selected[:1]
  out = []
  for r in selected:
    if key == "frontier":
      name = r["name"]
      check(data["version"] == 4 and r["supplied_md5"] == r["computed_md5"], "Unexpected article revision")
      links = [r["download_url"], f"https://figshare.com/ndownloader/files/{r['id']}"]
      checksum = r["computed_md5"]
    else:
      name = r["key"]
      check(str(data["id"]) == key[1:], "Wrong record")
      links = [r["links"]["self"], f"https://zenodo.org/records/{key[1:]}/files/{quote(name)}?download=1"]
      check(r["checksum"].startswith("md5:"), "Expected publisher checksum")
      checksum = r["checksum"][4:]
    check(
      0 < r["size"] <= 1024**3
      and len(checksum) == 32
      and Path(name).name == name
      and name not in (".", "..")
      and not any(ord(c) < 32 or c == "\\" for c in name),
      "Unsafe metadata",
    )
    check(
      all(
        urlsplit(u).scheme == "https"
        and urlsplit(u).netloc in {"ndownloader.figshare.com", "figshare.com", "zenodo.org"}
        for u in links
      ),
      "Unknown origin",
    )
    out.append(dict(path=name, md5=checksum, links=links, bytes=r["size"]))
  return dict(title=info["title"], doi=info["doi"], total_files=len(records), selected=out)


def collect(work):
  target = work / "pool.json"
  check(not target.exists(), "Preserve first population")
  record = {}
  for key, split in GROUPS.items():
    if key == "esif":
      items = git_index(work)
      record[key] = dict(
        split=split,
        repository=ESIF[0],
        commit=ESIF[1],
        total_files=len(items),
        selected=items,
        readme=file_sha(work / "esif/README.md"),
      )
    else:
      path = work / "catalog" / (key + ".json")
      data = json.loads(path.read_bytes())
      record[key] = dict(split=split, registry=INFO[key], catalog=file_sha(path), **files(key, data))
  write(target, dict(format="texsys.thermal.sources/1", programs=scripts(), sources=record))
  print(file_sha(target), [(k, len(v["selected"])) for k, v in record.items()])


def valid(p, entry):
  if p.stat().st_size != entry["bytes"]:
    return False
  if "seal" in entry:
    return entry["seal"] == file_sha(p)
  with p.open("rb") as f:
    return hashlib.file_digest(f, "md5").hexdigest() == entry["md5"]


def transfer(data):
  work, key, part, identifier, row = data
  target = work / "originals" / part / key / row["path"]
  target.parent.mkdir(parents=True, exist_ok=True)
  receipt = dict(group=key, id=identifier, path=row["path"], expected=row["bytes"])
  start = perf_counter()
  history = []
  if target.is_file():
    check(valid(target, row), "Refuse to replace changed original")
    history.append(dict(method="cache"))
  elif row["links"]:
    for n, url in enumerate(row["links"]):
      tmp = target.with_suffix(target.suffix + ".part")
      result = subprocess.run(
        [
          "curl",
          "-q",
          "--silent",
          "--show-error",
          "--fail",
          "--location",
          "--max-redirs",
          "5",
          "--proto",
          "=https",
          "--proto-redir",
          "=https",
          "--connect-timeout",
          "12",
          "--max-time",
          "600",
          "--max-filesize",
          str(row["bytes"]),
          "--retry",
          "1",
          "--output",
          str(tmp),
          "--write-out",
          "%{http_code}",
          url,
        ],
        capture_output=True,
        text=True,
        timeout=1350,
      )
      ok = not result.returncode and tmp.exists() and valid(tmp, row)
      history.append(
        dict(
          method="https",
          index=n,
          http=result.stdout.strip(),
          curl=result.returncode,
          ok=ok,
          bytes=tmp.stat().st_size if tmp.exists() else 0,
        )
      )
      if ok:
        tmp.rename(target)
        break
      tmp.unlink(missing_ok=True)
  else:
    shutil.copyfile(work / "esif" / row["path"], target)
    history.append(dict(method="git"))
  if target.is_file():
    check(valid(target, row), "Corrupt data")
    receipt.update(status="received", seal=file_sha(target))
  else:
    receipt.update(status="unavailable")
  receipt.update(history=history, ms=round(1000 * (perf_counter() - start), 4))
  print(key, identifier, receipt["status"], receipt["expected"], flush=True)
  return receipt


def download(work, pin, run):
  start = perf_counter()
  target = work / (run + ".json")
  check(pin and file_sha(work / "pool.json") == pin and not target.exists(), "Expected pinned pool and unused receipt")
  pool = load(work / "pool.json")
  check(pool["programs"] == scripts(), "Changed acquisition")
  pending = []
  for key, group in pool["sources"].items():
    for i, row in enumerate(group["selected"]):
      pending.append((work, key, group["split"], f"{key}-{i + 1:02d}", row))
  with ThreadPoolExecutor(max_workers=3) as pool:
    rows = list(pool.map(transfer, pending))
  write(
    target,
    dict(
      format="texsys.thermal.downloads/1", pool=pin, results=rows, elapsed_ms=round(1000 * (perf_counter() - start), 4)
    ),
  )
  print(file_sha(target), dict(Counter(r["status"] for r in rows)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--pin")
  p.add_argument("--receipt", default="downloads", choices=["downloads", "repeat", "refresh"])
  args = p.parse_args()
  if not args.pin:
    collect(args.work.resolve())
  else:
    download(args.work.resolve(), args.pin, args.receipt)
