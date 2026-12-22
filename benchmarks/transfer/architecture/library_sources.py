"""Archive public architecture indexes, whole books and opening-chapter links. Never execute a fetched page."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit, urljoin, urldefrag
import re
import sys
import subprocess

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT / "tools/environment_factory/portfolio")]
from runtime import freeze, check, fingerprint, file_sha, write, load  # noqa:E402

HOST = "https://docs.nvidia.com/"
SECTIONS = ["dgx-superpod/", "dgx-basepod/"]
FACILITY = "dsx/facilities-infra/reference-design-overview/"
SELECTION = re.compile(
  "reference-architecture|design-guide|data-center-best-practices|dgx-spod-[a-z0-9-]+-ra[.]pdf", re.I
)
ENTRY = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
SPLITS = ("dev", "first", "second")


def save(target, data):
  if target.exists():
    check(load(target, max_bytes=128 << 20) == data, "Different prior receipt")
  else:
    write(target, data)
  return file_sha(target)


def identifier(url):
  return "A" + fingerprint(url)[7:27]


def web(url):
  u = urlsplit(url)
  return (
    u.netloc == "docs.nvidia.com"
    and u.scheme == "https"
    and not u.query
    and not u.fragment
    and re.fullmatch(r"/[a-zA-Z0-9_./+-]+", u.path)
    and ".." not in u.path
    and len(url) < 512
  )


def links(url, file):
  doc = BeautifulSoup(file.read_bytes(), "lxml")
  results = {}
  for a in doc.select("a[href]"):
    u = urldefrag(urljoin(url, a["href"]))[0]
    if web(u):
      results.setdefault(u, []).append(a.get_text(" ", strip=True))
  return results


def fetch(target, url):
  check(web(url), "Unknown host")
  target.parent.mkdir(parents=True, exist_ok=True)
  note = target.parent.parent.parent / "events" / (identifier(url) + ".json")
  # An existing object is read only after consulting the acquisition log.
  if note.exists():
    obj = load(note)
    check(
      obj["url"] == url and (file_sha(target) == obj["seal"] if "seal" in obj else not target.exists()),
      "Stale response",
    )
    return obj
  check(not target.exists(), "Untracked response")
  start = perf_counter()
  log = []
  result = dict(url=url, history=log)
  for i in range(2):
    res = subprocess.run(
      [
        "curl",
        "--silent",
        "--show-error",
        "--compressed",
        "--proto",
        "=https",
        "--connect-timeout",
        "10",
        "--max-time",
        "70",
        "--max-filesize",
        "50331648",
        "-w",
        "%{http_code}",
        url,
      ],
      capture_output=True,
    )
    data, status = res.stdout[:-3], res.stdout[-3:].decode("ascii", "ignore")
    pdf = data.startswith(b"%PDF-")
    html = b"<html" in data[:4096].lower()
    good = pdf if url.lower().endswith(".pdf") else html
    log.append(dict(status=status, exit=res.returncode, bytes=len(data), recognized=good))
    if not res.returncode and status == "200" and good:
      with target.open("xb") as fp:
        fp.write(data)
      result.update(seal=file_sha(target), bytes=len(data), kind="pdf" if pdf else "html", name=target.name)
      break
    if status in ("403", "404", "401"):
      break
  result["seconds"] = round(perf_counter() - start, 6)
  save(note, result)
  return result


def split(url):
  u = url.casefold()
  if "rubin" in u:
    return "second"
  if any(variant in u for variant in ("gb200", "gb300", "b300")):
    return "first"
  return "dev"


def plan(home):
  refs = {}
  pages = {}
  for section in SECTIONS:
    url = HOST + section
    dst = home / "index" / "main" / (identifier(url) + ".html")
    response = pages[section] = fetch(dst, url)
    check("seal" in response, "Catalog unavailable")
    for ref, names in links(url, dst).items():
      if SELECTION.search(urlsplit(ref).path):
        refs.setdefault(ref, {})[section] = names
  refs[HOST + FACILITY] = {"facility": ["DSX Facilities Infrastructure Reference Design Overview"]}
  records = {identifier(url): dict(url=url, split=split(url), anchors=where) for url, where in sorted(refs.items())}
  check(len(refs) == len(records) and set(d["split"] for d in records.values()) == set(SPLITS), "Incomplete inventory")
  doc = dict(
    format="texsys.architecture.intake/1",
    catalogs=pages,
    method=file_sha(Path(__file__)),
    entry=ENTRY,
    protocol=file_sha(HERE / "protocol.md"),
    books=records,
  )
  print(save(home / "enrolled.json", doc), Counter(m["split"] for m in records.values()), flush=True)
  return doc


def one(home, name, desc):
  folder = home / "books" / name
  address = desc["url"]

  def get(u):
    return fetch(folder / (identifier(u) + (".pdf" if u.endswith(".pdf") else ".html")), u)

  main = get(address)
  roster = {address: main}
  if main.get("kind") == "html" and address != HOST + FACILITY:
    base = address.rsplit("/", 1)[0] + "/"
    pages = links(address, folder / main["name"])
    allowed = [
      url
      for url in sorted(pages)
      if url.startswith(base)
      and re.fullmatch(r"[A-Za-z0-9_.+-]+[.]html", url[len(base) :])
      and not url.endswith(("/search.html", "/genindex.html", "/py-modindex.html"))
    ]
    check(len(allowed) <= 96, "Unbounded book")
    for target in allowed:
      if target != address:
        roster[target] = get(target)
  n = sum("seal" in v for v in roster.values())
  check(n == len(list(folder.iterdir())), "Book membership changed")
  print(name, desc["split"], n, len(roster), flush=True)
  return dict(root=address, split=desc["split"], available=n, total=len(roster), files=roster)


def archive(home, stamp):
  check(stamp and file_sha(home / "enrolled.json") == stamp, "Expected an enrolled cohort")
  doc = plan(home)

  def collect(k):
    return k, one(home, k, doc["books"][k])

  with ThreadPoolExecutor(3) as pool:
    records = dict(pool.map(collect, doc["books"]))
  layers = {}
  for name, book in records.items():
    for reference, item in book["files"].items():
      if "seal" in item:
        layers.setdefault(item["seal"], set()).add(book["split"])
  reuse = sorted(d for d, usage in layers.items() if len(usage) > 1)
  output = dict(format="texsys.architecture.sources/1", enrollment=stamp, books=records, repeated=reuse)
  print(save(home / "library.json", output), len(layers), len(reuse), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("action", choices=("plan", "fetch"))
  parser.add_argument("--pin")
  args = parser.parse_args()
  root = args.home.resolve()
  check(fingerprint(freeze()) == ENTRY, "Original compiler changed")
  if args.action == "plan":
    plan(root)
  else:
    archive(root, args.pin)
