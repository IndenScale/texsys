"""Commit the preassigned product pool, controlled studies and test runners before opening the reserve folders."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from policies import lab, fit, fingerprint  # noqa: E402
from project import CATALOG, DOWNLOADS, BEFORE  # noqa: E402
from enriched import engine as harbor  # noqa: E402
from texsys.strict_json import load  # noqa: E402

DEV = "sha256:0708eac775f3eb3fa10969497405e382ee9a4f173100536974e4f9b249ef497c"
ASSEMBLY = "sha256:e6a8307a851af7857da3261204915a981e427a9c56b0fb77e82a167fcc822864"
MOVE = "sha256:242c56822ec20781a13f3414cdcf5defd6da24e98d81ef37022c607addfe4b75"


def identity(work):
  files = [
    HERE / k
    for k in (
      "protocol.md",
      "rules.md",
      "obtain.py",
      "project.py",
      "companion.py",
      "invariance.py",
      "policies.py",
      "freeze.py",
      "program_trial.py",
    )
  ]
  files.extend(
    [
      lab.HERE / "test_fixture.py",
      lab.ROOT / "benchmarks/engineering/evaluate_model.py",
      HERE.parent / "program.py",
      HERE.parent / "compute/Containerfile",
      HERE.parent / "intake/panel.json",
      HERE.parent / "sources.json",
    ]
  )
  pool = load(work / "pool.json")
  grouped = {}
  for k, v in pool["records"].items():
    grouped.setdefault(v["split"], set()).add(v["family"])
  lab.check(set(grouped) == {"dev", "reserve"} and grouped["dev"].isdisjoint(grouped["reserve"]), "Overlapping series")
  lab.check(
    lab.file_sha(work / "pool.json") == CATALOG
    and lab.file_sha(work / "project-dev.json") == ASSEMBLY
    and lab.file_sha(work / "shift-b.json") == MOVE,
    "Acquisition drift",
  )
  for folder, seal in DOWNLOADS.items():
    lab.check(lab.file_sha(work / folder / "receipt.json") == seal, "Pairing registry drift")
  release = lab.trusted(work / "dev-b", DEV)
  lab.check(load(release / "inputs.json") == lab.inventory(work / "intake/dev")[1], "Dev material drift")
  lab.check(load(work / "old-dev.json")["engine"] == BEFORE, "Prior engine drift")
  model = fit(release)
  version = lab.freeze()
  return dict(
    format="texsys.fixture.experiment/1",
    engine=fingerprint(version),
    policy=version,
    development=DEV,
    baseline=BEFORE,
    movement=MOVE,
    protocol={str(p.relative_to(lab.ROOT)): lab.file_sha(p) for p in files},
    runner=harbor(),
    control=model,
    source=CATALOG,
    materials=ASSEMBLY,
    downloads=DOWNLOADS,
    model=dict(id="Qwen4-35B-A3B-oQ8e", max_tokens=3072, temperature=0, max_turns=3, thinking_requested=False),
    splits={k: len(v) for k, v in grouped.items()},
  )


def trusted(work, pin):
  target = work / "freeze.json"
  lab.check(lab.file_sha(target) == pin and load(target) == identity(work), "Untrusted version or scope")
  return load(target)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--expect")
  a = p.parse_args()
  if a.expect:
    result = trusted(a.work, a.expect)
  else:
    lab.check(not (a.work / "intake/reserve").exists(), "Holdout already materialized")
    result = identity(a.work)
    lab.write(a.work / "freeze.json", result)
  print(
    lab.file_sha(a.work / "freeze.json"), result["engine"], result["control"]["triple"], result["control"]["passes"]
  )
