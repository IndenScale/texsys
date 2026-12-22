"""Blind replay of new contract identities with the original scoring, policy and model closure."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import joined_study as studybook  # noqa:E402
from model_books import check, read, file_sha, save, c, paired, pack, policies, units  # noqa:E402


def prepare(home, stage, stamp, target, policy):
  outcome, reg = studybook.reopen(home, stage, policy, stamp)
  root = home / ("validated-" + stage)
  root.mkdir(exist_ok=True)
  release = studybook.locate(home, stage) / "batch/release"
  records, packets = units(outcome, release)
  tier = release / "harbor/primary"
  links = paired.register(tier) if packets else dict(bindings={})
  check(
    links["bindings"].keys() == packets.keys()
    and all(links["bindings"][k]["contract"] == records[k]["contract"] for k in packets),
    "Trial drift",
  )
  check(reg["controls"] == paired.settings(c.proof), "Changed study settings")
  doc = dict(
    format="texsys.corridor.trial/2",
    protocol=policy,
    method=file_sha(Path(__file__)),
    study=stamp,
    units=records,
    links=links,
  )
  out = root / "input.json"
  if target:
    check(file_sha(out) == target and read(out) == doc, "Study drift")
  else:
    print(save(out, doc), len(records), len(packets), flush=True)
  return reg, root, packets, tier, links


def audit(home, stage, trial, study, policy):
  reg, root, packets, source, links = prepare(home, stage, study, trial, policy)
  check(packets, "No eligible trials")
  models = root / "model"
  dest = root / "audit"
  check(not dest.exists(), "Choose a fresh review folder")
  controls = reg["controls"]
  result, checks = paired.analyze(
    source,
    dest,
    models / stage,
    controls,
    links,
    stage,
    packets,
    c.judge,
    lambda r: policies(r, reg["common"]),
    dict(protocol=policy, manifest=trial, settings=reg["common"]),
  )
  summary = paired.results(result["actions"])
  print({k: (v["passed"], v["optimal"]) for k, v in summary["summary"].items()}, flush=True)
  repeated = paired.enriched.verify_controls(checks)
  archives = {}
  for folder, name in [(models, "transfer-23b-model-" + stage), (dest / "harbor", "texsys-harbor-v23b-" + stage)]:
    filename = name + ".tar.gz"
    seal = archives[name] = pack(folder, dest / filename)
    with TemporaryDirectory(dir=root) as tmp:
      check(pack(folder, Path(tmp) / filename) == seal, "Unstable publication")
  check(prepare(home, stage, study, trial, policy)[4] == links, "Operation changed")
  info = dict(
    format="texsys.corridor.controls/1",
    protocol=policy,
    archives=archives,
    inputs=trial,
    engine=paired.enriched.engine(),
    groups={stage: result},
    results={stage: summary},
    standalone=repeated,
  )
  token = save(dest / "review.json", info)
  paired.enriched.verified(dest / "review.json", token)
  print(token, repeated, flush=True)


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("stage", choices=studybook.prior.SPLITS)
  parser.add_argument("action", choices=("prepare", "run", "audit"))
  parser.add_argument("--study", required=True)
  parser.add_argument("--trial")
  parser.add_argument("--policy", required=True)
  args = parser.parse_args()
  home = args.home.resolve()
  if args.action == "prepare":
    prepare(home, args.stage, args.study, None, args.policy)
    return
  check(args.trial, "Missing published source")
  if args.action == "run":
    reg, root, _, source, links = prepare(home, args.stage, args.study, args.trial, args.policy)
    check(links["bindings"], "No eligible trials")
    paired.execute(source, root / "model" / args.stage, reg["controls"], links, c.proof)
    return
  audit(home, args.stage, args.trial, args.study, args.policy)


if __name__ == "__main__":
  main()
