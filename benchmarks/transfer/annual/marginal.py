"""Measure insertion costs after the immutable workbook has been decoded."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_study as batch  # noqa:E402
import post_read  # noqa:E402

POLICY = "sha256:716571352742a96776bd0c24578190f4e029808cfd89b257dc0b06bed80746c8"


def measure(home, phase, stamp):
  batch.method(home, POLICY)
  driver, _ = batch.reopen(home, phase, stamp)
  root = batch.basis(home, phase)
  archive = batch.read(root / "receipt.json")["body"]["batch"]
  with TemporaryDirectory(dir=home) as tmp:
    result = post_read.compare(driver, root / "projection/data", archive, Path(tmp), "texsys/inclusion/28/" + phase)
  batch.reopen(home, phase, stamp)
  result.update(phase=phase, content=stamp, method=POLICY, entry=batch.file_sha(Path(__file__)))
  return result


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=batch.STAGES)
  p.add_argument("stamp")
  a = p.parse_args()
  home = a.home.resolve()
  report = measure(home, a.phase, a.stamp)
  print(report["stats"], batch.sign(home / ("cost-" + a.phase + ".json"), report))
