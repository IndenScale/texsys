"""Replay only the single-line control and adjacent qualifiers, including the two preserved misses."""

from argparse import ArgumentParser
from tempfile import TemporaryDirectory
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/capacity_facts")]
import capacity as entry  # noqa:E402
import scope_power  # noqa:E402
import probes  # noqa:E402

BEFORE = "sha256:5fe20215487e77dddce51a34cc9b1d6e264a1d8f7107f8e7c979a52d1d73af8d"
CASES = {
  "positive": ["Total IT power: 3.0 MW"],
  "excluding": ["Total IT power: 3.0 MW", "excluding the 2 MW above"],
  "before": ["No", "Total IT power: 3.0 MW"],
  "per": ["Total IT power: 3.0 MW", "per block"],
  "exclusive": ["Total IT power: 3.0 MW", "exclusive of new equipment"],
  "supports": ["Up to 25 kW per rack"],
  "cabinet": ["Up to 25 kW per rack", "except in this room"],
}


def execute():
  old = entry.link.checked(HERE.parent / "evidence/transfer-45/extra-before.json", BEFORE)
  entry.check(old["records"].keys() == CASES.keys(), "Missing original row")
  records = {}
  with TemporaryDirectory() as d:
    for name, lines in CASES.items():
      f = Path(d) / name
      f.write_bytes(probes.fixture(lines).replace(b"42 698 Td", b"42 722 Td"))
      before = old["records"][name]
      entry.check(
        entry.file_sha(f) == before["sha"]
        and (before["status"] == "pass") == (name in ("positive", "supports", "excluding", "exclusive")),
        "Different old decision",
      )
      scan = entry.scanner.scan(f)
      del scan["elapsed"]
      status = "pass" if name in ("positive", "supports") else "indeterminate"
      entry.check(
        scan["sha"] == before["sha"]
        and scan["status"] == status
        and bool(scan["record"]["facts"]) == (status == "pass"),
        "Changed evidence status " + name,
      )
      records[name] = scan
  return dict(
    origin=BEFORE,
    policy=entry.file_sha(Path(scope_power.__file__)),
    method=entry.file_sha(Path(__file__)),
    records=records,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("--output", type=Path)
  a = p.parse_args()
  res = execute()
  if a.output:
    entry.check(not a.output.exists(), "Choose a fresh receipt")
    print(entry.dump(a.output, res))
  print({k: v["status"] for k, v in res["records"].items()})
