"""Rebuild disjoint Harbor tracks from an externally pinned multi-study receipt and recheck the entire corpus."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools/environment_factory")]
os.environ.update(HARBOR_DISABLE_TELEMETRY="1", HARBOR_ALLOW_TELEMETRY="0", LITELLM_LOCAL_MODEL_COST_MAP="true")

import challenge  # noqa: E402
import construct  # noqa: E402
from intake import read_study  # noqa: E402
from harbor_pack import inventory, materialize, put, source_cases  # noqa: E402
from measure import ProblemClasses  # noqa: E402
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.evidence import canonical_json_digest as fingerprint, file_digest  # noqa: E402
from texsys.strict_json import load  # noqa: E402

MEASURE = HERE / "evidence" / "measure-v5.json"
TRACKS = ("primary", "diagnostics")


def require(condition, why):
  if not condition:
    raise ValueError(why)


def same(left, right):
  return fingerprint(left) == fingerprint(right)


def pinned_batch(path, seal, manifests):
  require(path.is_dir() and not path.is_symlink(), "Study directory")
  release = load(path / "freeze.json")
  report = load(path / "report.json")
  require(fingerprint(release) == report["frozen"] == seal["frozen"], "Unpinned generator")
  require(seal["semantic_digest"] == report["semantic_digest"], "Unpinned study")
  for name, digest in release["generator"].items():
    src = ROOT / name
    require(
      src.resolve().is_relative_to(ROOT) and not src.is_symlink() and file_digest(src) == digest,
      "Generator drift " + name,
    )
  previous = release["previous"]
  study = manifests[previous["cohort"]]
  require(file_digest(study / "pages.sha256") == previous["pages"], "Raw document receipts")
  if previous.get("retrieval"):
    require(file_digest(study / "retrieval.json") == previous["retrieval"], "Retrieval drift")
  for key, name in [("protocol", "protocol.md"), ("extension", "generality.md")]:
    require(file_digest(HERE / name) == previous[key], "Experiment drift")
  subjects, _ = read_study(study)
  require(
    same(load(path / "material.json")["subjects"], subjects), "Acquisition record differs from the frozen sources"
  )
  require(subjects.keys() == report["subjects"].keys(), "Dropped products")
  selection = "all" if study == HERE else "external"
  for code, row in report["subjects"].items():
    require(row["label"] == subjects[code]["label"], "Wrong label " + code)
    if selection == "external":
      require(subjects[code]["split"] == "external", "Unexpected split")
    if row["stage"] != "verified":
      continue
    require(subjects[code]["seal"] and row["tasks"] and not row["blockers"], "Unresolved subject " + code)
    require((path / code).resolve().parent == path.resolve(), "Bad study path")
  return report, subjects, selection


def certify(path, profile, oracle, record):
  recipe = profile["recipe"]
  alternate = load(path / "alternative.json")
  require(same(construct.solve(recipe), oracle) and same(construct.variant(recipe), alternate), "Witness drift")
  require(same(challenge.broken(recipe, oracle), record["initial"]), "Stale initial state")
  qa = challenge.test(profile, oracle, alternate, evaluate)
  require(
    same(qa, load(path / "qa.json")) and qa and all(expected == actual for expected, actual in qa.values()),
    "Adversarial controls differ",
  )
  return Counter(a for a, b in qa.values())


def collect(parent, edition):
  measurements = load(edition)["runs"]["v5"]
  eq = measurements["equivalents"]
  manifests = {file_digest(f): f.parent for f in [HERE / "sources.json", *sorted(HERE.glob("*/sources.json"))]}
  seen = {}
  presentations = {}
  blocked = {}
  jobs = {}
  counts = Counter()
  groups = ProblemClasses()
  for batch, receipt in sorted(measurements["receipts"].items()):
    require(re.fullmatch(r"[a-z0-9-]+", batch), "Untrusted batch path")
    root = parent / batch
    report, subjects, selection = pinned_batch(root, receipt, manifests)
    for code, row in report["subjects"].items():
      content = fingerprint([subjects[code], {k: v for k, v in row.items() if not k.endswith("_ms")}])
      require(seen.setdefault(code, content) == content, "Conflicting repeat " + code)
      if row["stage"] == "verified":
        presentations[code] = subjects[code]
      else:
        blocked[code] = row["stage"]
    for entry in source_cases(root, receipt["semantic_digest"], selection=selection):
      name, profile, record, oracle, cases = entry
      code = record["code"]
      variant = profile["variant"]
      key = code + "/" + variant
      require(
        re.fullmatch(r"(?:diagnose-)?(?:fixture|fabric|thermal|transfer)(?:-[0-9]{2,4})?", variant),
        "Task identity",
      )
      require(name == key.lower().replace("/", "-"), "Task ID mismatch")
      where = root / code / variant
      require(where.resolve() == where, "Symlink in task")
      require(all(profile["source"][k] == subjects[code][k] for k in ("origin", "seal")), "Source binding " + key)
      require(same(load(where / "contract.json"), profile), "A type or value has changed")
      audited = certify(where, profile, oracle, record)
      if key in jobs:
        require(same(jobs[key], entry), "Repeat disagrees " + key)
        continue
      counts.update(audited)
      jobs[key] = entry
  # The archived representative order stays fixed even when the run directories are moved.
  require(
    set(eq) <= jobs.keys() and all(target in jobs and target not in eq for target in eq.values()), "Invalid aliases"
  )
  aliases = {}
  for key in sorted(jobs, key=lambda x: (x in eq, x)):
    match = groups.add(key, jobs[key][1]["recipe"])
    if match != key:
      aliases[key] = match
  require(aliases == eq, "Independent graph classes disagree")
  require(len(jobs) == measurements["tasks"] and len(groups.problems) == measurements["distinct"], "Incomplete cohort")
  require({f"{k}/{k}": v for k, v in counts.items()} == measurements["observations"], "Control totals differ")
  require(
    len(presentations) == measurements["verified"] and len(presentations) + len(blocked) == measurements["total"],
    "Denominator drift",
  )
  index = {
    "format": "texsys.transfer.dataset/1",
    "measurement": file_digest(edition),
    "source_count": len(presentations) + len(blocked),
    "verified": len(presentations),
    "withheld": blocked,
    "controls": dict(counts),
    "variants": len(jobs),
    "classes": len(groups.problems),
    "examples": {},
  }
  for key, (name, profile, record, oracle, cases) in sorted(jobs.items()):
    target = aliases.get(key, key)
    index["examples"][key] = {
      "representative": jobs[target][0],
      "contract": profile["digest"],
      "origin": profile["source"]["origin"],
      "source": profile["source"]["seal"],
      "track": "diagnostics" if record["kind"] == "diagnose" else "primary",
    }
  return index, [jobs[k] for k in sorted(jobs) if k not in aliases]


def issue(dest, index, selected):
  dest.mkdir(parents=True, exist_ok=False)
  proof = fingerprint(index)
  sizes = {}
  for track in TRACKS:
    qa = materialize(dest / track, selected, proof, track, "5.0.0")
    sizes[track] = len(qa)
    require(set(qa) == {v["representative"] for v in index["examples"].values() if v["track"] == track}, "Wrong track")
  put(dest / "index.json", index)
  require(sum(sizes.values()) == index["classes"], "Lost classes")
  return sizes


def release(action, parent, out, measure=MEASURE):
  index, selected = collect(parent.resolve(), measure)
  if action == "build":
    out.parent.mkdir(parents=True, exist_ok=True)
    require(not out.exists() and not out.is_symlink(), "New dataset directory required")
    with TemporaryDirectory(dir=out.parent) as tmp:
      staged = Path(tmp) / "release"
      issue(staged, index, selected)
      require(not out.exists() and not out.is_symlink(), "Destination changed")
      staged.rename(out)
  with TemporaryDirectory() as tmp:
    expected = Path(tmp) / "expected"
    sizes = issue(expected, index, selected)
    generated = inventory(expected)
    require(inventory(out) == generated, "Dataset differs from independent rebuild")
  return {
    "fingerprint": fingerprint(generated),
    "files": sum(v is not None for v in generated.values()),
    "index": fingerprint(index),
    "tasks": sizes,
    "all_controls": index["controls"],
    "manifests": {k: file_digest(out / k / "dataset.toml") for k in TRACKS},
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("action", choices=("build", "verify"))
  parser.add_argument("parent", type=Path)
  parser.add_argument("output", type=Path)
  args = parser.parse_args()
  print(json.dumps(release(args.action, args.parent, args.output), sort_keys=True, indent=2))
