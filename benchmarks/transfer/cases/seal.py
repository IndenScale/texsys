"""Seal the first external transfer protocol, immutable runs and all fixed policies."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from policies import fit, batches, local, load  # noqa: E402
import stock  # noqa: E402
import pace  # noqa: E402
from stage import source, scopes, POOL, ENGINE  # noqa: E402
from enriched import engine  # noqa: E402
from audit import controls  # noqa: E402

check = batches.check
file_sha = local.file_sha
DEV = "sha256:245c5e7142a402bea83a679fc5028df8ad4be93acde228f3ed1aea6890854b5a"
BEFORE = "sha256:9eb63ca7d0bf2fb4f9cf856a50a7edd451755bdf779ab1be43c41e93986df428"
SHIFT = "sha256:1071e6b1d865dba72f64f79a1e7872930959c99a0ab74d5ec617aa373200a26a"
MODEL = dict(id="Qwen4-35B-A3B-oQ8e", max_tokens=3072, max_turns=3, temperature=0)


def prior(work, split, pin=None):
  index = source(work)
  report = work / ("baseline-" + split + ".json")
  if pin:
    check(file_sha(report) == pin, "Changed baseline")
  data = load(report)
  inputs = work / ("input-" + split)
  expected = scopes(index, split)
  check(
    data["groups"] == expected
    and data["engine"] == ENGINE
    and data["pool"] == POOL
    and data["script"] == file_sha(HERE / "stage.py"),
    "Changed raw population",
  )
  old = local.lab.trusted(work / ("before-" + split), data["report"]["content"])
  entries = load(old / "inputs.json")
  check(entries == local.lab.inventory(inputs)[1] and entries.keys() == expected.keys(), "Changed scopes")
  for tag, row in expected.items():
    items = entries[tag]["files"]
    check(
      {Path(n).name: index[row["product"]]["entries"][n]["seal"] for n in row["files"]}
      == {k: v["seal"] for k, v in items.items()},
      "Changed download",
    )
  return file_sha(report)


def snapshot(work, folder, split, pin):
  root = batches.trusted(stock, work / folder, pin)
  inputs = work / ("input-" + split)
  check(load(root / "inputs.json") == batches.discover(inputs)[1], "Product files changed")
  return root


def identity(work):
  baseline = prior(work, "dev", BEFORE)
  root = snapshot(work, "dev-a", "dev", DEV)
  check(
    file_sha(work / "ch-a.json") == SHIFT
    and load(work / "ch-a.json")["version"] == file_sha(HERE / "challenge_stock.py"),
    "Changed challenge",
  )
  methods = [
    HERE / f
    for f in (
      "method.md",
      "acquire.py",
      "stage.py",
      "challenge_stock.py",
      "seal.py",
      "policies.py",
      "instrument.py",
      "pace.py",
    )
  ]
  methods.extend(
    [
      stock.HOME / "test_stock.py",
      HERE.parent / "program.py",
      HERE.parent / "compute/Containerfile",
      HERE.parent / "scored_runs.py",
      HERE.parent / "intake/shipment.py",
      HERE.parent.parent / "engineering/evaluate_model.py",
    ]
  )
  runs = {}
  for k in ("direct", "code"):
    folder = work / "agent" / ("dev-" + k)
    controls(root / "harbor/primary", folder)
    runs[k] = file_sha(folder / "run.json")
  protocols = {str(p.relative_to(local.ROOT)): file_sha(p) for p in methods}
  return dict(
    format="texsys.imaging.trial/1",
    pool=POOL,
    dev=DEV,
    baseline=baseline,
    previous=ENGINE,
    translated=SHIFT,
    policy=protocols,
    engine=local.fingerprint(batches.freeze(stock)),
    model=MODEL,
    prior_runs=runs,
    runner=engine(),
    control=fit(root),
    fixed=pace.train(pace.tasks(root)),
  )


def trusted(work, pin):
  f = work / "freeze.json"
  check(file_sha(f) == pin and identity(work) == load(f), "First experiment no longer reproducible")
  return load(f)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--expect")
  a = p.parse_args()
  work = a.work.resolve()
  f = work / "freeze.json"
  if not a.expect:
    check(not f.exists() and not (work / "first").exists(), "Do not replace an unblinded policy")
    out = identity(work)
    local.write(f, out)
  else:
    out = trusted(work, a.expect)
  print(file_sha(f), out["engine"], out["control"]["passes"], out["fixed"]["examined"])
