"""A re-acquisition of all pre-exposed notices. Separate from both panels, no replacement of old sources."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from acquire import direct, file_sha, write  # noqa:E402


def main(out):
  original = HERE.parent / "declarations/public.tsv"
  known = list(csv.DictReader(original.read_text("utf8").splitlines(), delimiter="\t"))
  out.mkdir()
  jobs = {f"P{d['id']}": dict(d, medium="page") for d in known}

  def one(key):
    return key, dict(jobs[key], **direct(out, key, jobs[key]))

  with ThreadPoolExecutor(4) as workers:
    rows = dict(workers.map(one, jobs))
  write(
    out / "receipt.json",
    dict(
      program=file_sha(Path(__file__)),
      downloader=file_sha(HERE / "acquire.py"),
      inventory=file_sha(original),
      receipts=rows,
    ),
  )
  print(file_sha(out / "receipt.json"), Counter((r["http"], r["valid"]) for r in rows.values()))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("out", type=Path)
  main(cli.parse_args().out.resolve())
