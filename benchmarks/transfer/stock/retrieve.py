"""Collect public static media with an immutable source registration per acquisition."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import acq, check, read, sign, file_sha, verify, digest  # noqa:E402

REGISTER = "sha256:e675cab047efa0a4288c61741408f02ce1f851d7143afbde8ce8937cca30cdd0"


def identity(key):
  return dict(
    kind="projects",
    key=key,
    selection=REGISTER,
    reader=file_sha(Path(__file__)),
    transport=file_sha(Path(acq.__file__)),
  )


def checked(w, key):
  record, blob = acq.location(w, "projects", key)
  item = read(record)
  check(all(item.get(k) == v for k, v in identity(key).items()), "Source changed")
  if item["status"] == "acquired":
    check(file_sha(blob) == item["sha"] and blob.stat().st_size == item["bytes"], "Changed acquisition")
  else:
    check(not blob.exists(), "Unexpected media")
  return item


def acquire(w, key):
  record, blob = acq.location(w, "projects", key)
  if record.exists():
    return checked(w, key)
  t = monotonic()
  item = dict(**identity(key), utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
  with TemporaryDirectory(dir=w) as d:
    root = Path(d)
    rev, status = acq.revision(key, root)
    item.update(status=status, revision=rev)
    if rev:
      target = root / "download"
      url = "https://codeload.github.com/" + key + "/tar.gz/" + rev
      status, events = acq.static(url, target, 64 * 1024**2, b"\x1f\x8b")
      item.update(status=status, events=events)
      if status == "acquired":
        item.update(sha=file_sha(target), bytes=target.stat().st_size)
        check(not blob.exists(), "Unregistered media")
        target.rename(blob)
  item["seconds"] = round(monotonic() - t, 5)
  sign(record, item)
  return checked(w, key)


def run(w):
  plan = verify(w, REGISTER)["projects"]
  (w / "collection/projects").mkdir(exist_ok=True, parents=True)
  t = monotonic()
  rows = {}
  counts = Counter()
  with ThreadPoolExecutor(4) as jobs:
    queue = {jobs.submit(acquire, w, k): k for k in sorted(plan, key=lambda k: digest(k.encode()))}
    for f in as_completed(queue):
      item = f.result()
      check(item["key"] == queue[f], "Changed identity")
      rows[item["key"]] = item
      counts[item["status"]] += 1
      if len(rows) % 20 == 0:
        print(len(rows), len(plan), dict(counts), round(monotonic() - t, 2), flush=True)
  check(rows.keys() == plan.keys(), "Incomplete transfer")
  doc = dict(selection=REGISTER, program=file_sha(Path(__file__)), kind="projects", summary=dict(counts), items=rows)
  print(sign(w / "projects.json", doc), dict(counts), round(monotonic() - t, 3))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  run(p.parse_args().home.resolve())
