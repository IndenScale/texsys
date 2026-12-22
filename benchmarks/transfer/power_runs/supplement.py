"""Re-run a locked acquisition refinement over the complete panel. Preserve all prior contract outcomes."""

from __future__ import annotations
from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import companions as extra  # noqa:E402
import measurements as sample  # noqa:E402
import acquisition as refined  # noqa:E402
from measurements import check, seal, save, read, grouped, source_batch, fingerprint  # noqa:E402
import phase_boundary as audit  # noqa:E402

VERSION = "sha256:fdebc3feefee632d70ea048d6fb3ba5d19a1026d46fc0e70e0e8d429da6deb6a"
CAPTURES = {
  "dev": "sha256:81e1589c61b3613af8ff36bc47393c48f06013dda1be59a0d7dd9d7f4149a9be",
  "first": "sha256:3eadc538c9285615cd11f28a1f034ade76e144b153a30865018e978d497fed84",
}
FIRST = {
  "dev": "sha256:181c1fa9580fbb5068ed51d75f653a1ee5aa063613cd71b3fe6e234e631c9e32",
  "first": "sha256:8f0d4729c0f443db08f7b458676bc788bae3f458635b9b617a166a31d189807a",
}


def inputs(home, phase, baseline, capture):
  parent = home / (phase + "-a")
  ext = home / ("extra-" + phase)
  check(seal(parent / "study.json") == baseline and seal(ext / "companions.json") == capture, "Initial releases differ")
  original = read(parent / "study.json")
  joined = read(ext / "companions.json")
  check(
    joined["base"] == baseline
    and joined["registration"] == extra.PARENT
    and joined["method"] == seal(Path(extra.__file__))
    and joined["phase"] == original["split"] == phase,
    "Inconsistent material",
  )
  placement = sample.population(home, phase)
  check(joined["inputs"].keys() == {k for k, v in placement.items() if v[0]["subjects"]}, "Release mismatch")
  for code, record in joined["inputs"].items():
    raw = original["releases"][code]
    grouped.trusted(sample.driver, home / "inputs" / code, parent / code, raw["content"])
    check(
      record["base"] == raw["content"] and record["entries"] == grouped.index(ext / code)[0]["entries"],
      "Unbound sources",
    )
    previous = grouped.index(home / "inputs" / code)[0]["entries"]
    helpers = {k: dict(seal=m["seal"], bytes=m["bytes"]) for k, m in record["files"].items() if "seal" in m}
    check(previous.keys().isdisjoint(helpers) and previous | helpers == record["entries"], "Replaced primary source")
  return placement, original, joined


def compare_first(old, new):
  changed = []
  recovered = []
  retained = []
  for key, row in old["groups"].items():
    current = new[key]
    check(all(row[k] == current[k] for k in ("subject", "identity", "prior", "runs")), "Membership drift")
    if current["current"] != row["current"]:
      changed.append(key)
    if row["current"] == "pass":
      check(
        current["current"] == "pass"
        and all(row[k] == current[k] for k in ("form", "measurement", "observation", "selected", "ready", "trace_ids")),
        "Existing decisions changed",
      )
      retained.append(key)
    if row["current"] != "pass" and current["current"] == "pass":
      check(
        row["issues"].get("meter_factor_disagrees") and current["inputs"] == row["inputs"] + 2 * row["runs"],
        "Unexplained admission",
      )
      recovered.append(key)
  check(changed == recovered, "Changes outside the stated correction")
  return dict(held=retained, eligible=recovered)


def build(home, phase, baseline, capture, sign):
  check(fingerprint(source_batch.freeze(refined)) == VERSION, "Unpinned parser")
  collection, original, joined = inputs(home, phase, baseline, capture)
  root = home / ("sum-" + phase)
  folder = root / "compiled"
  source = root / "inputs"
  folder.mkdir(exist_ok=True, parents=True)
  source.mkdir(exist_ok=True, parents=True)
  all_rows = {}
  for code, (meta, history, receipt) in collection.items():
    old = original["releases"][code]
    info = all_rows[code] = dict(materials=receipt, prior=history, groups={})
    if not meta["subjects"]:
      continue
    additional = joined["inputs"][code]
    raw = source / code
    if not raw.exists():
      shutil.copytree(home / ("extra-" + phase) / code, raw, symlinks=True)
    check(grouped.index(raw)[0]["entries"] == additional["entries"], "Augmented raw inputs changed")
    dest = folder / code
    if not dest.exists():
      grouped.build(refined, raw, dest, VERSION)
    content = read(dest / "receipt.json")["content"]
    grouped.trusted(refined, raw, dest, content)
    with TemporaryDirectory(dir=folder) as tmp:
      new = grouped.build(refined, raw, Path(tmp) / "other", VERSION)
      check(content == new["content"], "Different repeated content")
    settings = deepcopy(meta)
    for path, member in additional["files"].items():
      if "seal" in member:
        group, name = path.split("/", 1)
        settings["subjects"][group]["files"][name] = [member["path"], member["oid"]]
    ledger, times = sample.breakdown(dest, raw, settings, {k: v["prior"] for k, v in old["groups"].items()}, refined)
    checks = compare_first(old, ledger)
    summary = sample.counts(list(ledger.values()))
    info.update(
      groups=ledger,
      summary=summary,
      timing=times,
      content=content,
      seal=seal(dest / "receipt.json"),
      cold_equal=True,
      correspondence=checks,
      raw_report=seal(dest / "projection/report.json"),
      extra=additional["summary"],
    )
    print(code, summary["groups"], summary["verified"], len(checks["eligible"]), summary["blockers"], flush=True)
  all_cases = [v for row in all_rows.values() for v in row["groups"].values()]
  summary = sample.counts(all_cases)
  check(
    summary["groups"] == original["summary"]["groups"]
    and summary["runs"] == original["summary"]["runs"]
    and summary["files"]
    == original["summary"]["files"] + sum(d["summary"]["materialized"] for d in joined["inputs"].values()),
    "Changed denominator",
  )
  result = dict(
    format="texsys.power.supplement/1",
    split=phase,
    baseline=baseline,
    method=seal(Path(__file__)),
    registration=sign,
    engine=VERSION,
    previous=original["previous"],
    sources=original["sources"],
    raw_declarations=original["raw_declarations"],
    support=capture,
    summary=summary,
    releases=all_rows,
  )
  receipt = save(folder / "study.json", result)
  print(receipt, summary, flush=True)
  return receipt


def test(home, phase, token):
  path = home / ("sum-" + phase)
  audit.main(path, path / "compiled", token, path / "checked.json", refined, VERSION)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("op", choices=("build", "verify"))
  p.add_argument("phase", choices=FIRST)
  p.add_argument("--expected")
  args = p.parse_args()
  root = args.work.resolve()
  if args.op == "build":
    build(root, args.phase, FIRST[args.phase], CAPTURES[args.phase], None)
  else:
    test(root, args.phase, args.expected)
