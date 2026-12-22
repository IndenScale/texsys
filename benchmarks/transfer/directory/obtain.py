"""Acquire a fixed sample of public materials without following document links or loading repository code."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
import csv
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "provenance"))
import acquire_links as acq  # noqa:E402
from acquire_links import file_sha, digest, check, sign, read  # noqa:E402

REGISTER = "sha256:796c736f38bf2b5c6085a7c719c1da8a942e17b949b4488b7e3b4976b50dd011"
VIAL = "sha256:393395516ed115a3402cd9678b99537a4d490c5afee6ffdad5b6bd145c607d74"
REVISION = "dd43959ae5c08d8a28d38a1acf7b04e86b14a344"
ARCHIVE = "https://codeload.github.com/vial-kb/vial-qmk/tar.gz/dd43959ae5c08d8a28d38a1acf7b04e86b14a344"


def entries():
  table = HERE / "addresses.tsv"
  check(file_sha(table) == REGISTER, "Address selection changed")
  data = {}
  with table.open() as f:
    for row in csv.DictReader(f, delimiter="\t"):
      u = urlsplit(row["url"])
      check(
        u.scheme == "https" and u.netloc == row["host"] and u.path.lower().endswith(".pdf") and not u.fragment,
        "Non-static input",
      )
      code = "F" + digest(row["url"].encode())[7:31]
      check(code not in data, "Repeated address")
      data[code] = row
  check(len(data) == 45, "Missing records")
  return data


def get(w, k, url, kind):
  path = w / "archives" / (k + ".json")
  source = w / "archives" / (k + (".tgz" if kind == "keyboard" else ".pdf"))
  tag = dict(address=url, kind=kind, reader=file_sha(Path(acq.__file__)))
  if not path.exists():
    start = monotonic()
    utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if kind == "keyboard" and source.exists():
      check(file_sha(source) == VIAL, "Unknown archive")
      state, events = "acquired", []
    else:
      check(not source.exists(), "Unregistered file")
      with TemporaryDirectory(dir=w) as d:
        tmp = Path(d) / "transfer"
        state, events = acq.static(url, tmp, 64 * 1024**2, b"%PDF-" if kind == "facility" else b"\x1f\x8b")
        if state == "acquired":
          tmp.rename(source)
    details = dict(
      **tag,
      utc=utc,
      seconds=round(monotonic() - start, 4) if events else None,
      status=state,
      events=events,
      sha=file_sha(source) if state == "acquired" else None,
      bytes=source.stat().st_size if source.exists() else 0,
    )
    sign(path, details)
  item = read(path)
  check(all(item.get(k) == v for k, v in tag.items()), "Stale download")
  if item["status"] == "acquired":
    check(
      not source.is_symlink() and file_sha(source) == item["sha"] and source.stat().st_size == item["bytes"],
      "Wrong material",
    )
  else:
    check(not source.exists(), "Unexpected media")
  return item


def acquire(w):
  t = monotonic()
  (w / "archives").mkdir(exist_ok=True, parents=True)
  sources = entries()
  batch = get(w, "vial", ARCHIVE, "keyboard")
  check(batch["sha"] == VIAL, "Unverified keyboard corpus")
  with ThreadPoolExecutor(4) as pool:
    keys = sorted(sources)
    results = {
      k: v for k, v in zip(keys, pool.map(lambda k: get(w, k, sources[k]["url"], "facility"), keys), strict=True)
    }
  body = dict(
    format="texsys.material.origins/1",
    selection=REGISTER,
    method=file_sha(Path(__file__)),
    firmware=batch,
    records=results,
  )
  token = sign(w / "origins.json", body)
  if not (w / "transfer-clock.json").exists():
    sign(w / "transfer-clock.json", dict(receipt=token, elapsed=round(monotonic() - t, 4), workers=4))
  print(token, Counter(v["status"] for v in results.values()), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  acquire(p.parse_args().home.resolve())
