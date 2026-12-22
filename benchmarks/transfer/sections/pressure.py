"""Replay the previous adverse cases and run the same new mutations on every eligible source, including new grammars."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from importlib.util import spec_from_file_location, module_from_spec
import re
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/sections")]
import scoped  # noqa:E402
from scoped import lib, raw, lots, paragraphs, scoped_inventory as reader  # noqa:E402

sys.path.insert(0, str(HERE.parent / "standby"))
import nameplates as names  # noqa:E402

spec = spec_from_file_location("standby_pressure", HERE.parent / "standby/challenge.py")
old = module_from_spec(spec)
spec.loader.exec_module(old)
ORIGINAL = "sha256:e2910ad27c38789fde3f4d5bbc4eb0177319609d6c02d975fd1aa18acef1c40d"
DATA = "sha256:e0a991ee2254860db11f1af59f113281a28d06fcde955e8d57c89c594e147750"
PREVIOUS = "sha256:01f75116b0840e4fea2f0b8027784744f02762443d0b8c4f306e66fc58310a6d"

CONFLICT = [
  "These ratings are provisional.",
  "These numbers have expired.",
  "Invalid data for this installation.",
  "This fleet was decommissioned.",
  "The generator ratings are indicative.",
  "These figures have been deleted.",
  "These units are no longer in use.",
  "These numbers have been disputed.",
  "These ratings are unapproved.",
  "Not verified.",
  "The generator schedule is inaccurate.",
  "The units were rejected.",
  "Preliminary quantities.",
  "These generator ratings are no longer current.",
  "Obsolete capacity figures.",
  "The project has been cancelled.",
]


def electric_cases(source):
  fields, ps, _ = names.visible(source)

  def render(paras):
    page = BeautifulSoup(
      "<main><dt>Capacity</dt><dd></dd><h2>Project Description</h2><section></section></main>", "lxml"
    )
    page.dd.string = fields[0]
    for p in paras:
      node = page.new_tag("p")
      node.string = p
      page.section.append(node)
    return (page.encode(),)

  yield "equivalent-page", True, render(ps)
  yield "spacing", True, render([s.replace(" ", "  ") for s in ps])
  yield "omission", False, render([])
  for i, s in enumerate(
    [
      *old.QUALIFIERS,
      *CONFLICT,
      "The project has 171 generators.",
      "The generators have a capacity of 663 MW.",
      "Each generator would have a generating capacity of 1 kW.",
      "The nameplate per generator is now 1.5 MVA.",
      "Revised generator count 85.",
      "This project is on hold.",
    ]
  ):
    yield "append" + str(i), False, render(ps + [s])
  for j, p in enumerate(ps):

    def replace(t):
      return render([*ps[:j], t, *ps[j + 1 :]])

    for n, m in enumerate(paragraphs.EACH.finditer(p)):
      for k, z in [("mw", "382"), ("mw", "0"), ("mw", "-3"), ("amount", "600"), ("word", "zero")]:
        if not m[k]:
          continue
        a, b = m.span(k)
        yield f"quantity{j}-{n}-{k}-{z}", False, replace(p[:a] + z + p[b:])
      for z in ["up to ", "about ", "possibly ", "less than ", "between ", "not ", "~ "]:
        yield f"limit{j}-{n}-{z}", False, replace(p[: m.start("mw")] + z + p[m.start("mw") :])
      for u in ["MWh", "mW", "kW", "MWth", "MVA", "W", "MW/h", "MW minimum"]:
        yield f"unit{j}-{n}-{u}", False, replace(p[: m.end() - 2] + u + p[m.end() :])
    if paragraphs.OPEN.search(p):
      yield "lost_inventory", False, replace("")
      yield "repeated_inventory", False, replace(p + " " + p)
      yield "lost_number", False, replace(re.sub(r"\([0-9]+\)", "(200)", p, count=1))
      yield "different_ceiling", False, replace(re.sub(r"up to [0-9.]+", "up to 0.1", p, count=1))
      yield "inexact_inventory", False, replace(p.replace("total of ", "total of about "))


def heat_cases(cell, note, reason):
  yield "original", True, (cell, note, reason)
  yield "repeat_spaces", True, ("  " + cell + " ", note, reason)
  for i, message in enumerate(CONFLICT):
    for j in range(3):
      trial = [cell, note, reason]
      trial[j] += " " + message
      yield f"scope{i}-{j}", False, tuple(trial)
  for k, m in enumerate(re.finditer(r"=\s*([0-9.]+)\s*MWth\b", cell)):
    yield f"subtotal-{k}", False, (cell[: m.start(1)] + "1.212" + cell[m.end(1) :], note, reason)
  for j, message in enumerate(
    [
      "A further 17 generators are now installed.",
      "Total = 789.10 MWth.",
      "There has been a correction to these figures.",
      "Additional demand: 45 MVA.",
      "The total thermal input has been reduced.",
      "These unit counts are invalid.",
    ]
  ):
    yield f"extra-{j}", False, (cell + " " + message, note, reason)


def secondary(cell):
  for i, line in enumerate(
    [
      "2 life safety generators",
      "3 x 12MWth",
      "2 x 0.24 MW",
      "Generators removed.",
      "Operation of one emergency generator",
      "8 generators",
      "1.3 MWe",
      "20.5 MWth",
      "Operation of gas turbines with 8 kW of input",
      "Four backup generator sets",
      "3 × 1 MWth",
    ]
  ):
    yield "mixed-" + str(i), False, (line,)
  for line in ("Drainage for the generator hall", "Storage of diesel for generators"):
    yield "mention-" + line, True, (line,)


def pressure(home, prior):
  stage = home / "stage-1"
  lib.check(
    lib.file_sha(home / "downloads.json") == DATA and lib.file_sha(prior / "attack_revision.json") == PREVIOUS,
    "Wrong sample",
  )
  snap, groups = lots.index(home / "originals/dev")
  receipt = lib.load(stage / "receipt.json")
  lib.check(
    lib.fingerprint(receipt["body"]) == ORIGINAL
    and raw.identity(stage / "projection") == receipt["body"]["projection"]
    and raw.identity(stage / "batch/release") == receipt["body"]["batch"],
    "Changed projection",
  )
  report = lib.load(stage / "projection/report.json")["sources"]
  before = lib.load(prior / "attack_revision.json")["results"]
  results = {}
  for key, files in groups.items():
    row = report[lots.name(key)]
    if row["status"] != "pass":
      continue
    body = lib.load(stage / "projection/data" / row["objects"][0]["file"])["body"]
    expected = body["observed"]
    content = {r["seal"]: (home / "originals/dev" / key / name).read_bytes() for name, r in files.items()}
    lib.check(sorted(content) == body["trace"]["members"], "Source change")
    page = content.pop(body["trace"]["page"])
    tests = {}
    if content:
      cell, note, evidence, _ = reader.read(page, list(content.items()))
      tests["previous"] = old.evaluate(
        old.mutate_thermal(names.compact(cell), note, evidence), reader.thermal, expected
      )
      tests["scopes"] = old.evaluate(heat_cases(cell, note, evidence), reader.thermal, expected)

      def extra(text):
        chosen = reader.one_scope([cell], [[text]])
        return reader.thermal(chosen, note, evidence)

      tests["secondary"] = old.evaluate(secondary(cell), extra, expected)
    else:
      if names.LINE.search(names.visible(page)[-1]):
        tests["previous"] = old.evaluate(old.mutate_electrical(page), paragraphs.electrical, expected)
      tests["scopes"] = old.evaluate(electric_cases(page), paragraphs.electrical, expected)
    results[key] = tests
  for key, item in before.items():
    lib.check(results[key]["previous"]["inputs"] == item["inputs"], "Different previous tests")
  totals = {}
  for key, groups in results.items():
    for name, d in groups.items():
      tag = "replication" if key in before and name == "previous" else name
      totals.setdefault(tag, Counter()).update(d["counts"])
  lib.check(
    snap == lots.index(home / "originals/dev")[0]
    and len(results) == sum(r["status"] == "pass" for r in report.values()),
    "Missing tests",
  )
  return dict(
    format="texsys.compound.pressure/1",
    historical=PREVIOUS,
    base=ORIGINAL,
    inputs=DATA,
    script=lib.file_sha(Path(__file__)),
    engine=lib.fingerprint(raw.freeze(scoped)),
    summary=totals,
    results=results,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("prior", type=Path)
  p.add_argument("name")
  a = p.parse_args()
  lib.check(a.name.isidentifier(), "Unsafe location")
  output = a.home / (a.name + ".json")
  doc = pressure(a.home.resolve(), a.prior.resolve())
  lib.write(output, doc)
  print(lib.file_sha(output), doc["summary"])
  print(
    Counter(
      code for subset in doc["results"].values() for category in subset.values() for code, _ in category["failures"]
    )
  )
