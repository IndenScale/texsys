"""Snapshot explicitly selected HTTPS materials before any compiler sees them. Preserve retrieval failures."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/environment_factory"))
from intake import file_sha, write  # noqa: E402


def fetch(root, source):
  kind = source["source"]
  label = source["id"]
  if kind not in {"html", "pdf"} or not re.fullmatch(r"[A-Z]\d{2,6}", label):
    raise ValueError("Page ID required.")
  name = "pages/" + label + "." + kind
  url = source["locator"]
  if not url.startswith("https://"):
    raise ValueError(url)
  location = root / name
  row = dict(id=label, origin=url, utc=datetime.now(timezone.utc).isoformat(), name=name)
  if location.exists():
    return dict(row, status="cached", digest=file_sha(location), bytes=location.stat().st_size)
  start = perf_counter()
  with TemporaryDirectory(dir=root) as stage:
    new = Path(stage) / "source"
    res = subprocess.run(
      [
        "curl",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "-fsSL",
        "--max-time",
        "55",
        "--connect-timeout",
        "12",
        "--max-filesize",
        "100000000",
        "--retry",
        "1",
        "--retry-max-time",
        "80",
        "-w",
        "%{response_code} %{content_type}",
        "-o",
        str(new),
        url,
      ],
      capture_output=True,
      timeout=160,
    )
    row.update(
      seconds=round(perf_counter() - start, 3), curl=res.returncode, http=res.stdout.decode(errors="replace")[:100]
    )
    if res.returncode or not new.exists() or new.stat().st_size < 200:
      return dict(row, status="unavailable")
    with new.open("rb") as fp:
      head = fp.read(2048)
    if (kind == "pdf" and not head.startswith(b"%PDF-")) or (
      kind == "html" and re.search(b"<!doctype html|<html|<table\\b|<article\\b", head, re.I) is None
    ):
      return dict(row, status="wrong_type")
    with location.open("xb") as fp:
      fp.write(new.read_bytes())
    return dict(row, status="fetched", digest=file_sha(location), bytes=location.stat().st_size)


def collect(root, study, output):
  items = json.loads((study / "sources.json").read_bytes())["subjects"]
  items = [x for x in items if x["source"] in {"html", "pdf"}]
  if len({x["id"] for x in items}) != len(items) or not items:
    raise ValueError("Duplicate or empty retrieval.")
  output.mkdir(parents=True, exist_ok=False)
  (root / "pages").mkdir(parents=True, exist_ok=True)
  with ThreadPoolExecutor(max_workers=4) as pool:
    rows = list(pool.map(lambda x: fetch(root, x), items))
  write(output / "retrieval.json", dict(manifest=file_sha(study / "sources.json"), rows=rows))
  unavailable = [v["id"] for v in rows if "digest" not in v]
  with (output / "pages.sha256").open("x") as f:
    for item in rows:
      if "digest" in item:
        print(item["digest"].split(":")[1], item["name"], sep="  ", file=f)
  print(len(rows), "requested, unavailable", unavailable)
  return int(bool(unavailable))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("study", type=Path)
  p.add_argument("output", type=Path)
  a = p.parse_args()
  raise SystemExit(collect(a.corpus, a.study, a.output))
