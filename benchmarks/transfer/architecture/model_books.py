"""Run paired blind policies for all unique published corridor demands and audit with the frozen judge."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import transfer_books as sourcebook  # noqa:E402
from transfer_books import check, read, file_sha, save, c, paired  # noqa:E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa:E402

POLICY = "sha256:c57e2061e6dbaf017a0a455fde4b3a75bf970f240b851d1f189fcad396023389"


def policies(rule, common):
  largest = len(c.catalog(rule["study"])) - 1
  quantities = rule["observed"]["populations"]
  plans = dict(constant=common, all_three=dict(plan=[[largest] * 3, *[c.thirds(n) for _, n in quantities]]))
  for kind, kwargs in (
    ("nominal", {"robust": False}),
    ("area_only", {"mass": False}),
    ("mass_only", {"area": False}),
    ("normal_only", {"retention": False}),
  ):
    plan, _ = c.minimum(rule, **kwargs)
    check(plan, "Relaxation infeasible")
    plans[kind] = plan
  return plans


def units(study, source):
  entries = {}
  packets = {}
  for book, book_info in study["groups"].items():
    for claim in book_info["claims"].values():
      if "task" not in claim:
        continue
      name = claim["task"]
      path = source / "parts" / claim["subject"] / "packet.json"
      p = read(path)
      check(
        p["name"] == name and p["profile"]["recipe"]["observed"] == claim["facts"] and name not in entries,
        "Unlinked exercise",
      )
      entries[name] = dict(
        book=book, form=claim["form"], representative=claim["representative"], contract=p["profile"]["digest"]
      )
      if name == claim["representative"]:
        packets[name] = p
  check(len(entries) == study["summary"]["tasks"] and len(packets) == study["summary"]["classes"], "Incomplete panel")
  check(
    all(
      entries[item["representative"]]["form"] == item["form"] and item["representative"] in packets
      for item in entries.values()
    ),
    "Unknown representative",
  )
  return entries, packets


def prepare(home, stage, pin, expected):
  study = sourcebook.reopen(home, stage, POLICY, pin)
  reg = read(home / "method.json")
  root = home / ("trial-" + stage)
  root.mkdir(exist_ok=True)
  release = sourcebook.release(home, stage) / "batch/release"
  entries, packets = units(study, release)
  tier = release / "harbor/primary"
  links = paired.register(tier) if packets else {"bindings": {}}
  check(
    links["bindings"].keys() == packets.keys()
    and all(links["bindings"][name]["contract"] == entries[name]["contract"] for name in packets),
    "Trial mismatch",
  )
  manifest = dict(
    format="texsys.corridor.trial/1",
    method=file_sha(Path(__file__)),
    protocol=POLICY,
    study=pin,
    units=entries,
    links=links,
  )
  path = root / "input.json"
  if expected:
    check(file_sha(path) == expected and read(path) == manifest, "Changed trial")
  else:
    print(save(path, manifest), len(entries), len(packets), flush=True)
  return reg, root, packets, tier, links


def audit(home, stage, trial, study):
  reg, root, packets, source, links = prepare(home, stage, study, trial)
  check(packets, "No eligible trials")
  models = root / "model"
  dest = root / "audit"
  check(not dest.exists(), "Choose a fresh review folder")
  controls = reg["model"]
  result, checks = paired.analyze(
    source,
    dest,
    models / stage,
    controls,
    links,
    stage,
    packets,
    c.judge,
    lambda r: policies(r, reg["baseline"]),
    dict(protocol=POLICY, manifest=trial, settings=reg["baseline"]),
  )
  summary = paired.results(result["actions"])
  print({k: (v["passed"], v["optimal"]) for k, v in summary["summary"].items()}, flush=True)
  repeated = paired.enriched.verify_controls(checks)
  archives = {}
  for folder, name in [(models, "transfer-23-model-" + stage), (dest / "harbor", "texsys-harbor-v23-" + stage)]:
    filename = name + ".tar.gz"
    seal = archives[name] = pack(folder, dest / filename)
    with TemporaryDirectory(dir=root) as tmp:
      check(pack(folder, Path(tmp) / filename) == seal, "Unstable publication")
  check(prepare(home, stage, study, trial)[4] == links, "Operation changed")
  info = dict(
    format="texsys.corridor.controls/1",
    protocol=POLICY,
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
  parser.add_argument("stage", choices=sourcebook.SPLITS)
  parser.add_argument("action", choices=("prepare", "run", "audit"))
  parser.add_argument("--study", required=True)
  parser.add_argument("--trial")
  args = parser.parse_args()
  home = args.home.resolve()
  if args.action == "prepare":
    prepare(home, args.stage, args.study, None)
    return
  check(args.trial, "Missing published source")
  if args.action == "run":
    reg, root, _, source, links = prepare(home, args.stage, args.study, args.trial)
    check(links["bindings"], "No eligible trials")
    paired.execute(source, root / "model" / args.stage, reg["model"], links, c.proof)
    return
  audit(home, args.stage, args.trial, args.study)


if __name__ == "__main__":
  main()
