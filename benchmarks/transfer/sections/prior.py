"""Capture both full cold baselines without disclosing the held-out outcomes during development."""

from __future__ import annotations
from pathlib import Path
from argparse import ArgumentParser
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "standby"))
from run_study import service, check, load, seal, write, lots, ENGINE  # noqa:E402

REGISTER = "sha256:6cd6e0c38a4e2d2f61865164d7d7ef2948ab3899121f4e8058f508592f3bfbf2"


def labels(home, fold, downloads):
  check(seal(home / "pool.json") == REGISTER and seal(home / "downloads.json") == downloads, "Unregistered sample")
  index = load(home / "pool.json")
  check(
    seal(HERE / "protocol.md") == index["protocol"]
    and seal(HERE / "screen.py") == index["script"]
    and seal(HERE.parent / "standby/registry.py") == index["collector"],
    "Changed selection process",
  )
  received = load(home / "downloads.json")
  check(received["sample"] == REGISTER, "Unregistered acquisition")
  registered = {e["id"]: e["registry"] for e in index["rows"] if e["partition"] == fold}
  check({p.name for p in (home / "originals" / fold).iterdir()} == set(registered), "Incomplete delivery")
  intake = lots.matched_source(registered, received["files"], lots.partition.inventory(home / "originals" / fold))
  return registered, intake


def replay(home, fold, downloads):
  registered, intake = labels(home, fold, downloads)
  name = "legacy-" + fold
  response = service.lots.build(service, home / "originals" / fold, home / name, engine=ENGINE)
  other = home / ("baseline-" + fold + ".json")
  write(other, dict(registered=registered, facilities=[]))
  try:
    report = lots.measured(service, home, fold, [name, response["content"]], registered, set(), growth=False)
  finally:
    other.unlink()
  check(report["acquisition"] == intake, "Input drift")
  row = dict(
    format="texsys.registry.before/1",
    registered=registered,
    facilities=sorted(k for k, v in report["records"].items() if v["work"]),
    engine=ENGINE,
    intake=downloads,
    registry=REGISTER,
    program=seal(Path(__file__)),
    measures=report,
  )
  write(other, row)
  print(fold, seal(other), flush=True)
  if fold == "dev":
    print(report["counts"], report["blockers"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("downloads")
  p.add_argument("fold", choices=("dev", "reserve"))
  a = p.parse_args()
  replay(a.home.resolve(), a.fold, a.downloads)
