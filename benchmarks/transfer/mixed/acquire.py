"""Fixed catalog + snapshots. No field extraction and no replacement on failed acquisition."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path.insert(0, str(LAB / "intake"))
import panel  # noqa: E402
from intake import file_sha, read_study, write  # noqa: E402

PIN = dict(
  se="sha256:71c02e5d724dc2ab54b23f5fd5ba421d3f8ea2aeffd05067aff04ec5ea146850",
  ml="sha256:b6bfc2affb6d243c59b5e9fc5c94bb0e54516a91000f218db65b01704a054a30",
)
VERSION = "d7e703fccc1c86e70cb31bac108f99072e34dba0"
REPO = "mlcommons/training_results_v5.0"


def plan(out):
  paths = {"se": out / "catalog/se.html", "ml": out / "catalog/ml.json"}
  if {k: file_sha(p) for k, p in paths.items()} != PIN:
    raise ValueError("Wrong catalog version")
  index = BeautifulSoup(paths["se"].read_bytes(), "lxml")
  refs = sorted(
    {
      (x.get_text(" ", strip=True), x["href"])
      for x in index.select("a[href]")
      if re.fullmatch(r"(?:Controls )?Reference Design \d+", x.get_text(" ", strip=True))
    }
  )
  previous = {
    i["label"].split()[-1]
    for sub in panel.SOURCES
    for i in read_study(LAB / sub)[0].values()
    if i["label"].startswith("Schneider Electric RD")
  }
  pages = list(csv.DictReader((HERE / "additional.tsv").read_text("utf8").splitlines(), delimiter="\t"))
  if len(refs) != 12 or len(pages) != 14 or len({d["url"] for d in pages}) != len(pages):
    raise ValueError("Wrong selection")
  jobs = {}
  for i, (title, url) in enumerate(refs, 1):
    ident = ("C" if title.startswith("Controls ") else "") + "RD" + title.split()[-1]
    jobs[f"V{i:02}"] = dict(title=title, url=url, medium="pdf", product=ident, seen=ident in previous)
  for i, d in enumerate(pages, 1):
    jobs[f"N{i:02}"] = dict(d, medium="page", product=d["title"], seen=False)
  return jobs


def direct(dest, key, job):
  url = job["url"]
  sites = {"pdf": {"download.se.com"}, "page": {"fgw.beijing.gov.cn", "fgw.gz.gov.cn"}}
  x = urlsplit(url)
  if x.scheme != "https" or x.netloc not in sites[job["medium"]]:
    raise ValueError("Unexpected URL")
  p = dest / (key + ".response")
  t = perf_counter()
  proc = subprocess.run(
    [
      "curl",
      "--disable",
      "--proto",
      "=https",
      "--proto-redir",
      "=https",
      "--max-redirs",
      "6",
      "--connect-timeout",
      "10",
      "--max-time",
      "50",
      "--max-filesize",
      "67108864",
      "-LsS",
      "-w",
      "%{http_code}",
      "-o",
      str(p),
      url,
    ],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    timeout=65,
  )
  status = proc.stdout.decode().strip()
  raw = p.read_bytes() if p.is_file() else b""
  available = proc.returncode == 0 and status == "200"
  valid = available and (
    raw.startswith(b"%PDF-")
    if job["medium"] == "pdf"
    else any(job["title"] in raw.decode(k, errors="replace") for k in ["utf8", "gb18030"])
  )
  return dict(
    returncode=proc.returncode,
    http=status,
    seconds=round(perf_counter() - t, 4),
    bytes=len(raw),
    seal=file_sha(p) if p.is_file() else None,
    valid=bool(valid),
  )


def fetch(dest, cache):
  jobs = plan(dest)
  folder = dest / "additional"
  folder.mkdir()
  write(folder / "plan.json", jobs)

  def get(pair):
    key, job = pair
    result = direct(folder, key, job)
    data = dict(job, direct=result, path=None, seal=None)
    if job["medium"] == "pdf":
      if result["valid"]:
        data.update(path=key + ".response", seal=result["seal"])
    else:
      snapshot = cache / (key[1:] + ".source")
      if snapshot.is_file():
        source = json.loads(snapshot.read_bytes())
        if source["medium"] != "indexed-public-page" or source["source"] != job["url"]:
          raise ValueError("Foreign snapshot")
        lines = source["lines"]
        text = "\n".join(line for _, line in lines) + "\n"
        complete = (
          [x for x, _ in lines] == list(range(source["expected"]))
          and job["title"] in text
          and "节能" in text
          and "\0" not in text
        )
        data.update(archive=file_sha(snapshot), lines=len(lines), expected=source["expected"])
        if complete:
          f = folder / (key + ".raw")
          with f.open("xb") as stream:
            stream.write(text.encode())
          data.update(path=f.name, seal=file_sha(f))
    data["status"] = "received" if data["path"] else "unavailable"
    return key, data

  with ThreadPoolExecutor(4) as pool:
    results = dict(pool.map(get, jobs.items()))
  record = dict(
    format="texsys.portfolio.sources/1",
    selection=file_sha(folder / "plan.json"),
    catalog=PIN,
    method=file_sha(HERE / "acquire.py"),
    protocol=file_sha(HERE / "protocol.md"),
    inventory=file_sha(HERE / "additional.tsv"),
    records=results,
  )
  write(folder / "receipts.json", record)
  print(
    dict(Counter((d["medium"], d["direct"]["http"], d["direct"]["valid"], d["status"]) for d in results.values())),
    file_sha(folder / "receipts.json"),
  )


def training(dest):
  archive = panel.tracked(dest / "training", REPO, VERSION, lambda p: re.fullmatch(r"[^/]+/systems/[^/]+\.json", p))
  index = dest / "catalog/ml.json"
  if not index.is_file():
    panel.write(index, dict(revision=VERSION, tree=archive))
  if file_sha(index) != PIN["ml"] or json.loads(index.read_bytes()) != dict(revision=VERSION, tree=archive):
    raise ValueError("Unexpected training archive")
  return archive


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("dest", type=Path)
  p.add_argument("cache", type=Path)
  a = p.parse_args()
  training(a.dest)
  fetch(a.dest, a.cache)
