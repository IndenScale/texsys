"""Counterfactual assembly, keymap and electrical-resource tests. Preserve both adjudications."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from itertools import combinations
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_assembly as ar  # noqa:E402
from run_assembly import cb, ds, check, read, sign, lib  # noqa:E402
from texsys.environments.verify import evaluate  # noqa:E402

sys.path.insert(0, str(ar.FACTORY / "portfolio"))
import factory as former  # noqa:E402


def conflicts(sites):
  return {
    (a, b)
    for a, b in combinations(range(len(sites)), 2)
    if any(x == y for x, y in zip(sites[a], sites[b], strict=True))
  }


def cross(old, old_plan, packet, claim, driver):
  # Old declarations lack the device overlays. Join exactly by the same startup matrix address.
  obs = old["recipe"]["observed"]
  lookup = [list(divmod(p, 256)) for p in claim["members"][0]["view"]["codes"]]
  sites = obs["sites"]
  original = evaluate(old, lib.encode(old_plan))
  check(original["status"] == "pass", "Wrong original submission")
  if sorted(sites) != sorted(lookup):
    return dict(state="different_coordinates", old=old["digest"])
  index = [sites.index(address) for address in lookup]
  queue = dict(plan=[old_plan["plan"][i] for i in index])
  logical = conflicts(lookup)
  physical = conflicts(claim["sites"])
  profile = packet["profile"]
  cert = packet["certificate"]
  hard, quality = driver.judge(profile, cert, queue)
  new_plan = packet["choices"]["reference"]["plan"]
  back = dict(plan=[new_plan[index.index(i)] for i in range(len(index))])
  previous = evaluate(old, lib.encode(back))
  naive, _ = driver.judge(profile, cert, old_plan)

  def reason(conflict, plan, limit, status):
    n = sum(plan[a] == plan[b] for a, b in conflict)
    late = sum(k >= limit or k < 0 for k in plan)
    check(status == ("fail" if n or late else "pass"), "Conflict graph disagrees")
    return dict(collisions=n, outside=late)

  check(
    original["quality"]["lower_bound"] == original["quality"]["value"],
    "Prior assignment did not attain the degree bound",
  )
  now = reason(physical, queue["plan"], profile["recipe"]["study"]["frame_limit"], hard["status"])
  prior = reason(logical, new_plan, old["recipe"]["study"]["frame_limit"], previous["status"])
  return dict(
    state="aligned",
    old=old["digest"],
    new=profile["digest"],
    reordered=lookup != sites,
    removed=len(logical - physical),
    added=len(physical - logical),
    prior_optimum=original["quality"]["value"],
    current_optimum=cert["proof"]["value"],
    new_reason=now,
    legacy_reason=prior,
    new_on_old=previous["status"],
    new_decision=previous["digest"],
    old_on_new=hard["status"],
    old_decision=hard["digest"],
    mechanical_copy=naive["status"],
    old_optimal=quality["rewards"]["at_bound"],
  )


def distort(raw):
  m = ds.resolve
  _nodes, layout, _, transform, scan = m.active(raw)
  pins = next(n for n in raw["host"]["pins"] if n[0] == scan["path"])

  def item(variant, path):
    return next(n["values"] for n in variant["nodes"] if n["path"] == path)

  changed = deepcopy(raw)
  changed["host"]["pins"][changed["host"]["pins"].index(pins)][4] += 1
  yield "controller_alias", changed
  shifted = deepcopy(raw)
  shifted["host"]["transforms"][transform]["positions"][0] += 1
  yield "translation", shifted
  short = deepcopy(raw)
  short["layer_sizes"][next(iter(short["layer_sizes"]))] -= 1
  yield "layer", short
  if m.MATRIX in scan["tags"]:
    alias = deepcopy(raw)
    v = item(alias, scan["path"])
    v["col-gpios"][0] = deepcopy(v["row-gpios"][0])
    fields = {p[1]: p for p in alias["host"]["pins"] if p[0] == scan["path"] and p[2] == 0}
    fields["col-gpios"][3:] = fields["row-gpios"][3:]
    yield "same_pin_both_views", alias
  if transform != "-":
    changed = deepcopy(raw)
    codes = item(changed, transform)["map"]
    codes[0] = codes[-1]
    if len(codes) > 1:
      yield "duplicated_map", changed
  if layout and item(raw, layout).get("keys"):
    bad = deepcopy(raw)
    bad["binary"]["inspected"][layout + "/keys"] -= 1
    yield "cell_count", bad


def challenge(trace, claim):
  m = ds.resolve
  out = {}
  invalid = {}
  for i, row in enumerate(claim["members"]):
    key = row["input"]
    raw = trace[(key["board"], key["shield"])]
    for attack, mutant in distort(raw):
      identifier = attack + "-" + str(i)
      try:
        m.member(mutant)
        invalid[identifier] = "accepted"
      except m.Outside as exc:
        out[identifier] = str(exc)
  members = [r["view"] for r in claim["members"]]
  if len(members) > 1:
    for i in range(len(members)):
      for title, wrong in (("missing", members[:i] + members[i + 1 :]), ("extra", [*members, members[i]])):
        identifier = title + "-" + str(i)
        try:
          m.resolve(wrong)
          invalid[identifier] = "accepted"
        except m.Outside as exc:
          out[identifier] = str(exc)
    flipped = m.resolve(members[::-1])
    check(conflicts(flipped["sites"]) == conflicts(claim["sites"]), "Controller order changed incidence")
  return dict(stopped=out, escaped=invalid)


def remove_source(record, driver, key):
  """Remove one active primary per eligible group. Never fall back to a guessed file."""
  heads = set()
  for row in record["claims"].values():
    for member in row["members"]:
      if member["state"] == "pass":
        heads.update(member["source"]["primary"])
  if not heads:
    return None
  path = sorted(heads)[0].removeprefix("/zmk/" + driver.families[key]["path"] + "/")
  check(path in record["files"], "Unknown primary input")
  return path


def missing(home, part, driver, origin, records):
  entries = {k: path for k, r in records.items() if (path := remove_source(r, driver, k))}
  if not entries:
    return dict(count=0)
  with TemporaryDirectory(dir=home) as tmp:
    tree = Path(tmp) / "corpus"
    for k, filename in entries.items():
      shutil.copytree(origin / k, tree / k)
      (tree / k / filename).unlink()
    legacy = Path(tmp) / "legacy"
    prior = former.build(tree, legacy, cb.ledger.ENGINE)
    original = read(former.trusted(legacy, prior["receipt"]) / "report.json")
    current = Path(tmp) / "after"
    new = ds.groups.build(driver, tree, current)
    ds.groups.trusted(driver, tree, current, new["content"])
    details = read(current / "projection/report.json")
    check(
      not new["decisions"].get("error") and len(entries) == len(original["groups"]) == details["files"],
      "Missing defect decisions",
    )
    return dict(
      count=len(entries),
      removed=entries,
      old={r["source"]: r["tasks"] for r in original["groups"].values()},
      prior=prior["content"],
      new={key: details["sources"][ds.groups.name(key)]["status"] for key in entries},
      after=new["content"],
      blocked=details["blocked"],
    )


def bench(home, part, stamp):
  driver, study, origin = ar.recover(home, part, "wiring", stamp)
  old = former.trusted(home / ("old-" + part), cb.OLD[part])
  before = read(old / "report.json")
  bank = {r["source"]: r for r in before["groups"].values()}
  releases = read(origin / "batch/release/report.json") if study["projections"]["tasks"] else None
  records = {}
  decisions = {}
  statuses = Counter()
  sources = study["projections"]["sources"]
  for path in sorted((origin / "projection/sources").glob("*.json")):
    record = read(path)["audit"]
    key = record["group"]
    check(key not in records, "Repeated family")
    records[key] = record
    tasks = bank[key]["tasks"]
    line = decisions[key] = dict(legacy=tasks, claims={})
    listed = sources[ds.groups.name(key)]["objects"]
    for name, claim in record["claims"].items():
      if "origins" not in claim:
        continue
      trace = {(board, shield): out for (file, board, shield), out in driver.trace[key].items() if file == name}
      d = line["claims"][name] = challenge(trace, claim)
      current = next((r for r in listed if r["member"] == name and r["task"]), None)
      if not current:
        continue
      file = releases["tasks"][current["task"]]["source"]
      packet = read(origin / "batch/release/parts" / file / "packet.json")
      d["comparisons"] = {}
      for task in tasks:
        entry = before["tasks"][task]
        check(entry["family"] == "fixture", "Unexpected prior task")
        if entry["route"] != "declaration":
          d["comparisons"][task] = dict(state="unshipped")
        else:
          folder = old / "work/declaration/release/compiled" / entry["task"]
          profile = read(folder / "contract.json")
          check(profile["digest"] == entry["contract"], "Incorrect legacy binding")
          d["comparisons"][task] = cross(profile, read(folder / "reference.json"), packet, claim, driver)
        statuses[d["comparisons"][task]["state"]] += 1
  check(records.keys() == bank.keys() == driver.plan.keys(), "Different family sets")
  omit = missing(home, part, driver, ar.source(home, part), records)
  return dict(
    format="texsys.device.controls/1",
    phase=part,
    study=stamp,
    initial=cb.OLD[part],
    claims=decisions,
    alignment=dict(statuses),
    missing=omit,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("part", choices=cb.STAGES)
  p.add_argument("policy")
  p.add_argument("receipt")
  a = p.parse_args()
  root = a.home.resolve()
  ar.registration(root, a.policy)
  result = bench(root, a.part, a.receipt)
  print(sign(root / ("red-" + a.part + ".json"), result), result["alignment"], result["missing"].get("blocked"))
