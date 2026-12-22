"""Resolve only the same declared scale in two sections. Never infer switch counts from a cable heading."""

from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import sys
from functools import lru_cache

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import component_rows as bom  # noqa:E402
import fabric_tables as ft  # noqa:E402
from fabric_tables import source, lib, require, fingerprint, Outside  # noqa:E402


CAPTIONS = {
  "dev": "sha256:56b7046328694d5c30399fdb7d41df37d74a3f9b024d4614b128cc8ae671f477",
  "first": "sha256:722778767bc3e0b0b8df0685705150cc11292f36dfca34ab6ad1a863cfa98aac",
  "second": "sha256:c99d60643cb54cc0b585682727fed9e1225c48f84f5551779958455e39dfa5a7",
}


def columns(grid):
  names = []
  for path in grid.columns:
    try:
      value = ft.heading(path)
    except Outside:
      # These two terminal labels are ambiguous and may only serve as cross-checks.
      require(
        len(path) == 2
        and path[0].casefold() in ("cable count", "cable counts")
        and path[1].casefold() in ("leaf", "spine"),
        "unknown_column",
      )
      value = "ambiguous_" + path[1].casefold()
    names.append(value)
  require(
    len(names) == len(set(names))
    and set(names) == {"units", "nodes", "gpus", "ambiguous_leaf", "ambiguous_spine", "node_leaf", "leaf_spine"},
    "not_a_link_schedule",
  )
  return names


def scenarios(grid):
  names = columns(grid)
  require(not grid.notes and 1 <= len(grid.rows) <= 128, "qualified_schedule")
  rows = [{k: ft.integer(v) for k, v in zip(names, row, strict=True)} for row in grid.rows]
  require(len({r["units"] for r in rows}) == len(rows), "ambiguous_scale")
  issues = {}
  for i, r in enumerate(rows):
    if r["gpus"] % r["nodes"]:
      issues[str(i)] = "heterogeneous_population"
  require(
    len({r["gpus"] // r["nodes"] for i, r in enumerate(rows) if str(i) not in issues}) == 1, "changing_device_density"
  )
  return rows, issues


def link(row, bill):
  require(
    bill.keys() == bom.REQUIRED and (row["units"], row["nodes"]) == (bill["units"], bill["nodes"]), "different_scale"
  )
  require(row["gpus"] % row["nodes"] == 0, "heterogeneous_population")
  require(
    bill["leaves"] == row["ambiguous_leaf"] and bill["spines"] == row["ambiguous_spine"],
    "unresolved_column_disagreement",
  )
  require(bill["node_leaf"] == row["node_leaf"] and bill["leaf_spine"] == row["leaf_spine"], "cable_count_disagreement")
  require(
    bill["leaves"] % bill["units"] == 0
    and bill["leaf_spine"] >= max(bill["spines"], bill["leaves"])
    and bill["node_leaf"] >= max(bill["nodes"], bill["leaves"]),
    "nonphysical_counts",
  )
  return ft.observable(dict(bill, gpus=row["gpus"]))


def arbitrate(audit, grids, bills):
  evidence = audit["reconciliation"] = dict(inventories=bills, schedules={}, decisions=[], suspended={})
  table = evidence["schedules"]
  conflicts = Counter(audit["blocked"])
  index = defaultdict(list)
  denied = set()
  for ref, b in bills.items():
    if "values" in b:
      vals = b["values"]
      index[(vals["units"], vals["nodes"])].append(ref)
    else:
      denied.add(ref)
  # Keep unrated scales as observations, never as inferred material requirements.
  joined = defaultdict(list)
  for spot, g in grids.items():
    item = table[spot] = dict(origin=g.source, shape=g.shape)
    try:
      rows, errors = scenarios(g)
      item.update(records=rows, rejected=errors)
      conflicts.update(errors.values())
      for i, row in enumerate(rows):
        if str(i) in errors:
          continue
        joined[(row["units"], row["nodes"])].append((spot, i, row))
    except Outside as exc:
      item["reason"] = str(exc)
      conflicts[str(exc)] += 1
  existing = defaultdict(list)
  for key, entry in audit["claims"].items():
    f = entry["facts"]
    if [n for n, _ in f["populations"]] == ["node_leaf", "leaf_spine"]:
      existing[(f["scale"]["units"], f["scale"]["nodes"])].append(key)
  for scale in sorted(set(joined) | (set(existing) & set(index))):
    refs = index.get(scale, [])
    matches = joined.get(scale, [])
    event = dict(scale=list(scale), sources=refs, rows=[[s, n] for s, n, _ in matches])
    evidence["decisions"].append(event)
    try:
      require(refs, "missing_cross_reference")
      require(not denied, "unparsed_competing_bill")
      require(len(refs) == 1, "competing_bills")
      actual = bills[refs[0]]["values"]
      options = [link(row, actual) for _, _, row in matches]
      for key in existing.get(scale, []):
        original = audit["claims"][key]["facts"]
        require(
          ft.observable(dict(actual, gpus=original["scale"]["gpus"])) == original, "independent_inventory_conflict"
        )
        options.append(original)
      require(len({fingerprint(v) for v in options}) == 1, "competing_configurations")
      facts = options[0]
      if not existing.get(scale):
        key = "case-" + fingerprint(facts)[7:31]
        lib.check(key not in audit["claims"], "Duplicate scenario")
        audit["claims"][key] = dict(facts=facts, locations=event["rows"], inventory=refs[0])
      event.update(status="corroborated", data=fingerprint(facts))
    except Outside as exc:
      event.update(status="indeterminate", reason=str(exc))
      conflicts[str(exc)] += 1
      for key in existing.get(scale, []):
        evidence["suspended"][key] = audit["claims"].pop(key)
  audit["blocked"] = dict(conflicts)
  if audit["claims"]:
    audit.pop("blocker", None)
  elif any(v.get("sources") for v in evidence["decisions"]):
    audit["blocker"] = next(
      (r.get("reason") for r in evidence["decisions"] if r["sources"] and "reason" in r), "no_matching_inventory"
    )
  return audit


@lru_cache(maxsize=128)
def supplementary(data, views_hash, caption_hash):
  import json

  views = json.loads(views_hash)
  captions = json.loads(caption_hash)
  return bom.read_tables(data, views, captions)


class Joined(ft.Reading):
  def __init__(self, driver, home, phase):
    super().__init__(driver, home, phase)
    self.file = home / "captions" / (phase + ".json")
    lib.check(lib.file_sha(self.file) == CAPTIONS[phase], "Changed captions")
    self.labels = lib.load(self.file)
    lib.check(
      self.labels["phase"] == phase
      and self.labels["library"] == ft.BOOKS
      and self.labels["browser"] == self.views["browser"]
      and self.labels["program"] == lib.file_sha(lib.ROOT / "benchmarks/transfer/architecture/caption_view.mjs"),
      "Wrong view experiment",
    )

  def dependencies(self):
    lib.check(lib.file_sha(self.file) == CAPTIONS[self.phase], "Changed table binding")
    return dict(
      previous=super().dependencies(),
      captions=CAPTIONS,
      reader=lib.file_sha(Path(__file__)),
      segmentation=lib.file_sha(Path(bom.__file__)),
      browser=self.labels["program"],
    )

  def extract_set(self, documents):
    import json

    audit, _ = super().extract_set(documents)
    bills = {}
    grids = {}
    for document in documents:
      if document.seal not in self.labels["records"]:
        continue
      data = document.read(48 << 20)
      visible = self.views["records"][document.seal]
      headings = self.labels["records"][document.seal]
      for record in supplementary(data, json.dumps(visible, sort_keys=True), json.dumps(headings, sort_keys=True)):
        bills[document.seal + "/" + record["location"]] = record
      if not any(
        v.get("reason") == "unbound_heading" and v.get("origin") == document.seal for v in audit["projection"].values()
      ):
        continue
      for g in source.html(data)[0]:
        ref = document.seal + "/" + g.source
        if audit["projection"].get(ref, {}).get("reason") != "unbound_heading":
          continue
        require(visible[g.source]["match"] and visible[g.source]["shape"] == g.shape, "independent_reading_disagrees")
        grids[ref] = g
    arbitrate(audit, grids, bills)
    token = fingerprint(audit)
    return audit, [(k, dict(facts=v["facts"], binding=token)) for k, v in sorted(audit["claims"].items())]
