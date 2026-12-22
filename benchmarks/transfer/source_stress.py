"""Synthetic source transformations. Never change the public corpus or count these injections as new products."""

from __future__ import annotations

import argparse
from collections import Counter
import importlib
import json
from pathlib import Path
import sys


def html():
  intro = "<h2>East section</h2><p>The system has 144 compute nodes.</p>"
  body = "<p>Each node has 8 NVIDIA GPUs. The system has a total of 1,152 GPUs.</p>"
  yield "same section", intro + body, True
  yield "new section", intro + "<h2>West section</h2>" + body, False
  yield "new subarea", "<h3>Phase A</h3>" + intro.split("</h2>")[1] + "<h3>Phase B</h3>" + body, False
  yield "contradictory total", intro + body.replace("1,152", "1153"), False
  yield "training example", intro.replace("The system", "An example system") + body, False
  yield "logical", intro + body.replace("NVIDIA GPUs", "logical GPUs"), False
  for expr in ("approximately", "roughly", "more than", "at most", "up to", "about", "fewer than", "an estimated"):
    yield "quantity " + expr, intro.replace("144", expr + " 144") + body, False
  table = (
    "<table><tr><th>Model</th><td>Node T</td></tr><tr><td>Nodes</td><td>144</td></tr>"
    "<tr><td>GPU/node</td><td>8x cards</td></tr></table>"
  )
  yield "vertical table", table, True
  for desc in (
    "on 27 accelerated nodes",
    "on a subset of nodes",
    "optional",
    "per socket",
    "virtual",
    "maximum",
    "on request",
  ):
    yield "qualified " + desc, table.replace("cards", "cards " + desc), False
  for suffix, expected in [("700", False), ("1,152", True), ("up to 1,152", False)]:
    yield (
      "explicit total " + suffix,
      table.replace("</table>", f"<tr><td>Total GPUs</td><td>{suffix}</td></tr></table>"),
      expected,
    )
  spec = (
    "<h3>GPU compute partition</h3><table><tr><th>Parameter</th><th>Value</th></tr>"
    "<tr><td>Number of nodes</td><td>144</td></tr><tr><td>GPU (PCIe)</td><td>GPU-X</td></tr>"
    "<tr><td>GPUs per node</td><td>8</td></tr></table>"
  )
  yield "hardware identifies section", spec, True
  yield "unidentified quantity", spec.replace("GPU (PCIe)", "RAM").replace("GPU-X", "512 GB"), False
  yield "aggregate vs capacity", spec.replace("GPUs per node", "GPU memory per node"), False
  yield "conflicting card rows", spec.replace("</table>", "<tr><td>GPUs per node</td><td>4</td></tr></table>"), False
  yield "mixed card nodes", spec.replace(">8<", ">7+1<"), False
  yield "unrelated forecast", intro + body + "<h2>Outlook</h2><p>The planned system has 800 nodes.</p>", True


def facilities():
  s = """IT load 1000 kW
IT power path 2+1
IT space UPS capacity, per powertrain 600 kW
Number of racks 10 racks
Number of 100 kW liquid racks 10 racks"""
  yield "active with reserve", s, True
  yield "unreconciled bounded row", s + "\nNumber of up to 45 kW support racks 3 racks", False
  yield "apparent power only", s.replace("600 kW", "600 kVA"), False
  yield "different active power", s.replace("600 kW", "600 kW\nIT space UPS capacity, per powertrain 550 kW"), False
  yield "invalid decimal rating", s.replace("100 kW", "100.01 kW"), False
  yield "different total", s.replace("1000 kW", "1001 kW"), False
  yield "missing standby", s.replace("2+1", "2"), False
  yield "capacity range", s.replace("1000 kW", "1000 - 1100 kW"), False
  s = "Total IT load 2.5 MW\nHeat removal\n20% air\n80% liquid"
  yield "closed heat", s, True
  yield "mix above one", s.replace("80%", "85%"), False
  yield "mix from different page", s.replace("80%", "||80%"), False
  yield "unqualified denominator", s.replace("Heat removal", "Projected sales share"), False
  yield "nameplate differs", s + "\n12 racks at 96kW", False
  yield "bounded nameplate", s + "\n12 racks at up to 96 kW", False


def run(factory):
  sys.path.insert(0, str(factory))
  intake = importlib.import_module("intake")
  harness = importlib.import_module("acceptance")
  rows = []
  counts = Counter()
  for name, seq, extract in [("html", html(), harness.extract_html), ("pdf", facilities(), harness.extract_plant)]:
    for case, text, expected in seq:
      try:
        data, flags = extract(text)
        observed = bool(data)
        status = "correct" if observed == expected else "false_accept" if observed else "false_reject"
      except (ValueError, TypeError, IndexError, KeyError) as exc:
        flags = {type(exc).__name__}
        observed = None
        status = "error"
      counts[status] += 1
      rows.append(
        dict(source=name, case=case, expected=expected, observed=observed, status=status, flags=sorted(flags))
      )
  return dict(
    format="texsys.source_stress/1",
    test=intake.file_sha(Path(__file__)),
    counts=dict(counts),
    engine={f.name: intake.file_sha(f) for f in sorted(factory.glob("*.py"))},
    rows=rows,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("factory", type=Path)
  p.add_argument("output", type=Path)
  a = p.parse_args()
  data = run(a.factory.resolve())
  with a.output.open("x") as fp:
    json.dump(data, fp, indent=2)
    fp.write("\n")
  print(data["counts"])
  print([(r["case"], r["status"]) for r in data["rows"] if r["status"] != "correct"])
  raise SystemExit(int(set(data["counts"]) != {"correct"}))
