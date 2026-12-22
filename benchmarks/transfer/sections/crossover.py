"""Counterfactual replay on two immutable development releases. No resampling or model selection."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from followup import DEV, ENGINE, check, scoped, lots, seal, load, write, fingerprint, raw  # noqa:E402
from stability import STAGES, active, program, checked, essential  # noqa:E402

OLD = ["stage-1", "sha256:e2910ad27c38789fde3f4d5bbc4eb0177319609d6c02d975fd1aa18acef1c40d"]
RUN = "sha256:0c10974f7a1d9213b511e398f4aa2efdcde5cfc6857fe6402396db615aa5ef2a"


def read(home, config, model):
  dataset = checked(home / config[0], config[1])
  data, meta = lots.scored_runs.traces(home / model, "dev", dataset, lots.MODEL)
  tasks = {}
  for interface in STAGES:
    root, cases = data[interface]
    settings = load(root / "run.json")
    direct = interface == "direct"
    protocol = program.base.PROTOCOL if direct else program.POLICY
    check(
      settings["protocol" if direct else "policy"] == protocol
      and settings["runner"] == seal(Path(program.base.__file__ if direct else program.__file__)),
      "Runner changed",
    )
    for key, row in cases.items():
      task = dataset / "tasks" / key
      record = load(task / "environment/public/record.json")
      profile = load(task / "tests/contract.json")
      cert = load(task / "tests/certificate.json")
      text = (task / "instruction.md").read_text()
      check(
        profile["digest"] == record["contract"] and profile == load(task / "environment/public/contract.json"),
        "Unattached record",
      )
      equiv = active.fingerprint(active.view(record, text, key))
      if direct:
        check(equiv not in tasks, "Multiple tasks per public observation")
        tasks[equiv] = dict(id=key, profile=profile, certificate=cert, observed=record, runs={})
      check(tasks[equiv]["id"] == key, "Unmatched interface")
      turns = active.prompt_chain(settings["model"], protocol, record, text, root, row)
      candidate, hard, grade, trace = lots.scored_runs.submission(scoped.judge, task, profile, cert, row, root)
      tasks[equiv]["runs"][interface] = dict(
        request=turns[0]["request"],
        response=turns[0]["response"],
        candidate=candidate,
        turns=len(turns),
        chain=fingerprint(turns),
        submitted=trace["original_index"],
        result=lots.scored_runs.tagged(hard, grade),
      )
  return tasks, meta


def compare(home):
  check(seal(home / "review-01/campaign.json") == RUN, "Changed main run")
  a, first = read(home, OLD, "preview-agent")
  b, final = read(home, DEV, "agent")
  check(
    a and a.keys() == b.keys() and first["program"]["image"] == final["program"]["image"], "Incompatible experiments"
  )
  engines = [load(home / k[0] / "projection/engine.json") for k in (OLD, DEV)]
  check(engines[1] == raw.freeze(scoped) and fingerprint(engines[1]) == ENGINE, "Current driver changed")
  early = engines[0]["domain"]["dependencies"]["support"]
  names = [k for k in early if k.startswith("tools/environment_factory/sections/")]
  check(names and all(early[n] == seal(home / "early" / Path(n).name) for n in names), "Unpinned prototype")
  rows = {}
  stats = Counter()
  per = {label: {mode: Counter() for mode in STAGES} for label in ["prototype", "final"]}
  for group in sorted(a):
    x, y = a[group], b[group]
    check(
      x["profile"]["runtime"] == y["profile"]["runtime"] and x["profile"]["recipe"] == y["profile"]["recipe"],
      "Problem changed",
    )
    fields = [k for k in x["observed"] if x["observed"][k] != y["observed"][k]]
    out = dict(fields=sorted(fields), previous=x["id"], current=y["id"], runs={})
    for mode in STAGES:
      results = {}
      for label, left, right in (("prototype", x, y), ("final", y, x)):
        old = left["runs"][mode]
        hard, grade = scoped.judge(right["profile"], right["certificate"], old["candidate"])
        cross = lots.scored_runs.tagged(hard, grade)
        check(essential(cross) == essential(old["result"]), "Source identity affected verdict")
        results[label] = dict(old, candidate=fingerprint(old["candidate"]), alternate=cross["decision"])
        per[label][mode].update(
          dict(n=1, passed=int(hard["reward"]), optimal=grade["rewards"]["at_bound"], turns=old["turns"])
        )
        stats["transferred"] += 1
        stats["turns"] += old["turns"]
      same = {
        field: results["prototype"][field] == results["final"][field] for field in ("request", "response", "candidate")
      }
      same["status"] = results["prototype"]["result"]["status"] == results["final"]["result"]["status"]
      stats.update({"changed_" + k: int(not v) for k, v in same.items()})
      stats["pairs"] += 1
      out["runs"][mode] = dict(**results, equal=same)
    rows[group] = out
  return dict(
    format="texsys.observation.cross/1",
    main=RUN,
    previous=OLD,
    current=DEV,
    inputs=[first, final],
    versions=lots.programs(scoped, [Path(__file__), Path(active.__file__)]),
    stages=per,
    counts=stats,
    groups=rows,
  )


def run(home):
  out = compare(home)
  out["archives"] = {}
  with TemporaryDirectory(dir=home) as tmp:
    for stem, label in (("preview-agent", "original"), ("stage-1", "prototype"), ("early", "earlier-code")):
      n = "transfer17-" + label + ".tar.gz"
      m = lots.pack(home / stem, Path(tmp) / n)
      if (home / n).exists():
        check(seal(home / n) == m["archive"], "Changed archive")
      else:
        (Path(tmp) / n).rename(home / n)
      out["archives"][n] = m
  path = home / "crossover.json"
  if path.exists():
    check(load(path) == out, "Different replay")
  else:
    write(path, out)
  print(seal(path), out["counts"], out["stages"])


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("home", type=Path)
  run(cli.parse_args().home.resolve())
