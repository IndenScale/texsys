"""Compare direct and computational submissions on every representative, without provenance tokens."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "src"), str(HERE.parent), str(ROOT / "tools/environment_factory/sizing")]
import visible_model as runner  # noqa:E402
import comparison  # noqa:E402
import adjudicate  # noqa:E402

check = runner.active.check
seal = runner.seal
read = adjudicate.load
MODEL = "Qwen4-35B-A3B-oQ8e"
PANEL = "sha256:af8d4006c05e7614f2744518feec6685812ca93e685040f7651286ff1ae0722b"
REGISTRATION = "sha256:a9eb3b1b8f087576b4f21a3e7ae847a59aac836624e2fa4dabfd28f7dbfaf43d"
PIN = "sha256:c214ba87d10d216a059fac83370cbb7d8c0675de7e1db4d5f1e436d43bf68142"


def calculate(recipe, design):
  if recipe["family"] in ("recovery", "reserve"):
    return comparison.calculate(recipe, design)
  return adjudicate.judge(recipe, design)


def releases(home):
  report = home / "first-report.json"
  check(
    seal(report) == PANEL and seal(home / "blinded.json") == REGISTRATION and seal(home / "first/receipt.json") == PIN,
    "Unpinned materials",
  )
  d = read(report)
  check(d["receipt"] == PIN and d["protocol"] == REGISTRATION, "Verdict drift")
  work = home / "first/run/work"
  packets = {}
  all_codes = set()
  for row in d["tasks"].values():
    if row["task"] != row["representative"]:
      continue
    p = work / row["package"]
    tier = p.parent.parent
    check(
      p.name not in all_codes
      and read(p / "tests/contract.json")["digest"] == row["contract"]
      and seal(p / "environment/public/record.json") == row["public"],
      "Unbound model environment",
    )
    all_codes.add(p.name)
    _, _, view = runner.binding(p)
    key = tier.relative_to(work).as_posix().replace("/", "-")
    batch = packets.setdefault(
      key,
      dict(
        root=tier.relative_to(work).as_posix(),
        dataset=seal(tier / "dataset.toml"),
        certified=row["quality_certificate"],
        tasks={},
      ),
    )
    check(
      batch["root"] == tier.relative_to(work).as_posix() and batch["certified"] == row["quality_certificate"],
      "Different scoring policies",
    )
    batch["tasks"][p.name] = dict(family=row["family"], novel=not row["seen_form"], contract=row["contract"], **view)
  check(len(all_codes) == d["summary"]["packages"], "Missing representative task")
  for entry in packets.values():
    check(set(entry["tasks"]) == {p.name for p in (work / entry["root"] / "tasks").iterdir()}, "Unexpected materials")
    check(len(set(t["observation"] for t in entry["tasks"].values())) == len(entry["tasks"]), "Observation collision")
  return dict(
    format="texsys.portfolio.model/1",
    registration=REGISTRATION,
    study=PANEL,
    model=MODEL,
    scripts=runner.code_pins(sys.modules[__name__]),
    independent={p.name: seal(p) for p in [Path(comparison.__file__), Path(adjudicate.__file__)]},
    environments=packets,
  )


def run(home, out, expected):
  setup = releases(home)
  path = out / "selection.json"
  check(expected == runner.active.fingerprint(setup), "Model configuration changed")
  if path.exists():
    check(read(path) == setup, "Model run changed")
  else:
    runner.base.write(path, setup)
  for key, batch in sorted(setup["environments"].items()):
    source = home / "first/run/work" / batch["root"]
    dest = out / key
    if not dest.exists():
      runner.run(source, dest, MODEL, sys.modules[__name__])
    result = read(dest / "run.json")
    check(
      result["manifest"] == batch["dataset"]
      and result["scripts"] == setup["scripts"]
      and result["model"] == MODEL
      and result["temperature"] == 0
      and result["max_turns"] == 3
      and result["max_tokens"] == 3072,
      "Wrong model protocol",
    )
    for action in ("direct", "program"):
      rows = result["results"][action]
      check(rows.keys() == batch["tasks"].keys(), "Interrupted trial")
      for name, r in rows.items():
        record, instruction, bindings = runner.binding(source / "tasks" / name)
        check(all(r[k] == v == batch["tasks"][name][k] for k, v in bindings.items()), "Input changed")
        runner.active.prompt_chain(
          MODEL,
          runner.base.PROTOCOL if action == "direct" else runner.program.POLICY,
          record,
          instruction,
          dest / action,
          r,
        )
      print(key, action, dict(Counter(r["reward"] for r in rows.values())), seal(dest / "run.json"), flush=True)
  check(releases(home) == setup, "Post-run materials changed")


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("out", type=Path)
  parser.add_argument("--pin")
  args = parser.parse_args()
  if args.pin:
    run(args.home.resolve(), args.out.resolve(), args.pin)
  else:
    setup = releases(args.home.resolve())
    print(runner.active.fingerprint(setup), json.dumps({k: len(v["tasks"]) for k, v in setup["environments"].items()}))
