"""Apply the unchanged previous incremental measurement to all six unsuccessful recording groups."""

from argparse import ArgumentParser
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recordings"))
import growth  # noqa: E402
from growth import bank, local, MACHINE, check  # noqa: E402

FIRST = "sha256:57dd20e90426baebeebbcd1ad5fbfa7ab5a8c172d10b1b38f3cedef88de14ea0"

if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  a = p.parse_args()
  folder = a.home.resolve()
  target = folder / "meter-growth.json"
  base = folder.parent / "signals13"
  src = base / "originals/reserve"
  rows = [(x.name, [x.name]) for x in sorted(src.iterdir())]
  check(len(rows) == 6, "Different sample")
  result = growth.simulate(bank, src, rows, MACHINE, FIRST, target)
  local.write(target, dict(**result, invocation=local.file_sha(Path(__file__))))
  print(local.file_sha(target))
