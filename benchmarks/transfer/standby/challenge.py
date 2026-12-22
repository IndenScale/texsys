"""Use every initially admitted record, with deliberate scope, unit and identity faults. Do not patch the originals."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/standby"))
import service  # noqa: E402
from service import lib, raw, lots, read_schedule as reader  # noqa: E402
import nameplates as names  # noqa:E402

PREVIEW = "sha256:388b8d3f58fa6d367217de78c8d01e6bbfd22762fe176449480b2444f76d7332"
REGISTRY = "sha256:86b59bc2e7ce5b4518c9527f25b8afd7b22e649b712a3e629b910b8bbc351f38"
SAMPLE = "sha256:bec7f5ef50ba7ce95fb76204a7f4eb4855396209460fe50ce67f29b7441d418d"

QUALIFIERS = [
  "Withdrawn.",
  "Former equipment schedule.",
  "For illustration only.",
  "Revised.",
  "Unverified.",
  "These values are incorrect.",
  "Not valid.",
  "Disregard these numbers.",
  "Draft.",
  "Superseded by the newer schedule.",
  "Speculative estimate.",
  "Not applicable.",
  "Retracted.",
  "The following equipment will not be installed.",
  "The following units are no longer in scope.",
  "These ratings apply only to another project.",
  "Hypothetical.",
  "Cancelled.",
  "The figures below are invalid.",
  "Historical capacity only.",
  "This is a preliminary list.",
  "This is an option only.",
]


def mutate_thermal(cell, note, extra):
  f = next(names.EXPLICIT.finditer(cell))

  def swap(left, right, text):
    return cell[:left] + text + cell[right:]

  def alter(text):
    return swap(f.start(), f.end(), text)

  value = f.group()
  for i, m in enumerate(QUALIFIERS):
    yield "status" + str(i), False, (m + " " + cell, note, extra)
  for i, v in enumerate(
    [
      "at least",
      "fewer than",
      "up to",
      "less than",
      "not",
      "approximately",
      "over",
      "possibly",
      "around",
      "roughly",
      "optional",
      "nearly",
      ">",
      "<",
      "~",
      "≤",
      "≥",
      "about",
      "excluded",
      "pending",
    ]
  ):
    yield "limit" + str(i), False, (alter(v + " " + value), note, extra)
  for u in ["MW", "MVA", "MWe", "kWth", "MWh", "MWth/h", "MWth maximum estimated"]:
    yield "unit_" + u, False, (alter(re.sub(r"MWth", u, value)), note, extra)
  for k, t in [
    ("power", "99.123"),
    ("power", "-0.1"),
    ("power", "~1.23"),
    ("count", "099"),
    ("count", "-1"),
    ("count", "~ 10"),
  ]:
    yield k + t, False, (swap(f.start(k), f.end(k), t), note, extra)
  for i, s in enumerate(
    [
      "Total thermal input is 882.55 MWth.",
      "The aggregate thermal input is 727.77 MWth.",
      "The combined net rated thermal input is 820.55 MWth.",
      "Total combustion capacity on-site of 457 MWth.",
      "There are 104 standby generators.",
      "The generators have been removed.",
      "17 x 22.15 MWth.",
      "The generator count was corrected.",
      "The declared values in the permit are wrong.",
    ]
  ):
    for j in range(3):
      tx = [cell, note, extra]
      tx[j] += " " + s
      yield "conflict" + str(i) + "-" + str(j), False, tuple(tx)
  yield "missing", False, ("", note, extra)
  yield "omit", False, (alter(""), note, extra)
  yield "multiple", False, (cell + " " + cell, note, extra)
  yield "whitespace", True, (cell.replace(" ", "  \n "), note, extra)
  yield "symbol", True, (cell.replace(" x ", " × "), note, extra)
  yield "uppercase", True, (cell.upper(), note, extra)


def mutate_electrical(page):
  doc = BeautifulSoup(page.decode("utf-8-sig"), "lxml")
  title = next(
    h
    for h in doc.find_all(["div", "dt", "h2", "h3", "h4"])
    if h.string and names.compact(h.string).lower() == "project description"
  )
  body = title.find_next_sibling()
  paras = [names.compact(p.get_text(" ", strip=True)) for p in body.find_all("p")]
  i, m = next((i, m) for i, s in enumerate(paras) for m in names.LINE.finditer(s))
  before, entry, after = paras[i][: m.start()], m.group(), paras[i][m.end() :]

  def render(p):
    body.clear()
    for j, text in enumerate(paras):
      node = doc.new_tag("p")
      node.string = text if j != i else p
      body.append(node)
    return doc.encode()

  def change(t):
    return (render(before + t + after),)

  for j, t in enumerate(QUALIFIERS):
    yield "status" + str(j), False, (render(t + " " + paras[i]),)
  for j, t in enumerate(
    ["not", "may", "fewer than", "up to", "formerly", "roughly", "not more than", "at least", "for example"]
  ):
    yield "limit" + str(j), False, change(entry.replace("total of ", "total of " + t + " "))
  for k, t in [
    ("word", "ninety-nine"),
    ("amount", "002"),
    ("amount", "-10"),
    ("amount", "89"),
    ("mw", "-1"),
    ("mw", "0.001"),
    ("limit", "0.01"),
  ]:
    a, b = m.span(k)
    yield k + t, False, (render(paras[i][:a] + t + paras[i][b:]),)
  for j, t in enumerate(["MWth", "MWt", "MWh", "MW/h", "MVA", "kW"]):
    yield "unit" + str(j), False, change(re.sub(r"megawatts?\s*\(MW\)|MW\b", t, entry, 1, flags=re.I))
  for j, t in enumerate(
    [
      "The facility consists of 52 generators.",
      "Only 21 generators are planned.",
      "The generators have been removed.",
      "The total capacity is 381 MW.",
      "The project has been revoked.",
    ]
  ):
    yield "conflict" + str(j), False, (render(paras[i] + " " + t),)
  yield "missing", False, change("")
  yield "repeat", False, change(entry + ". " + entry)
  yield "spacing", True, (render(paras[i].replace(" ", "    ")),)
  yield "unchanged", True, change(entry)
  body["hidden"] = ""
  yield "hidden", False, change(entry)
  del body["hidden"]
  body["style"] = "display: none"
  yield "style", False, change(entry)


def evaluate(cases, operation, expected):
  counts = Counter()
  failures = []
  seals = []
  for tag, allowed, inputs in cases:
    try:
      result = operation(*inputs)[0]
      state = "pass"
    except lib.Outside as exc:
      state = str(exc)
      result = None
    hit = result == expected if allowed else result is None
    key = ("accepted" if hit else "rejected_positive") if allowed else ("blocked" if hit else "admitted_negative")
    counts[key] += 1
    if not hit:
      failures.append([tag, state])
    seals.append([tag, allowed, [lib.digest(x if isinstance(x, bytes) else x.encode()) for x in inputs], state, result])
  return dict(
    counts=dict(counts), failures=failures, seal=lib.fingerprint(seals), inputs=lib.fingerprint([v[:3] for v in seals])
  )


def run(home):
  prior = home / "dev-02"
  lib.check(
    lib.file_sha(home / "pool.json") == REGISTRY and lib.file_sha(home / "downloads.json") == SAMPLE, "Different pool"
  )
  lib.check(
    lib.fingerprint(lib.load(prior / "receipt.json")["body"]) == PREVIEW
    and raw.identity(prior / "projection") == lib.load(prior / "receipt.json")["body"]["projection"],
    "Wrong prior inputs",
  )
  src = home / "originals/dev"
  snap, groups = lots.index(src)
  saved = lib.load(prior / "projection/report.json")["sources"]
  output = {}
  for label, materials in groups.items():
    entry = saved[lots.name(label)]
    if entry["status"] != "pass":
      continue
    observed = lib.load(prior / "projection/data" / entry["objects"][0]["file"])["body"]
    evidence = observed["trace"]
    files = {m["seal"]: (src / label / key).read_bytes() for key, m in materials.items()}
    lib.check(evidence["members"] == sorted(files), "Changed record")
    data = observed["observed"]
    if data["boundary"] == "electrical_output":
      result = evaluate(mutate_electrical(files[evidence["page"]]), names.electrical, data)
    else:
      e = evidence["evidence"]
      doc = files[e["schedule"]]
      text, _ = reader.physical_cell(doc, e["locator"]["page"] - 1)
      note = reader.read_pages(doc)[1]
      extra = " ".join(reader.read_pages(files[e["companion"]])[:2])
      result = evaluate(mutate_thermal(names.compact(text), note, extra), names.thermal, data)
    output[label] = result
  lib.check(
    snap == lots.index(src)[0] and len(output) == sum(s["status"] == "pass" for s in saved.values()),
    "Incomplete pressure test",
  )
  counts = Counter()
  for row in output.values():
    counts.update(row["counts"])
  return dict(
    format="texsys.registry.attack/1",
    program=lib.file_sha(Path(__file__)),
    engine=lib.fingerprint(raw.freeze(service)),
    base=PREVIEW,
    counts=dict(counts),
    results=output,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("name")
  a = p.parse_args()
  lib.check(a.name.isidentifier(), "Fresh name required")
  path = a.home / (a.name + ".json")
  report = run(a.home)
  lib.write(path, report)
  print(report["counts"], lib.file_sha(path))
