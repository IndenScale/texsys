"""Discover facility fact sheets only through explicitly published HTML links in a frozen official sitemap."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urljoin, urlsplit
from datetime import datetime, timezone
import sys
import re

from defusedxml.ElementTree import parse
import bs4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from site_sources import check, sign, file_sha, read, earlier, digest  # noqa:E402

SITE = "https://www.nttdata.com"
ROOT = "https://www.nttdata.com/en-us/services/global-data-centers/global-locations/"
ORIGINAL = "sha256:a69b33db38cc0a4289dfc95f48f9bc30bc49a0b24ac24f96b0953dd5c76fd63f"
HASHES = {
  "sitemap.xml": "sha256:bbf7a55bbd16af397a6f946ba733e38a6373e93ea7170eb3f3985f8110d7b589",
  "en-us.xml": "sha256:77c99c0e722b776dab69c521383377d3441c01dbeba525de6bf6e9e6a4181a8a",
}
SHEET = re.compile(r"(?:fact|data|specification|spec|site)\s*(?:sheets?|brochures?)|brochure", re.I)


def code(url):
  return "S" + digest(url.encode())[7:31].upper()


def directory(w):
  check(
    file_sha(w / "delivery.json") == ORIGINAL and all(file_sha(w / f) == v for f, v in HASHES.items()),
    "Directory snapshot drift",
  )
  check(
    SITE + "/en-us/sitemap.xml" in {x.text for x in parse(w / "sitemap.xml").findall("{*}sitemap/{*}loc")},
    "Missing regional authority",
  )
  found = {}
  for node in parse(w / "en-us.xml").findall("{*}url/{*}loc"):
    url = node.text
    if not url.startswith(ROOT):
      continue
    trail = url[len(ROOT) :]
    if not re.fullmatch(r"(?:americas|asia-pacific|emea|india)(?:/[a-z0-9-]+)+", trail) or trail.endswith(
      "-data-centers"
    ):
      continue
    check(code(url) not in found, "Repeated page")
    found[code(url)] = dict(url=url, area=trail.partition("/")[0])
  check(len(found) == 71, "Unexpected site population")
  return dict(
    format="texsys.directory/1",
    previous=ORIGINAL,
    source=[SITE + "/sitemap.xml", SITE + "/en-us/sitemap.xml"],
    snapshots=HASHES,
    pages=found,
    program=file_sha(Path(__file__)),
    fetch=file_sha(Path(earlier.fetch.__file__)),
    protocol=file_sha(HERE / "recovery.md"),
  )


def links(path, url):
  doc = bs4.BeautifulSoup(path.read_bytes(), "lxml")
  result = {}
  excluded = Counter()
  for node in doc.select("a[href]"):
    text = " ".join(node.stripped_strings)
    if not SHEET.search(text):
      continue
    target = urljoin(url, node["href"])
    key = urlsplit(target)
    if (
      key.scheme != "https"
      or key.netloc != "dam.nttdata.com"
      or key.fragment
      or not re.fullmatch(r"/api/public/content/[a-zA-Z0-9_.-]+", key.path)
      or (key.query and not re.fullmatch(r"v=[a-zA-Z0-9_-]+", key.query))
    ):
      excluded["non_public_media_pattern"] += 1
      continue
    result[target] = digest(text.encode())
  return dict(links=result, excluded=dict(excluded))


def open_url(root, url, group):
  folder = root / group
  folder.mkdir(exist_ok=True, parents=True)
  key = code(url)
  record = folder / (key + ".json")
  html = group == "landing"
  data = folder / (key + (".html" if html else ".pdf"))
  if record.exists():
    entry = read(record)
    check(entry["url"] == url and (file_sha(data) if data.exists() else None) == entry["sha"], "Changed source data")
    if html and entry["sha"]:
      check(entry["documents"] == links(data, url), "Different discovery")
    return entry
  t = monotonic()
  with TemporaryDirectory(dir=folder) as tmp:
    path = Path(tmp) / "raw"
    state, actions = earlier.fetch.static(url, path, (8 if html else 48) * 1024**2, b"<" if html else b"%PDF-")
    if state == "acquired":
      check(not data.exists(), "Overwriting a public item")
      path.rename(data)
    result = dict(
      url=url,
      status=state,
      requests=actions,
      sha=file_sha(data) if data.exists() else None,
      size=data.stat().st_size if data.exists() else 0,
      seconds=round(monotonic() - t, 5),
      utc=datetime.now(timezone.utc).isoformat(),
    )
    if html and data.exists():
      result["documents"] = links(data, url)
    sign(record, result)
  return result


def run(w, pin):
  root = w / "directory"
  reg = directory(w)
  check(file_sha(root / "selection.json") == pin and reg == read(root / "selection.json"), "Stale pages")
  discovered = defaultdict(list)
  pages = {}
  files = {}
  with ThreadPoolExecutor(3) as pool:
    for r in pool.map(lambda x: open_url(root, x, "landing"), sorted(v["url"] for v in reg["pages"].values())):
      s = code(r["url"])
      pages[s] = r
      for u in r.get("documents", {}).get("links", {}):
        discovered[u].append(s)
      if len(pages) % 10 == 0:
        print("landing", len(pages), len(discovered), flush=True)
  links = {code(k): dict(url=k, pages=sorted(v)) for k, v in discovered.items()}
  entry = dict(selection=pin, pages=pages, documents=links)
  start = sign(root / "links.json", entry)
  print("discovered", len(links), start, flush=True)
  with ThreadPoolExecutor(3) as pool:
    for r in pool.map(lambda x: open_url(root, x, "pdf"), sorted(discovered)):
      files[code(r["url"])] = r
      if len(files) % 10 == 0:
        print("pdf", len(files), flush=True)
  check(files.keys() == links.keys() and pages.keys() == reg["pages"].keys(), "Missing receipt")
  report = dict(format="texsys.directory.arrivals/1", selection=pin, discovery=start, records=files)
  print(dict(Counter(r["status"] for r in files.values())), sign(root / "files.json", report), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--download")
  a = p.parse_args()
  w = a.home.resolve()
  if not a.download:
    print(sign(w / "directory/selection.json", directory(w)))
  else:
    run(w, a.download)
