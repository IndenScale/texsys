"""Attach external corpus proofs to every study. Case files never set their own verdict or quality bound."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STUDY = ROOT / "benchmarks/transfer"
ARCHIVE = STUDY / "evidence"
sys.path[:0] = [str(ROOT / "src"), str(STUDY), str(ROOT / "tools/environment_factory")]
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.environments.contracts import compile_contract  # noqa: E402
from texsys.environments.diagnostics import compose  # noqa: E402
from texsys.evidence import canonical_json_digest as fingerprint  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from intake import encode  # noqa: E402
from observations import reconcile  # noqa: E402
from adjudicate import judge  # noqa: E402
from mapping import require, readings, rationale, schedule, RULE, UNITS  # noqa: E402

BATCHES = {
  "M": "native/dev-m2",
  "N": "native/test-n",
  "V51": "mlsystems/paired51",
  "V60": "mlsystems/paired60",
  "V61": "mlsystems/paired61",
}
VALID_ID = re.compile(r"[A-Z][0-9]{2,6}")
VALID_KIND = re.compile(r"(?:diagnose-)?(?:fabric|transfer|thermal|fixture)(?:-\d{2,4})?")


def read_study_data(root):
  measure = load(ARCHIVE / "measure-v5.json")["runs"]["v5"]
  cohorts = {key: (key, v) for key, v in measure["receipts"].items()}
  cohorts.update({key: (folder, load(ARCHIVE / "transfer-6" / (key + ".json"))) for key, folder in BATCHES.items()})
  materials = {}
  folders = {}
  first = {}
  for group, (subdir, expected) in cohorts.items():
    base = root / subdir
    report = load(base / "report.json")
    rows = report["subjects"]
    semantic = {
      k: {f: v for f, v in row.items() if not f.endswith("_ms") and not (group in ("M", "N") and f == "native_s")}
      for k, row in rows.items()
    }
    require(
      report["semantic_digest"] == expected["semantic_digest"] == fingerprint(semantic), "Untrusted study " + group
    )
    if group in ("M", "N"):
      sources = load(STUDY / "native/sources.json")["subjects"]
    elif group.startswith("V"):
      sources = load(STUDY / "structured/sources.json")["subjects"]
    else:
      sources = load(base / "material.json")["subjects"]
    for code, row in sorted(rows.items()):
      require(VALID_ID.fullmatch(code), "Untrusted source path")
      original = sources[code]
      meta = original["system"] if group.startswith("V") else original
      source = meta.get("origin") or meta.get("locator") or ""
      scope = "structured" if group.startswith("V") else ("board" if group in ("M", "N") else meta["source"])
      title = row["label"] if row["label"] != code else (meta.get("path") or code).split("/")[-1]
      keys = sorted(row["tasks"]) if row["stage"] == "verified" else []
      item = dict(
        label=title,
        source=source,
        seal=meta.get("seal"),
        kind=scope,
        disposition=row["stage"],
        blockers=row["blockers"],
        tasks=keys,
        split=meta.get("split") or ("dev" if group in ("M", "V51") else "external"),
        details={
          k: row[k]
          for k in (
            "native",
            "drc",
            "classified",
            "contacts",
            "placed",
            "shape",
            "comparison",
            "fields",
            "allocation_supported",
            "local_probe",
            "extensions",
            "observations",
          )
          if k in row
        },
      )
      if group.startswith("V") and original.get("run"):
        item["details"]["log"] = {k: v for k, v in original["run"].items() if k in ("complete", "seal", "origin")}
      if code in materials:
        require(fingerprint(materials[code]) == fingerprint(item), "Inconsistent repeat " + code)
        continue
      materials[code] = item
      first[code] = group
      for variant in keys:
        require(VALID_KIND.fullmatch(variant), "Variant outside recipe catalog")
        folders[code + "/" + variant] = (base / code / variant, row["tasks"][variant])
  old = load(root / "release5/index.json")
  new = load(root / "release6/index.json")
  for doc, n in [(old, 5), (new, 6)]:
    proof = load(ARCHIVE / f"transfer-{n}/dataset.json")
    require(fingerprint(doc) == proof["index"], "Bad corpus seal")
  entries = old["examples"] | new["examples"]
  require(
    entries.keys() == folders.keys()
    and len(materials) == measure["total"] + sum(g["total"] for g in new["groups"].values()),
    "Incomplete archive",
  )
  for key, (path, identity) in folders.items():
    row = entries[key]
    m = materials[path.parent.name]
    require(
      row["contract"] == identity and row["source"] == m["seal"] and row["origin"] == m["source"],
      "Disconnected evidence " + key,
    )
  classes = {
    k: (measure["equivalents"].get(k, k) if k in old["examples"] else v["representative"]) for k, v in entries.items()
  }
  require(
    len(set(classes.values())) == new["total"] and all(classes.get(first) == first for first in classes.values()),
    "Noncanonical class",
  )
  costs = {}
  programs = {}
  for version in (5, 6):
    group = ARCHIVE / f"transfer-{version}"
    quality = load(group / "quality.json")["tasks"]
    runs = load(group / "program-transfer.json")["tasks"]
    require(quality.keys() == runs.keys(), "Different study sizes")
    for k, trial in runs.items():
      val = quality[k]
      require(k in folders and val["contract"] == trial["contract"] == folders[k][1], "Stale comparator")
      if k in costs:
        require(
          costs[k]["candidate"] == val["candidate"] and programs[k]["status"] == trial["status"], "Repeat differs"
        )
      else:
        costs[k] = val
        programs[k] = trial
  require(costs.keys() == folders.keys(), "Missing proof")
  return materials, first, folders, classes, costs, programs


def compute(contract, design):
  result = evaluate(contract, encode(design))
  independently = judge(contract["recipe"], design)
  require((independently is not None) == bool(result["reward"]), "Independent feasibility mismatch")
  if result["issue"] is None:
    reconcile(contract["recipe"], design, result)
  if result["reward"]:
    require(result["quality"]["value"] == independently, "Independent quality mismatch")
  require(all(c["rule"] in RULE and c["unit"] in UNITS for c in result["checks"]), "Unknown measure")
  return result


def project(key, where, materials, classes, proof, run, root):
  path, seal = where
  code, variant = key.split("/")
  item = materials[code]
  data = load(path.parent / "source.json")
  lineage = data["lineage"]
  require(lineage["seal"] == item["seal"] and lineage["origin"] == item["source"], "Bad source")
  require(all(fingerprint(data[name]) == lineage[name] for name in ("evidence", "facts")), "Unbound facts")
  if variant.startswith("diagnose-"):
    parent = variant.removeprefix("diagnose-")
    previous = load(path.parent / parent / "reference.json")
    contract = compose(parent, data["facts"], lineage, previous)
  else:
    contract = compile_contract(variant, data["facts"], lineage)
  require(
    contract["digest"] == seal and fingerprint(contract) == fingerprint(load(path / "contract.json")), "Stale contract"
  )
  kind = contract["recipe"]["family"]
  solutions = {}
  ledgers = {}
  for name, status in [("initial", "fail"), ("reference", "pass"), ("alternative", "pass"), ("best", "pass")]:
    if name == "best":
      location = (
        root / ("quality6" if item["kind"] in ("board", "structured") else "quality-5") / "better" / key / "design.json"
      )
      if not location.exists():
        location = path / "reference.json"
    else:
      location = path / (name + ".json")
    design = load(location)
    result = compute(contract, design)
    require(status == result["status"], "Wrong baseline state")
    solutions[name] = design
    ledgers[name] = result
  best = ledgers["best"]
  initial = ledgers["initial"]
  require(
    proof["candidate"] == best["candidate"] and proof["best"] == best["quality"]["value"] >= proof["lower"],
    "Unverified bound",
  )
  require(
    all(ledgers[name]["quality"]["value"] == proof[name] for name in ("reference", "alternative")), "Comparison drift"
  )
  program = run["status"]
  raw_program = None
  if program != "action_error":
    candidate = (
      root / ("reuse-6" if item["kind"] in ("board", "structured") else "reuse-5") / "candidates" / key / "design.json"
    )
    raw_program = load(candidate)
    actual = compute(contract, raw_program)
    require(
      actual["status"] == program and actual["digest"] == run["score"] and actual["candidate"] == run["candidate"],
      "Changed model score",
    )
    solutions["program"] = raw_program
    ledgers["program"] = actual
  table = schedule(contract["recipe"], solutions["best"]["plan"], data["evidence"], readings(best))
  initial_errors = Counter(x["rule"] for x in initial["checks"] if x["status"] != "pass")
  return dict(
    key=key,
    equivalent=classes[key],
    label=item["label"],
    family=kind,
    contract=contract,
    source=data,
    proof={n: v for n, v in proof.items() if n != "seconds"},
    simulations=solutions,
    assessments=ledgers,
    program=dict(status=program, solution=run["solution"]),
    conflicts=dict(initial_errors),
    schedule=table,
    calculations=rationale(contract["recipe"], solutions["best"]["plan"], best),
  )
