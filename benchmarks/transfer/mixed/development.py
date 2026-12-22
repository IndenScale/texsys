"""Bridge mixed boolean and text dictionary keys for the pilot's native tool counters.

Only the keys of the aggregate diagnostic histogram are encoded. No record,
decision, underlying tally, analysis function, or frozen input is changed.
"""

from __future__ import annotations
from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study as st  # noqa:E402


def convert(data, encode):
  out = deepcopy(data)
  for block in (out["summary"], *out["breakdown"].values(), *out["slices"].values()):
    counts = block["native"]
    table = {True: "bool/true", False: "bool/false"}
    if not encode:
      table = {b: a for a, b in table.items()}
    block["native"] = {table.get(k, k): v for k, v in counts.items()}
    st.check(len(block["native"]) == len(counts), "Native key collision")
  return out


def run(home, pin):
  data = st.analyze(home, "dev", "r1", st.PILOT, pin)
  target = home / "r1-report.json"
  report = st.save(target, convert(data, True))
  st.check(convert(st.read(target), False) == data, "Expected lossless conversion")
  controls = st.read(home / "r1-controls.json")
  targets = st.chosen(data["tasks"])
  st.check(
    controls["source"] == st.PILOT
    and controls["engine"] == st.file_sha(HERE / "route_controls.py")
    and controls["scope"] is None
    and controls["trials"].keys() == set(targets.values()),
    "Partial experiment",
  )
  st.check(
    all(set(tests) == {"witness", "self_report", "invalid", "missing"} for tests in controls["trials"].values()),
    "Missing controls",
  )
  repeat, reuse, cold = (st.read(home / p) for p in ("r1-verify.log", "r1-reuse.log", "r1.log"))
  st.check(repeat["replay"] == "identical" and repeat["receipt"] == st.PILOT == cold["receipt"], "Missing replay")
  st.check(
    all(
      run["content"] == data["seal"]["tree"]["semantic"]
      and run["summary"] == cold["summary"]
      and run["engine"] == st.REVISION
      for run in (repeat, reuse, cold)
    ),
    "Program drift",
  )
  st.factory.trusted(home / "r1-copy", reuse["receipt"])
  st.check(st.load(home / "r1-copy/metrics.json")["parent"] == st.PILOT, "Unbound copy")
  result = dict(
    format="texsys.portfolio.repeat/1",
    protocol=pin,
    report=report,
    original=cold,
    repeat=repeat,
    cached=reuse,
    controls=controls["counts"],
    control_sha=st.file_sha(home / "r1-controls.json"),
    expected_controls=len(targets) * 4,
    product_release=False,
    codec=st.file_sha(Path(__file__)),
    native_key_map={"bool/true": True, "bool/false": False},
  )
  print(report, st.save(home / "r1-audit.json", result))
  st.show(data)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("pin")
  a = parser.parse_args()
  run(a.home.resolve(), a.pin)
