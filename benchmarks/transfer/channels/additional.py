"""Publish and audit one paired trial for each newly eligible measurement problem."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import channel_study as s  # noqa:E402
from channel_study import read, save, seal, check, v22, grouped, fingerprint, VERSION  # noqa:E402
import power_study as ps  # noqa:E402
from power_study import paired  # noqa:E402

PRIOR = "sha256:5ff1b7c4fd2f834619290b499d72ab23bf0e23ed43dad0d73b5c2b0b016a8963"
EXTENSION = "sha256:4f6d5e55d46675bc234d7c82a4e14ac57bd416c90463779306e1081f5dfd149d"
ROSTER = {
  "first": [
    "sha256:8f0d4729c0f443db08f7b458676bc788bae3f458635b9b617a166a31d189807a",
    "sha256:d300f1e839bdb76de12f37dd2c7e978b5c8bb4bb8db64a217158e7bcbc792702",
  ],
  "second": [
    "sha256:2631c4eba708fb1fb6af377c7217d76af3324e4018526563fc4aa537343e6a69",
    "sha256:7c6a7904b45d9f5f4c5f8148f21b0805b1c07a15464b4c2ee22e4f268b342686",
  ],
  "archived": [None, "sha256:0f5c273239587d85bae7aef68febbde152e2d0fcdd189b493209bde21adf922b"],
}


def select(home):
  history = home.parent / "power20"
  entries = {}
  info = {}
  for key, (baseline, current) in ROSTER.items():
    prev = None
    if baseline:
      initial = history / (key + "-a/study.json")
      check(seal(initial) == baseline, "Changed baseline")
      prev = read(initial)
    root = home / (key + "-observed")
    doc = root / "compiled/study.json"
    check(seal(doc) == current and read(doc)["registration"] == EXTENSION, "Changed new cohort")
    for code, item in read(doc)["releases"].items():
      if not item["groups"]:
        continue
      path = root / "compiled" / code
      grouped.trusted(v22, root / "inputs" / code, path, item["content"])
      for group, r in item["groups"].items():
        if r["current"] != "pass" or (prev and prev["releases"][code]["groups"][group]["current"] == "pass"):
          continue
        bucket = "additional" if prev else "external"
        representatives = entries.setdefault(bucket, {})
        index = info.setdefault(bucket, {})
        packet = read(path / "batch/release/parts" / r["subject_id"] / "packet.json")
        ident = packet["name"]
        check(ident == r["task"] and ident not in index, "Unknown or repeated name")
        # Keep different provenance and observations. One task is executed per identical decision set.
        rep = representatives.setdefault(r["form"], packet)
        check(
          rep["certificate"]["proof"]["masks"] == packet["certificate"]["proof"]["masks"]
          and rep["certificate"]["proof"]["value"] == packet["certificate"]["proof"]["value"],
          "Unequal equivalent tasks",
        )
        index[ident] = dict(
          parent=current, release=code, scope=group, contract=r["contract"], form=r["form"], representative=rep["name"]
        )
  return info, {k: {p["name"]: p for p in rows.values()} for k, rows in entries.items()}


def panel(home, stamp=None):
  check(fingerprint(s.source_batch.freeze(v22)) == VERSION, "Different evaluator")
  reg = ps.registration(home.parent / "power20", PRIOR)
  check(paired.settings(v22.proof) == reg["controls"], "Different controls")
  info, batches = select(home)
  cases = {}
  root = home / "campaign"
  root.mkdir(exist_ok=True)
  for k, packets in batches.items():
    tier = root / k / "primary"
    if not tier.exists():
      ps.driver.local.delivery.bundle(
        tier,
        list(packets.values()),
        VERSION,
        project=v22.SCOPE["project"],
        version=v22.SCOPE["version"],
        title=v22.SCOPE["title"],
        kernel=v22.kernel,
        checker=v22.proof,
        instruction=v22.prompt,
      )
    cases[k] = paired.register(tier)
    check(
      cases[k]["bindings"].keys() == packets.keys()
      and all(cases[k]["bindings"][name]["contract"] == v["profile"]["digest"] for name, v in packets.items()),
      "Unbound trial",
    )
  index = dict(
    format="texsys.channels.trials/1",
    method=seal(Path(__file__)),
    source=EXTENSION,
    prior=PRIOR,
    sets=info,
    cases=cases,
  )
  if stamp:
    check(seal(root / "input.json") == stamp and read(root / "input.json") == index, "Changed campaign")
  else:
    print(save(root / "input.json", index), {k: len(v) for k, v in batches.items()}, flush=True)
  return reg, index, batches


def trial(home, op, stamp):
  if op == "prepare":
    panel(home)
    return
  check(stamp, "Require a published manifest")
  reg, entries, batches = panel(home, stamp)
  model = home / "paired"
  dest = home / "audit"
  rule = reg["policies"]["session"]
  if op == "review":
    check(not dest.exists(), "Choose a fresh output")
  records = {}
  checks = []
  summaries = {}
  for group, packets in batches.items():
    tier = home / "campaign" / group / "primary"
    links = entries["cases"][group]
    if op == "run":
      paired.execute(tier, model / group, reg["controls"], links, v22.proof)
      continue
    result, probes = paired.analyze(
      tier,
      dest,
      model / group,
      reg["controls"],
      links,
      group,
      packets,
      v22.judge,
      lambda r: ps.policies(r, rule),
      dict(protocol=EXTENSION, manifest=stamp, settings=rule),
    )
    checks.extend(probes)
    records[group] = result
    sums = summaries[group] = paired.results(result["actions"])
    print(group, {k: (v["passed"], v["optimal"]) for k, v in sums["summary"].items()}, flush=True)
  if op == "run":
    return
  repeated = paired.enriched.verify_controls(checks)
  archives = {}
  for src, name in ((model, "transfer-22-model"), (dest / "harbor", "texsys-harbor-v22")):
    token = archives[name] = ps.pack(src, dest / (name + ".tar.gz"))
    with TemporaryDirectory(dir=home) as tmp:
      check(ps.pack(src, Path(tmp) / (name + ".tar.gz")) == token, "Different archive")
  check(panel(home, stamp)[1] == entries, "Changed before closing")
  info = dict(
    format="texsys.channel.controls/1",
    protocol=EXTENSION,
    archives=archives,
    inputs=stamp,
    engine=paired.enriched.engine(),
    groups=records,
    results=summaries,
    standalone=repeated,
  )
  token = save(dest / "review.json", info)
  paired.enriched.verified(dest / "review.json", token)
  print(token, repeated, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("operation", choices=("prepare", "run", "review"))
  p.add_argument("--pin")
  a = p.parse_args()
  trial(a.home.resolve(), a.operation, a.pin)
