"""Read exports independently, and compare modified packages against regenerated expectations."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import csv
from io import StringIO
from pathlib import Path
from xml.etree import ElementTree as et

from supply import has_integrity, zip_bytes, files, sealed, spreadsheet
from records import load, read_study_data, project, require, encode, fingerprint
from mapping import RULE, UNITS
from intake import write, digest, file_sha
from texsys.strict_json import loads


def csv_rows(raw):
  return list(csv.reader(StringIO(raw.decode("utf-8-sig"))))[1:]


def independent(rows):
  receipt = loads(rows["receipt.json"].decode())
  require(receipt["files"] == {k: digest(v) for k, v in rows.items() if k != "receipt.json"}, "Partial record")
  case = loads(rows["record.json"].decode())
  score = case["assessments"]["best"]
  contract = loads(rows["contract.json"].decode())
  design = loads(rows["design.json"].decode())
  require(
    fingerprint(design) == score["candidate"] == receipt["candidate"] and design == case["simulations"]["best"],
    "Design identity",
  )
  require(
    contract["digest"] == score["contract"] == receipt["contract"] and contract == case["contract"], "Contract identity"
  )
  observed = csv_rows(rows["checks.csv"])
  table = csv_rows(rows["schedule.csv"])
  faults = csv_rows(rows["violations.csv"])
  require(len(table) == len(case["schedule"]) and len(observed) == len(score["checks"]), "Truncated tables")
  needs = {f"C{i:04d}": row for i, row in enumerate(score["checks"])}
  failed = {
    f"F{i:04d}": row for i, row in enumerate(case["assessments"]["initial"]["checks"]) if row["status"] == "fail"
  }
  labels = {row[0] for row in table}
  require(
    len(labels) == len(table)
    and set(needs) == {r[0] for r in observed}
    and len(failed) == len(faults)
    and set(failed) == {r[0] for r in faults},
    "Index mismatch",
  )
  for seq, truth in [(observed, needs), (faults, failed)]:
    for ref, label, who, when, value, limit, margin, unit, status, targets in seq:
      v = truth[ref]
      numbers = list(map(int, (value, limit, margin)))
      require(
        numbers == [v["value"], v["limit"], v["limit"] - v["value"]]
        and [label, who, when, unit, status]
        == [RULE[v["rule"]], v["target"], v["case"], UNITS[v["unit"]], v["status"]],
        "Incorrect table cell",
      )
  forward = {(ref, idx) for ref, *_, indices in table for idx in indices.split()}
  backward = {(ref, idx) for idx, *_, fields in observed for ref in fields.split()}
  require(
    forward == backward and {idx for _, idx in forward} == set(needs) and {ref for ref, _ in forward} == labels,
    "Cross-reference mismatch",
  )
  sheet = et.fromstring(rows["sheet.svg"])
  text = " ".join(sheet.itertext())
  for key in [contract["digest"], contract["source"]["seal"], score["candidate"]]:
    require(key[7:23] in text and key in rows["calculation.md"].decode(), "Wrong seal")
  require(
    {x.attrib["data-object"] for x in sheet.iter() if "data-object" in x.attrib} <= labels, "No schedule identity"
  )
  require(
    all(
      (x.tag.rsplit("}", 1)[-1] in {"svg", "desc", "title", "style", "text", "rect", "line", "g"})
      and not any(k.lower().startswith("on") for k in x.attrib)
      for x in sheet.iter()
    ),
    "Executable artwork",
  )
  return len(forward)


def mutations(bundle, other):
  fields = loads(bundle["receipt.json"].decode())
  args = [fields[k] for k in ("key", "contract", "candidate")]
  cases = {}
  for name in ("checks.csv", "schedule.csv", "violations.csv"):

    def without_end(data):
      rows = data.splitlines(keepends=True)
      return b"".join(rows[:-1])

    cases["lost_row/" + name] = {**bundle, name: without_end(bundle[name])}
  for name in ("sheet.svg", "calculation.md", "record.json", "contract.json", "design.json"):
    if bundle[name] != other[name]:
      cases["borrowed/" + name] = {**bundle, name: other[name]}
  checks = list(csv.reader(StringIO(bundle["checks.csv"].decode("utf-8-sig"))))
  checks[1][6] = str(int(checks[1][6]) + 1)
  cases["margin"] = {**bundle, "checks.csv": spreadsheet(checks)}
  schedule = list(csv.reader(StringIO(bundle["schedule.csv"].decode("utf-8-sig"))))
  schedule[1][-1] = "C999999"
  cases["unrelated_target"] = {**bundle, "schedule.csv": spreadsheet(schedule)}
  cases["swapped_object"] = {**bundle, "schedule.csv": spreadsheet([schedule[0], *schedule[:0:-1]])}
  doc = loads(bundle["record.json"].decode())
  doc["assessments"]["best"]["product_release"] = True
  cases["scope_escalation"] = {**bundle, "record.json": encode(doc)}
  cases["stale_design"] = {**bundle, "design.json": encode(doc["simulations"]["initial"])}
  cases["unknown_file"] = {**bundle, "unrelated.bin": b"test"}
  cases["missing_asset"] = {k: v for k, v in bundle.items() if k != "sheet.svg"}
  for key, data in cases.items():
    yield key, zip_bytes(sealed(data, *args))
  yield "missing_receipt", zip_bytes({k: v for k, v in bundle.items() if k != "receipt.json"})
  yield "unreadable", b"not an archive"


def run(root, events, output):
  expected = load(events / "receipt.json")
  index = load(events / "catalog.json")
  require(expected["summary"] == file_sha(events / "catalog.json"), "Changed catalog")
  materials, groups, locations, classes, costs, programs = read_study_data(root)
  require(locations.keys() == index["tasks"].keys(), "Cropped delivery")
  totals = Counter()
  tests = {}
  references = {}
  previous = None
  for key in sorted(locations):
    current = project(key, locations[key], materials, classes, costs[key], programs[key], root)
    family = current["family"]
    bundle = files(current)
    path = events / "tasks" / (key + ".zip")
    require(has_integrity(path.read_bytes(), bundle), "Invalid file set")
    require(file_sha(path) == index["tasks"][key]["archive"], "Noncanonical package")
    totals["links"] += independent(bundle)
    totals["natural"] += 1
    if family not in tests:
      if previous is None:
        previous = next(k for k in sorted(locations) if k != key)
      other = files(
        project(previous, locations[previous], materials, classes, costs[previous], programs[previous], root)
      )
      tests[family] = {name: has_integrity(archive, bundle) for name, archive in mutations(bundle, other)}
      references[family] = dict(correct=key, other=previous)
      totals["false_admissions"] += sum(tests[family].values())
      totals["adversarial"] += len(tests[family])
    previous = key
  for text in ["=1+3", " -9", "+9", "@SUM(9)", "\t=0", "＝3", "\u200b=4"]:
    value = list(csv.reader(StringIO(spreadsheet([[text]]).decode("utf-8-sig"))))[0][0]
    require(value.startswith("'"), "Literal not preserved")
    totals["formula"] += 1
  require(set(tests) == {v["family"] for v in index["tasks"].values()}, "Unaudited family")
  record = dict(
    generator=expected["identities"],
    code=file_sha(Path(__file__)),
    counts=dict(totals),
    samples=references,
    erroneous_admissions=tests,
  )
  write(output, record)
  print(record["counts"])
  return int(totals["false_admissions"] > 0)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("delivery", type=Path)
  p.add_argument("output", type=Path)
  args = p.parse_args()
  raise SystemExit(run(args.root, args.delivery, args.output))
