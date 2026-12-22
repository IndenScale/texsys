"""Register site publications separately from the historical engineering and equipment corpora."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from urllib.parse import urlsplit
import csv
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path[:0] = [str(LAB / "plant"), str(LAB / "provenance")]
import inventory as earlier  # noqa:E402
from register_links import digest, check, read, sign, file_sha  # noqa:E402

STAGES = earlier.STAGES
DOCUMENTS = {
  "protocol.md": "sha256:f7945ba9b7e9e8eaff8fa2947fa3e9b0d7a15a459fa11524a7af9fe8b23ef6b7",
  "queries.tsv": "sha256:f74532a86588ea29f7e68c7c344cb1095514000d48e48d8257d11b71ea3266ed",
  "sites.tsv": "sha256:7ea217744fb019878f432d9b3441c37b5ad26d0893327b4a7acb8be058603f96",
}
SITES = {
  "services.global.ntt",
  "www.coltdatacentres.net",
  "virtusdatacentres.com",
  "assets.sttelemediagdc.com",
  "www.nextdc.com",
  "www.databank.com",
}
PREVIOUS = "sha256:ace150f768c168b41935f8eacb6e4776010b6f9e61f9a7f8f862360d18c080e3"
LINKS = "sha256:186c8cd6fdeb6ea500d1696e4de754d7efa8f14757cc7f06bb63a9615de8a585"


def rows(name):
  with (HERE / name).open(encoding="utf-8") as f:
    return list(csv.DictReader(f, delimiter="\t"))


def selection(w):
  check(all(file_sha(HERE / k) == v for k, v in DOCUMENTS.items()), "Source protocol changed")
  check(
    file_sha(w.parent / "survey33/received.json") == PREVIOUS and file_sha(w.parent / "links32/before.json") == LINKS,
    "Unverified historical groups",
  )
  lookup = {r["key"] for r in rows("queries.tsv")}
  subjects = {}
  phases = {}
  for row in rows("sites.tsv"):
    url = row["url"]
    h = urlsplit(url)
    phase = row["phase"]
    check(
      h.scheme == "https"
      and h.netloc == row["host"] in SITES
      and h.path.lower().endswith(".pdf")
      and not h.fragment
      and set(row["queries"].split(",")) <= lookup
      and phases.setdefault(h.netloc, phase) == phase
      and phase in STAGES[1:],
      "Unregistered source",
    )
    key = "U" + digest(url.encode())[7:27].upper()
    check(key not in subjects, "Duplicate entry")
    subjects[key] = dict(url=url, series=h.netloc + "/" + row["series"], host=h.netloc, phase=phase)
  check(
    len(subjects) == 61 and len({s["series"] for s in subjects.values()}) == 46 and set(phases) == SITES,
    "Population drift",
  )
  return dict(
    format="texsys.publications.selection/1",
    protocol=DOCUMENTS,
    prior=PREVIOUS,
    catalog=LINKS,
    subjects=subjects,
    program=file_sha(Path(__file__)),
    fetch=file_sha(Path(earlier.fetch.__file__)),
  )


def receipt(w, pin):
  data = selection(w)
  check(file_sha(w / "origins.json") == pin and read(w / "origins.json") == data, "Different survey")
  return data


def collect(w, pin):
  sources = receipt(w, pin)["subjects"]
  root = w / "media"
  root.mkdir(exist_ok=True)

  def fetch(k):
    m = root / (k + ".json")
    f = root / (k + ".pdf")
    if m.exists():
      r = read(m)
      check(
        r["origin"] == pin and r["key"] == k and (file_sha(f) if f.exists() else None) == r["source"], "Edited download"
      )
      return r
    start = monotonic()
    with TemporaryDirectory(dir=root) as tmp:
      path = Path(tmp) / "original"
      code, attempts = earlier.fetch.static(sources[k]["url"], path, 48 * 1024**2, b"%PDF-")
      if code == "acquired":
        check(path.read_bytes()[:64].lstrip().startswith(b"%PDF-") and not f.exists(), "Wrong media")
        path.rename(f)
      r = dict(
        key=k,
        origin=pin,
        status=code,
        source=file_sha(f) if code == "acquired" else None,
        size=f.stat().st_size if code == "acquired" else 0,
        requests=attempts,
        seconds=round(monotonic() - start, 6),
        utc=datetime.now(timezone.utc).isoformat(),
      )
      sign(m, r)
      print(k, code, flush=True)
      return r

  with ThreadPoolExecutor(max_workers=6) as jobs:
    arrival = list(jobs.map(fetch, sorted(sources)))
  old = read(w.parent / "survey33/received.json")["delivery"]
  seen = {v["digest"]: v["canonical"] for v in old.values() if v["digest"]}
  rows = {}
  for item in sorted(arrival, key=lambda a: (sources[a["key"]]["phase"], a["key"])):
    k = item["key"]
    token = item["source"]
    rows[k] = dict(item, canonical=seen.setdefault(token, k) if token else None)
  check(sources.keys() == rows.keys() and sources.keys().isdisjoint(old), "Unmapped sources")
  result = dict(
    format="texsys.publications.received/1",
    index=pin,
    entries=rows,
    counts=dict(Counter(v["status"] for v in rows.values())),
  )
  print(result["counts"], sign(w / "delivery.json", result), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--collect")
  a = p.parse_args()
  w = a.home.resolve()
  if a.collect:
    collect(w, a.collect)
  else:
    print(sign(w / "origins.json", selection(w)))
