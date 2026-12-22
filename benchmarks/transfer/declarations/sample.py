"""Small fixed sample of public records. No deployment targets, interactive sessions or model runs."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from pathlib import Path
import sys
from time import perf_counter
from urllib.parse import urlsplit
import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/environment_factory"))
from intake import file_sha, write, digest  # noqa: E402

PUBLISHERS = {"fgw.beijing.gov.cn": 5, "fgw.gz.gov.cn": 2}


def selected():
  records = list(DictReader((HERE / "public.tsv").read_text().splitlines(), delimiter="\t"))
  groups = defaultdict(set)
  rows = {}
  for item in records:
    host = urlsplit(item["url"]).hostname
    if host not in PUBLISHERS or urlsplit(item["url"]).scheme != "https":
      raise ValueError("Unknown input")
    groups[host].add(item["project"])
  for provider, amount in PUBLISHERS.items():
    sites = sorted(groups[provider], key=lambda v: digest(("texsys-declarations-09/" + v).encode()))
    for item in records:
      if urlsplit(item["url"]).hostname == provider:
        label = "dev" if sites.index(item["project"]) < amount else "reserve"
        rows["P" + item["id"]] = dict(item, split=label, publisher=provider)
  if len(rows) != len(records) or sum(map(len, groups.values())) != 20:
    raise ValueError("Unexpected panel")
  return rows


def read(url):
  with httpx.Client(follow_redirects=False, timeout=30.0, headers={"Accept": "text/html, application/xhtml+xml"}) as c:
    with c.stream("GET", url) as response:
      if response.status_code != 200:
        return None, "http_" + str(response.status_code)
      src = bytearray()
      for chunk in response.iter_bytes():
        src.extend(chunk)
        if len(src) > 4 * 1024**2:
          return None, "oversize"
      if not src:
        return None, "empty"
      return bytes(src), "received"


def take(folder, k, r):
  start = perf_counter()
  try:
    body, reason = read(r["url"])
  except httpx.HTTPError as exc:
    body, reason = None, type(exc).__name__
  ms = round((perf_counter() - start) * 1e3, 4)
  info = {}
  if body:
    f = r["split"] + "/" + k + ".raw"
    dest = folder / f
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as saved:
      saved.write(body)
    info = dict(path=f, bytes=len(body), digest=file_sha(dest))
  return k, dict(r, acquisition=reason, **info), ms


def main(folder):
  items = selected()
  folder.mkdir(parents=True, exist_ok=False)
  write(
    folder / "selection.json",
    dict(
      program=file_sha(HERE / "sample.py"),
      protocol=file_sha(HERE / "protocol.md"),
      inventory=file_sha(HERE / "public.tsv"),
      records=items,
    ),
  )

  def group(host):
    return [take(folder, k, r) for k, r in items.items() if r["publisher"] == host]

  with ThreadPoolExecutor(max_workers=2) as pool:
    captured = [t for block in pool.map(group, PUBLISHERS) for t in block]
  write(
    folder / "snapshot.json",
    dict(
      format="texsys.declarations.registry/1",
      selection=file_sha(folder / "selection.json"),
      records={k: r for k, r, ms in captured},
    ),
  )
  write(folder / "timings.json", {k: ms for k, r, ms in captured})
  print(file_sha(folder / "selection.json"), file_sha(folder / "snapshot.json"))
  print(dict(Counter((r["split"], r["acquisition"]) for k, r, ms in captured)))
  print("dev", [(k, r["acquisition"], r.get("bytes")) for k, r, ms in captured if r["split"] == "dev"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("out", type=Path)
  x = p.parse_args()
  main(x.out.resolve())
