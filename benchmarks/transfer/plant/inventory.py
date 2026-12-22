"""Freeze, collect and deduplicate a multi-publisher public plant design corpus. No ratings are read here."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
import csv
import sys
from urllib.parse import urljoin, urlsplit
from tempfile import TemporaryDirectory
import bs4

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path[:0] = [str(LAB / "provenance"), str(LAB / "interchange")]
import acquire_links as fetch  # noqa:E402
from register_links import digest, read, check, file_sha, sign  # noqa:E402

HUB = "https://www.trane.com/commercial/north-america/us/en/markets/data-centers/reference-design.html"
TRANE = "sha256:2cf99cc077dee543a4627112c09845bf34a081e793e3ce9d35445478841ae3ab"
ORIGINAL = "sha256:1718b02da4c5036edfdcd66397ed7c83896d73bb1645453dc46bcb1481ff81a4"
MORE = "sha256:78695ee1304826f19018706d8a74d2f42cc573d189d7731040c01692c621521d"
PROTOCOL = "sha256:23cacb05ec3648717951216775f26d2624befd2a3be4a29781aa0804b338cbbe"
STAGES = ("dev", "first", "second")
HOSTS = {
  "www.trane.com",
  "download.se.com",
  "www.vertiv.com",
  "digitalpower.huawei.com",
  "chilldyne.com",
  "claros.tech",
}


def declared(home):
  paths = [
    HERE / "protocol.md",
    HERE / "additional.tsv",
    home / "trane.html",
    LAB / "evidence/transfer-18/acquisition.json",
  ]
  check([file_sha(f) for f in paths] == [PROTOCOL, MORE, TRANE, ORIGINAL], "Different exploration frame")
  sources = {}
  origins = {}

  def add(label, group, phase, url, known=None, local=None, old=False):
    uid = "U" + digest(label.encode())[7:27].upper()
    check(uid not in sources and phase in STAGES, "Repeated identity")
    if not old:
      target = urlsplit(url)
      check(target.scheme == "https" and target.netloc in HOSTS and not target.fragment, "Unregistered host")
    sources[uid] = dict(label=label, publication=group, phase=phase, url=url, archive=known, local=local, old=old)

  for directory in [LAB, LAB / "replication", LAB / "facilities"]:
    archive = directory / "sources.json"
    ledger = directory / "pages.sha256"
    for f in [archive, ledger]:
      origins[str(f.relative_to(LAB))] = file_sha(f)
    stored = {Path(p).stem: "sha256:" + h for line in ledger.read_text().splitlines() for h, p in [line.split()]}
    for source in read(archive)["subjects"]:
      k = source["id"]
      if not k.startswith(("R", "H", "P")) or source["source"] != "pdf":
        continue
      group = (
        source["label"]
        .lower()
        .replace("schneider electric ", "schneider-")
        .replace("vertiv 360ai rd", "vertiv-")
        .replace("vertiv 360ai ", "vertiv-")
      )
      add(k, group, "dev", source["locator"], stored.get(k), "intake7/seen/documents/" + k + ".raw", True)
  for k, r in read(paths[3])["records"].items():
    if r["medium"] == "pdf":
      add(k, "schneider-" + r["product"].lower(), "dev", r["url"], r["seal"], "mixed18/additional/" + r["path"], True)
  check(
    len(sources) == 46 and sum(r["archive"] is not None for r in sources.values()) == 44, "Incomplete historical set"
  )
  content = bs4.BeautifulSoup(paths[2].read_bytes(), "lxml")
  urls = {urljoin(HUB, a["href"]) for a in content.select("a[href]")}
  documents = sorted(u for u in urls if urlsplit(u).path.lower().endswith(".pdf"))
  kits = sorted(u for u in urls if u.startswith("https://acc.autodesk.com/docs/share/projects/"))
  check(len(documents) == 7 and len(kits) == 4, "Changed plant catalog")
  for url in documents:
    add("catalogue/" + url, "trane-" + Path(urlsplit(url).path).stem, "dev", url)
  with paths[1].open() as f:
    for r in csv.DictReader(f, delimiter="\t"):
      add("selection/" + r["url"], r["publication"].lower().split("dsr")[0], r["phase"], r["url"])
  seen = {}
  for row in sources.values():
    check(seen.setdefault(row["publication"], row["phase"]) == row["phase"], "Publication leakage")
  return dict(
    format="texsys.plant.links/1",
    index=TRANE,
    hub=HUB,
    listed=MORE,
    protocol=PROTOCOL,
    previous=ORIGINAL,
    catalogues=origins,
    kit_ids=[digest(u.encode()) for u in kits],
    programs={
      p.name: file_sha(p) for p in [Path(__file__), Path(fetch.__file__), Path(sys.modules["register_links"].__file__)]
    },
    sources=sources,
  )


def collect(home, pin, workers):
  manifest = declared(home)
  path = home / "registered.json"
  check(file_sha(path) == pin and read(path) == manifest, "Different materials")
  raw = home / "media"
  raw.mkdir(exist_ok=True)

  def one(key):
    src = manifest["sources"][key]
    meta = raw / (key + ".json")
    doc = raw / (key + ".pdf")
    t = monotonic()
    if meta.exists():
      entry = read(meta)
      check(
        entry["source"] == pin
        and entry["id"] == key
        and ((file_sha(doc) if doc.exists() else None) == entry["digest"]),
        "Previous source changed",
      )
      return entry
    events = []
    with TemporaryDirectory(dir=raw) as d:
      tmp = Path(d) / "original"
      if src["old"]:
        if src["archive"]:
          f = home.parent / src["local"]
          check(file_sha(f) == src["archive"], "Historical packet changed")
          tmp.write_bytes(f.read_bytes())
          status = "acquired"
        else:
          status = "prior_unavailable"
      else:
        status, events = fetch.static(src["url"], tmp, 48 * 1024**2, b"%PDF-")
      if status == "acquired":
        check(tmp.read_bytes()[:64].lstrip().startswith(b"%PDF-"), "Unexpected type")
        check(not doc.exists() or file_sha(tmp) == file_sha(doc), "Refusing to replace original")
        if not doc.exists():
          tmp.rename(doc)
      out = dict(
        id=key,
        source=pin,
        status=status,
        requests=events,
        digest=file_sha(doc) if status == "acquired" else None,
        length=doc.stat().st_size if status == "acquired" else 0,
        seconds=monotonic() - t,
        utc=datetime.now(timezone.utc).isoformat(),
      )
      sign(meta, out)
    print(key, status, flush=True)
    return out

  with ThreadPoolExecutor(workers) as jobs:
    received = list(jobs.map(one, sorted(manifest["sources"])))

  def rank(r):
    return (
      STAGES.index(manifest["sources"][r["id"]]["phase"]),
      not manifest["sources"][r["id"]]["old"],
      r["id"],
    )

  records = {}
  handles = {}
  for r in sorted(received, key=rank):
    key = r["id"]
    first = handles.setdefault(r["digest"], key) if r["digest"] else None
    records[key] = dict(r, canonical=first)
  receipt = dict(
    format="texsys.plant.received/1", origin=pin, delivery=records, counts=dict(Counter(r["status"] for r in received))
  )
  print(receipt["counts"], sign(home / "received.json", receipt), flush=True)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--get")
  p.add_argument("--workers", type=int, default=6)
  args = p.parse_args()
  w = args.home.resolve()
  if args.get:
    collect(w, args.get, args.workers)
  else:
    r = declared(w)
    print(len(r["sources"]), sign(w / "registered.json", r))


if __name__ == "__main__":
  main()
