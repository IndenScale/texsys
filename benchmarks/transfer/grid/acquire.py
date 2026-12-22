"""Materialize the physical subset of a published research archive. No live infrastructure access."""

from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
sys.path[:0] = [str(STUDY / "intake")]
from panel import tracked, file_sha, write, digest  # noqa: E402

REPO = "grid5000/reference-repository"
REVISION = "9ebe1b1e12d4496acf54e276f6885445a57f8c04"
FILES = re.compile(r"data/grid5000/sites/([\w-]+)/(clusters/[\w-]+/nodes|pdus)/[\w.-]+\.json")


def main(work):
  repo = work / "refs"
  entries = tracked(repo, REPO, REVISION, FILES.fullmatch)
  sites = sorted({FILES.fullmatch(k)[1] for k in entries if "/nodes/" in k})
  if len(sites) != 11:
    raise ValueError("Changed inventory")
  batch = {}
  for split, site_list in [("dev", sites[:3]), ("reserve", sites[3:])]:
    records = {}
    kinds = Counter()
    for k in sorted(entries):
      m = FILES.fullmatch(k)
      if m[1] not in site_list:
        continue
      name = "pdu" if "/pdus/" in k else "node"
      target = digest(k.encode())[7:] + ".data"
      records[target] = dict(file=k, git=entries[k], digest=file_sha(repo / k), kind=name, site=sites.index(m[1]))
      kinds[name] += 1
    batch[split] = dict(sites=site_list, records=records, counts=dict(kinds))
    print(split, len(site_list), kinds)
  write(
    work / "batch.json",
    dict(
      format="texsys.inventory.source/1",
      repository=REPO,
      revision=REVISION,
      protocol=file_sha(HERE / "protocol.md"),
      collector=file_sha(HERE / "acquire.py"),
      library=file_sha(STUDY / "intake/panel.py"),
      batches=batch,
    ),
  )
  print(file_sha(work / "batch.json"))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  main(p.parse_args().work.resolve())
