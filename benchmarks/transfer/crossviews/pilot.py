"""Materialize one blind trial for each held-out test program, audit actions and prepare official replay."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import enrollment as e  # noqa:E402
from enrollment import check, ledger, file_sha, save, indexed, paired  # noqa:E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa:E402

POLICY = "sha256:4d996902d09416e522d3452636da0af457c9511f099878e9ad46137435379c5d"
LOCAL = indexed.local


def cohort(home, stage, pin):
  conditions = e.verify(home, POLICY)
  loc = home / (stage + "-pair.json")
  check(file_sha(loc) == pin, "Changed outcome")
  pair = ledger(loc)
  check(stage == pair["split"] and pair["version"] == POLICY, "Wrong experiment")
  papers = {k: e.snapshot(home, stage, k, v, POLICY) for k, v in pair["studies"].items()}
  rigid, adjusted = papers["rigid"], papers["indexed"]
  for k, original in rigid["groups"].items():
    now = adjusted["groups"][k]
    check(
      original["raw"] == now["raw"] and original["audit"] == now["audit"] and original["observed"] == now["observed"],
      "Input scope changed",
    )
    if "task" in original:
      check("task" in now and now["metrics"]["value"] <= original["metrics"]["value"], "Lost rigid solution")
  return conditions, papers


def tasks(home, study):
  reps = {}
  units = {}
  for group, row, packet in e.packets(home, study):
    ref = reps.setdefault(row["form"], packet)
    check(
      packet["certificate"]["proof"]["value"] == ref["certificate"]["proof"]["value"],
      "Inconsistent objective for identical mechanics",
    )
    units[group] = dict(form=row["form"], task=packet["name"], contract=row["contract"], representative=ref["name"])
  check(len(units) == study["summary"]["verified"] and len(reps) == study["summary"]["classes"], "Missing target")
  return units, {p["name"]: p for p in reps.values()}


def prepare(home, stage, pin, expected):
  reg, studies = cohort(home, stage, pin)
  root = home / ("trial-" + stage)
  entries, packets = tasks(home, studies["indexed"])
  source = root / "campaign" / stage / "primary"
  if not source.exists():
    LOCAL.delivery.bundle(
      source,
      list(packets.values()),
      e.ADJUSTABLE,
      project=indexed.SCOPE["project"],
      version=indexed.SCOPE["version"],
      title=indexed.SCOPE["title"],
      kernel=indexed.kernel,
      checker=indexed.proof,
      instruction=indexed.prompt,
    )
  links = paired.register(source)
  check(
    links["bindings"].keys() == packets.keys()
    and all(links["bindings"][k]["contract"] == v["profile"]["digest"] for k, v in packets.items()),
    "Unbound exercise",
  )
  manifest = dict(
    format="texsys.press.trial/1",
    protocol=POLICY,
    pair=pin,
    method=file_sha(Path(__file__)),
    units=entries,
    links=links,
  )
  path = root / "input.json"
  if expected:
    check(file_sha(path) == expected and ledger(path) == manifest, "Changed campaign")
  else:
    print(save(path, manifest), len(entries), len(packets), flush=True)
  return reg, root, packets, source, links


def audit(home, stage, trial, study):
  reg, root, packets, source, links = prepare(home, stage, study, trial)
  models = root / "model"
  dest = root / "audit"
  check(not dest.exists(), "Choose a fresh review folder")
  controls = reg["protocol"]["controls"]
  result, checks = paired.analyze(
    source,
    dest,
    models / stage,
    controls,
    links,
    stage,
    packets,
    indexed.judge,
    lambda r: e.baselines(r, reg["prior"]),
    dict(protocol=POLICY, manifest=trial, settings=reg["prior"]),
  )
  summary = paired.results(result["actions"])
  print({k: (v["passed"], v["optimal"]) for k, v in summary["summary"].items()}, flush=True)
  repeated = paired.enriched.verify_controls(checks)
  archives = {}
  for folder, name in [(models, "transfer-21-model-" + stage), (dest / "harbor", "texsys-harbor-v21-" + stage)]:
    filename = name + ".tar.gz"
    seal = archives[name] = pack(folder, dest / filename)
    with TemporaryDirectory(dir=root) as tmp:
      check(pack(folder, Path(tmp) / filename) == seal, "Unstable publication")
  check(prepare(home, stage, study, trial)[4] == links, "Operation changed")
  info = dict(
    format="texsys.dual.controls/1",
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
  parser.add_argument("stage", choices=("first", "second"))
  parser.add_argument("action", choices=("prepare", "run", "audit"))
  parser.add_argument("--pair", required=True)
  parser.add_argument("--trial")
  args = parser.parse_args()
  home = args.home.resolve()
  if args.action == "prepare":
    prepare(home, args.stage, args.pair, None)
    return
  check(args.trial, "Missing published source")
  if args.action == "run":
    reg, root, _, source, links = prepare(home, args.stage, args.pair, args.trial)
    paired.execute(source, root / "model" / args.stage, reg["protocol"]["controls"], links, indexed.proof)
    return
  audit(home, args.stage, args.trial, args.pair)


if __name__ == "__main__":
  main()
