"""Verify original support studies and frozen responses, measure simplified policies and prepare offline Harbor trials."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from freeze import lab, trusted, DEV, ASSEMBLY, MOVE  # noqa: E402
from policies import baseline  # noqa: E402
from fixture_paths import fingerprint, write, file_sha  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from scored_runs import cohort  # noqa: E402
from enriched import engine, verify_controls  # noqa: E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa: E402

FROZEN = "sha256:689f5cc60c637c2fb5380bf1e4f6ca02b5726383e34d4bec7bf343e1fc9697fb"
FIRST = "sha256:5f84b71478eb4d0e834bfa2bc39bfeb95d45b257b99e76a52e442aa458cdb21e"
MATERIAL = "sha256:025171da3e00a2f804d6f8384ec084eee5fbdaf09bb8bfc7ca23ab93ff4c8cfe"
SHIFT = "sha256:b1e72b9eb9ca324a2a5893685547d66bb8ffdcdcf90feec9bdb0b27b7068aa95"
BRANCHES = {
  "dev": ("dev-b", "dev", DEV, ASSEMBLY, "shift-b", MOVE),
  "first": ("first", "reserve", FIRST, MATERIAL, "shift-first", SHIFT),
}


def snapshot(work, group):
  folder, split, pin, material, translation, test = BRANCHES[group]
  root = lab.trusted(work / folder, pin)
  manifest = work / ("project-" + split + ".json")
  movement = work / (translation + ".json")
  lab.check(file_sha(manifest) == material and file_sha(movement) == test, "Original pairing drift")
  inventory = lab.inventory(work / "intake" / split)[1]
  lab.check(inventory == load(root / "inputs.json"), "Material changed")
  rows = {f"{code}/{n}": item["seal"] for code, row in inventory.items() for n, item in row["files"].items()}
  lab.check(rows == {k: z["seal"] for k, z in load(manifest)["entries"].items()}, "Raw registry mismatch")
  report = load(root / "report.json")
  results = load(movement)
  lab.check(
    results["dataset"] == pin
    and set(results["counts"]) <= {"same", "blocked"}
    and results["counts"]["same"] == len(report["tasks"]),
    "Translation changed decision",
  )
  return root, report


def main(work, out):
  lab.check(not out.exists(), "Preserve completed evaluations")
  policy = trusted(work, FROZEN)
  meta = dict(method=file_sha(HERE / "policies.py"), fit=policy["control"], frozen=FROZEN)
  groups = {}
  probes = []
  production = {}
  for group in BRANCHES:
    root, report = snapshot(work, group)
    packets = {
      k: load(root / "parts" / v["code"] / "packet.json")
      for k, v in report["tasks"].items()
      if k == v["representative"]
    }
    row, batch = cohort(
      work / "agent",
      out,
      group,
      root / "harbor/primary",
      policy["model"],
      packets,
      lab.statics.judge,
      lambda r: baseline(r, policy["control"]),
      meta,
    )
    adapter = row["parents"]["program"]
    lab.check(
      adapter["adapter"] == file_sha(HERE / "program_trial.py")
      and adapter["instrument"] == file_sha(HERE.parent / "compute/Containerfile"),
      "Different inference tool",
    )
    groups[group] = row
    production[group] = load(root / "summary.json")
    probes.extend(batch)
    items = list(row["actions"].values())
    print(
      group,
      len(items),
      [
        (k, sum(a[k]["rewards"]["reward"] for a in items), sum(a[k]["rewards"]["at_bound"] for a in items))
        for k in items[0]
      ],
      flush=True,
    )
  print("standalone", len(probes), flush=True)
  standalone = verify_controls(probes)
  for group in groups:
    snapshot(work, group)
  trusted(work, FROZEN)
  release = pack(out / "harbor", out / "texsys-harbor-v10.tar.gz")
  traces = pack(work / "agent", out / "transfer10-model.tar.gz")
  scripts = [HERE / "evaluate.py", HERE.parent / "scored_runs.py", HERE.parent / "intake/shipment.py"]
  report = dict(
    format="texsys.fixture.review/1",
    original=BRANCHES,
    freeze=FROZEN,
    program={str(p.relative_to(lab.ROOT)): file_sha(p) for p in scripts},
    engine=engine(),
    version=fingerprint(lab.freeze()),
    standalone=standalone,
    groups=groups,
    production=production,
    delivery=release,
    traces=traces,
  )
  write(out / "campaign.json", report)
  print(standalone, release, traces, file_sha(out / "campaign.json"))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("work", type=Path)
  cli.add_argument("out", type=Path)
  args = cli.parse_args()
  main(args.work.resolve(), args.out.resolve())
