"""Post-opening ablation of strictly empty hidden elements. No task admission, no rewriting the study."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from followup import ENGINE, raw, check, write, seal, load, scoped, fingerprint  # noqa:E402

FIRST = "sha256:f26a0edd46835479df3d2db14d00cf66f5b2646029d8f0ee66700c7aa517200e"


def test(home):
  snap = home / "originals/reserve"
  data = load(home / "measure-reserve.json")
  check(
    fingerprint(raw.freeze(scoped)) == ENGINE and load(home / "first/receipt.json")["content"] == FIRST, "Changed study"
  )
  docs = load(home / "downloads.json")["files"]
  results = {}
  for key, row in data["records"].items():
    if row["reasons"] != ["hidden_record"]:
      continue
    original = snap / key
    files = sorted(original.iterdir())
    check(all(docs[key][p.name]["sha"] == seal(p) for p in files), "Input drift")
    tree = BeautifulSoup((original / "landing.html").read_bytes(), "lxml")
    empty = 0
    for item in tree.main.select("del,s,strike,template,[hidden],[aria-hidden=true]"):
      if item.parent and not item.get_text(strip=True):
        empty += 1
        item.decompose()
    pdf = [(seal(p), p.read_bytes()) for p in files if p.suffix == ".pdf"]
    try:
      scoped.scoped_inventory.authority(tree.encode(), pdf)
      outcome = "projection_only"
    except scoped.Outside as exc:
      outcome = str(exc)
    results[key] = dict(empty=empty, projection=outcome, derived=scoped.lib.digest(tree.encode()))
  counts = Counter(r["projection"] for r in results.values())
  dest = home / "presentation.json"
  record = dict(
    format="texsys.registry.diagnosis/1",
    driver=ENGINE,
    analysis=seal(Path(__file__)),
    before=FIRST,
    source=seal(home / "measure-reserve.json"),
    results=results,
    counts=counts,
    admission=None,
  )
  if dest.exists():
    check(load(dest) == record, "Different ablation")
  else:
    write(dest, record)
  print(seal(dest), counts)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  test(p.parse_args().home.resolve())
