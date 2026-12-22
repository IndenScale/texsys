"""Extend a verified notice run. Preserve original jobs, ambiguous and infeasible scopes, and every first ruling."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "sizing")]
import sizing  # noqa: E402
from binding import ROOT, fingerprint, file_sha  # noqa: E402
from intake import write  # noqa: E402
from material import separate, discover  # noqa: E402
from controls import check  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from declarations import supplement  # noqa: E402
from edition import emit, make  # noqa: E402

VERSION = "texsys.capacity.review/1"
pipeline = sizing.pipeline


def freeze():
  names = "capacity_proof.py patterns.py declarations.py procurement.py restock.py quality_grade.py graded_cli.py edition.py regrade.py".split()
  return dict(
    format=VERSION,
    baseline=sizing.freeze(),
    components={str((HERE / k).relative_to(ROOT)): file_sha(HERE / k) for k in names},
  )


def regenerate(unit, folder, first, engine):
  old = load(first / "result.json")
  check(old["source"] == unit.signature, "Source change")
  info = dict(source=unit.signature, old=old["admission"], decisions={}, errors={})
  packages = {}
  try:
    if unit.log:
      raise Outside("unexpected observation")
    data, extra = supplement(unit.source.read())
  except Outside as exc:
    check(old["read"] == "indeterminate", "Unexpected loss of a readable input")
    return dict(info, read="indeterminate", status="indeterminate", reason=str(exc)), packages
  check(data["source"] == unit.source.seal, "Stale evidence")
  write(folder / "claims.json", data)
  info["read"] = "pass"
  for kind, claim in data["claims"].items():
    prior = old["tasks"].get(kind, {})
    if prior.get("status") == "pass":
      origin = load(first / kind / "job.json")
      recipe = origin[1]["recipe"]
      lineage = origin[1]["source"]
      check(
        claim["status"] == "pass" and all(recipe["observed"][k] == v for k, v in claim["observed"].items()),
        "Previous input changed",
      )
      check(
        lineage["seal"] == data["source"] and lineage["evidence"] == fingerprint(load(first / kind / "trace.json")),
        "Previous claim changed",
      )
    elif kind == "reserve" and extra and claim["status"] == "pass":
      origin = None
      recipe = dict(field="capacity", family=kind, observed=claim["observed"], study=sizing.CHOICES[kind])
      evidence = dict(document=unit.source.seal, observations=claim["evidence"])
      lineage = dict(
        origin="urn:" + unit.source.seal,
        seal=unit.source.seal,
        extractor=engine,
        facts=fingerprint(recipe["observed"]),
        evidence=fingerprint(evidence),
      )
      write(folder / "derived.json", evidence)
    else:
      info["errors"][kind] = claim.get("supplement") or claim.get("reason") or prior.get("reason", "missing_basis")
      continue
    details, bundle = make(unit.key, recipe, lineage, origin)
    if not bundle:
      info["errors"][kind] = details
      continue
    details["cohort"] = "retained" if origin else "delta"
    info["decisions"][details["family"]] = details
    tag = details["tag"]
    write(folder / (tag + ".json"), bundle)
    packages[tag] = bundle
  info["status"] = "pass" if packages else "indeterminate"
  if old["admission"] == "pass":
    check(bool(packages), "Regressed a qualified source")
  return info, packages


def verify_prior(source, previous, receipt, sheet, revision):
  root = sizing.checked(source, previous, receipt, sheet, revision)
  if load(root / "summary.json")["admission"].get("error"):
    raise ValueError("Prior internal error")
  return root


def build(source, previous, pin, out, sheet, revision, expected=None):
  t0 = perf_counter()
  for x in [source, previous] + ([sheet] if sheet else []):
    separate(x, out)
  pipeline.valid_out(out)
  version = freeze()
  engine = fingerprint(version)
  if expected and expected != engine:
    raise ValueError("Changed review engine")
  first = verify_prior(source, previous, pin, sheet, revision)
  units, entries = discover(source)
  earlier = load(first / "catalog.json")
  check(set(units) == set(earlier["subjects"]), "Unexpected source pool")
  timing = dict(inputs_ms=pipeline.milliseconds(t0), per_source={})
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "bundle"
    root = stage / "release"
    write(root / "version.json", version)
    write(root / "inputs.json", entries)
    docs = {}
    materials = {}
    reps = {}
    index = {}
    lanes = {k: {} for k in ("retained", "delta")}
    for name, unit in sorted(units.items()):
      start = perf_counter()
      entry, packets = regenerate(unit, root / "parts" / name, first / "parts" / name, engine)
      docs[name] = entry
      check(set(packets).isdisjoint(materials), "Repeated exercise")
      materials.update(packets)
      timing["per_source"][name] = pipeline.milliseconds(start)
    expected_names = set(earlier["tasks"])
    # Preserve all original representatives, even if a new entry precedes them lexicographically.
    for lane in ("retained", "delta"):
      for name, v in sorted(docs.items()):
        for family, info in v["decisions"].items():
          if info["cohort"] != lane:
            continue
          key = info["tag"]
          stamped = materials[key]["job"]
          rep = reps.setdefault((family, info["identity"]), key)
          index[key] = dict(
            entry=name, contract=info["contract"], identity=info["identity"], representative=rep, group=lane
          )
          if lane == "retained":
            before = earlier["tasks"][key]
            check(
              before["representative"] == rep and before["contract"] == info["contract"] == stamped[1]["digest"],
              "Reclassification",
            )
            expected_names.remove(key)
          if key == rep:
            lanes[lane][key] = materials[key]
    check(not expected_names and set(index) == set(materials), "Missing or extra scope")
    issue = dict(engine=engine, format=VERSION, prior=pin, subjects=docs, tasks=index)
    write(root / "report.json", issue)
    start = perf_counter()
    receipts = {}
    for lane, subset in lanes.items():
      if subset:
        old = first / "harbor/primary" if lane == "retained" else None
        receipts[lane] = emit(root / lane / "primary", subset, fingerprint(issue), old)
    timing["delivery_ms"] = pipeline.milliseconds(start)
    summary = dict(
      sources=len(units),
      read=sum(d["read"] == "pass" for d in docs.values()),
      eligible=sum(d["status"] == "pass" for d in docs.values()),
      instances=len(materials),
      classes=len(reps),
      prior=pin,
      lanes={k: len(v) for k, v in lanes.items()},
      roots=receipts,
      types=dict(Counter(m["job"][1]["variant"] for m in materials.values())),
      at_bound=sum(v["attained"] for d in docs.values() for v in d["decisions"].values()),
    )
    write(root / "summary.json", summary)
    verify_prior(source, previous, pin, sheet, revision)
    check(freeze() == version and discover(source)[1] == entries, "Sources updated during review")
    seal = pipeline.identity(root)
    timing["total_ms"] = pipeline.milliseconds(t0)
    write(stage / "timing.json", timing)
    write(stage / "receipt.json", dict(engine=engine, content=seal, clock=file_sha(stage / "timing.json")))
    pipeline.valid_out(out)
    stage.rename(out)
  return dict(summary, content=seal, engine=engine, elapsed_ms=timing["total_ms"])


def trusted(out, pin):
  root = out / "release"
  x = load(out / "receipt.json")
  if (
    not pin
    or out.is_symlink()
    or pin != pipeline.identity(root)
    or pin != x["content"]
    or x["clock"] != file_sha(out / "timing.json")
    or load(root / "version.json") != freeze()
    or x["engine"] != fingerprint(freeze())
  ):
    raise ValueError("Stale review")
  return root


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("mode", choices=["build", "verify", "freeze"])
  for k in ("source", "previous", "out"):
    p.add_argument(k, type=Path, nargs="?")
  p.add_argument("--original")
  p.add_argument("--pin")
  p.add_argument("--catalog", type=Path)
  p.add_argument("--catalog-pin")
  a = p.parse_args()
  if a.mode == "freeze":
    print(fingerprint(freeze()))
    raise SystemExit()
  if not all((a.source, a.previous, a.out, a.original)):
    p.error("Source, previous receipts, destination and --original required")
  s, r, o = [v.absolute() for v in (a.source, a.previous, a.out)]
  if a.mode == "build":
    result = build(s, r, a.original, o, a.catalog, a.catalog_pin, a.pin)
  else:
    trusted(o, a.pin)
    with TemporaryDirectory(dir=o.parent) as temp:
      result = build(s, r, a.original, Path(temp) / "rebuild", a.catalog, a.catalog_pin)
    check(result["content"] == a.pin, "Review mismatch")
    trusted(o, a.pin)
  print(json.dumps(result, sort_keys=True))
