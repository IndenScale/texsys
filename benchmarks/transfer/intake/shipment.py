"""Attach the raw, deduplicated and logical denominators to a deterministic offline Harbor archive."""

from __future__ import annotations
from collections import Counter
from argparse import ArgumentParser
from gzip import GzipFile
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory

from novel import HERE, read_receipt, check, file_sha, load, write, seal, fingerprint
from harbor_pack import inventory


def pack(src, target):
  before = inventory(src)
  prefix = target.name.removesuffix(".tar.gz")
  with (
    target.open("xb") as raw,
    GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped,
    tarfile.open(mode="w", fileobj=zipped) as archive,
  ):
    for key in sorted(before):
      info = archive.gettarinfo(str(src / key), prefix + "/" + key)
      info.mtime = info.uid = info.gid = 0
      info.uname = info.gname = ""
      if info.isfile():
        info.mode = 0o755 if info.mode & 0o111 else 0o644
        with (src / key).open("rb") as stream:
          archive.addfile(info, stream)
      else:
        check(info.isdir(), "Special files are not allowed")
        info.mode = 0o755
        archive.addfile(info)
  with TemporaryDirectory(dir=target.parent) as tmp, tarfile.open(target, "r:gz") as archive:
    archive.extractall(tmp, filter="data")
    check(before == inventory(Path(tmp) / prefix) == inventory(src), "Offline extraction drift")
  return dict(
    archive=file_sha(target),
    fingerprint=fingerprint(before),
    bytes=target.stat().st_size,
    files=sum(v is not None for v in before.values()),
  )


def known(work):
  items = load(work / "seen/files.json")
  rows = {}
  for name in ("declarations", "documents", "standalone", "paired", "native"):
    src = work / "frozen" / name
    pin = load(src / "receipt.json")["content"]
    root = read_receipt(src, pin)
    manifest = load(root / "inputs.json")["entries"]
    cases = load(root / "compiled/report.json")["subjects"]
    details = {}
    for code, metadata in manifest.items():
      check(metadata["seal"] == items.pop(name + "/" + code), "Missing raw material")
      if metadata["auxiliary"]:
        check(metadata["log_seal"] == items.pop(name + "/" + metadata["auxiliary"]), "Missing log")
      row = cases[metadata["subject"]]
      details[code] = dict(
        admission=row["admission"],
        medium=row["medium"],
        reason=row["blockers"],
        variants=sorted(row["tasks"]),
        support=row["support"],
      )
    rows[name] = dict(
      content=pin,
      times_ms=load(src / "timings.json")["total_ms"],
      summary=load(root / "summary.json"),
      raw=details,
      entries=dict(Counter(r["admission"] for r in details.values())),
    )
  check(not items, "Omitted records")
  return rows


def main(work):
  check(load(work / "freeze.json") == seal(), "Unpinned engine")
  observed = load(work / "measure.json")
  key = observed["stages"]["blind"]["content"]
  check(load(work / "trial-1.stdout")["content"] == load(work / "verify.log")["content"] == key, "Replay drift")
  release = read_receipt(work / "trial-1", key)
  data = release / "harbor"
  archive = pack(data, work / "texsys-harbor-v7.tar.gz")
  rows = known(work)
  write(work / "regression.json", dict(inputs=file_sha(work / "seen/files.json"), groups=rows))
  body = dict(
    **archive,
    content=key,
    engine=seal()["engine"],
    audit=file_sha(work / "measure.json"),
    tasks=load(release / "summary.json")["tracks"],
    controls=load(release / "tasks.json")["certified"],
    manifests={f.name: file_sha(f / "dataset.toml") for f in data.iterdir()},
  )
  write(work / "dataset.json", body)
  print(HERE.name, body)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  main(p.parse_args().work.resolve())
