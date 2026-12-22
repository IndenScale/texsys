"""Compile physical support decisions from one flat folder of plans or a directory of independent product folders."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

if __package__ in (None, ""):
  sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixture_paths import HERE, ROOT, FACTORY, Outside, dossier, write, file_sha, fingerprint, require
from material import regular, separate
from texsys.strict_json import load
from texsys.status import status_exit_code
import planar
import register_sheet
import webs
import statics
import tripod
import tripod_proof
import qualified
import delivery

VERSION = "texsys.fixture/1"
PIPE = dossier.pipeline
elapsed = PIPE.milliseconds
check = statics.check


def freeze():
  files = [
    HERE / v
    for v in (
      "fixture_paths.py",
      "fixture_lab.py",
      "planar.py",
      "register_sheet.py",
      "webs.py",
      "tripod.py",
      "tripod_proof.py",
      "statics.py",
      "pyproject.toml",
      "uv.lock",
    )
  ]
  files.extend(FACTORY / "delivery" / name for name in ("delivery.py", "qualified.py"))
  return dict(format=VERSION, core=PIPE.freeze(), lab={str(p.relative_to(ROOT)): file_sha(p) for p in files})


def inventory(folder):
  check(not folder.is_symlink() and folder.is_dir(), "Product folder required")
  rows = sorted(folder.iterdir())
  check(rows and len(rows) <= 1000 and all(not f.is_symlink() for f in rows), "Empty or linked folder")
  if all(f.is_file() for f in rows):
    groups = {"root": folder}
  elif all(f.is_dir() for f in rows):
    groups = {scope.name: scope for scope in rows}
  else:
    raise ValueError("Provide one folder of plans or one folder per product")
  index = {}
  total = 0
  for key, scope in groups.items():
    paths = sorted(scope.iterdir())
    check(
      len(paths) <= 32 and all(p.is_file() and not p.is_symlink() and p.stat().st_size <= planar.LIMIT for p in paths),
      "Scope contains non-regular, nested or excessive input",
    )
    check(not any(any(ord(t) < 32 for t in p) for p in (key, *[f.name for f in paths])), "Invalid path")
    entries = {p.name: dict(seal=file_sha(p), size=p.stat().st_size) for p in paths}
    total += sum(x["size"] for x in entries.values())
    check(total <= 4096 * 1024**2, "Batch byte limit")
    index[key] = dict(files=entries, scope=fingerprint(entries))
  return groups, index


def bytes_for(scope, name, entry):
  data = regular(scope / name)
  check(planar.digest(data) == entry["seal"] and len(data) == entry["size"], "Unstable source file")
  return data


def refine(sheetset, chosen, drawing, source):
  initial = webs.landmarks(drawing, sheetset, chosen)
  refined = planar.extract(source, precision=0.001)
  fine = webs.landmarks(refined, sheetset, chosen)
  require(
    [v.geometry()["unit_case"] for v in drawing.panels] == [v.geometry()["unit_case"] for v in refined.panels],
    "unstable_view_count",
  )
  by_location = {tuple(row[:2]): row for row in fine["matches"]}
  coarse = initial["matches"]
  require(len(by_location) == len(coarse), "unstable_aperture_positions")
  candidates = []
  discrepancy = []
  for row in coarse:
    x, y, gap, scan = row[:4]
    other = by_location.get((x, y))
    require(other and abs(scan - other[3]) <= 10 and abs(gap - other[2]) <= 10, "unstable_contact")
    if min(scan, other[3]) >= 900:
      candidates.append([x, y, min(gap, other[2])])
    discrepancy.append(abs(gap - other[2]))
  require(len(candidates) >= 4, "not_enough_reconciled_webs")
  evidence = dict(
    projection=initial,
    finer=fine,
    provenance=refined.report,
    sensitivity=dict(points=len(coarse), admitted=len(candidates), max_gap_delta_um=max(discrepancy, default=None)),
  )
  return candidates, evidence


def one(scope, key, filename, entry, sheets, pdfnames, files, output, engine):
  started = perf_counter()
  code = "G" + fingerprint(dict(product=key, file=filename, scope=entry["scope"]))[7:27].upper()
  origin = entry["files"][filename]
  item = dict(code=code, source=origin["seal"], stage="input", admission="indeterminate", product_release=False)
  step = {}
  try:
    source = bytes_for(scope, filename, origin)
    drawing = planar.extract(source)
    frame = drawing.panels[0].geometry()
    item.update(stage="geometry", views=len(drawing.panels), units=frame["unit_case"], apertures=frame["apertures"])
    write(output / code / "geometry.json", drawing.report)
    step["geometry_ms"] = elapsed(started)
    start = perf_counter()
    chosen = webs.match(Path(filename).stem, pdfnames, sheets, only=len(files) == 1)
    item["companion"] = entry["files"][chosen]["seal"]
    candidates, extra = refine(sheets, chosen, drawing, source)
    trace = dict(geometry=drawing.report, companion=chosen, **extra)
    write(output / code / "register.json", trace)
    item.update(stage="reconciled", sites=len(candidates), registration=extra["sensitivity"])
    observed = dict(
      sites=candidates,
      span_um=frame["span_um"],
      units=frame["unit_case"],
      pitch_um=frame["pitch_um"],
      apertures=frame["apertures"],
    )
    rule = dict(family="support", field="fixture", observed=observed, study=tripod.CONDITION)
    tripod.validate(rule)
    step["reconcile_ms"] = elapsed(start)
    start = perf_counter()
    item.update(stage="compiled")
    metadata, proof, choices = statics.admission(rule)
    item["exercise"] = metadata
    item["stage"] = "solved" if proof else "compiled"
    step["solve_ms"] = elapsed(start)
    start = perf_counter()
    lineage = dict(
      seal=entry["scope"],
      origin="urn:" + entry["scope"],
      facts=fingerprint(observed),
      evidence=fingerprint(trace),
      extractor=engine,
    )
    packet = statics.make(code, rule, lineage, proof, choices)
    write(output / code / "packet.json", packet)
    item.update(admission="pass", stage="verified", tag=packet["name"], contract=packet["profile"]["digest"])
    step["judge_ms"] = elapsed(start)
  except Outside as exc:
    item["blocker"] = str(exc)
  except (
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    ArithmeticError,
    OSError,
    MemoryError,
  ) as exc:
    item.update(admission="error", blocker=type(exc).__name__ + ":" + str(exc)[:150])
  step["total_ms"] = elapsed(started)
  return item, step


def group(scope, key, entry, work, engine):
  start = perf_counter()
  names = entry["files"]
  files = [n for n in names if n.lower().endswith(".dxf")]
  pdfnames = {n: Path(n).stem for n in names if n.lower().endswith(".pdf")}
  others = sorted(set(names) - set(files) - set(pdfnames))
  sheets = {}
  retained = {}
  receipt = dict(source=entry["scope"], other=others, papers=retained, drawings={})
  times = {}
  error = False
  for n in pdfnames:
    detail = dict(source=names[n]["seal"])
    try:
      if len(pdfnames) > 8:
        raise Outside("raster_count_limit")
      data = bytes_for(scope, n, names[n])
      s = register_sheet.detect(data)
      sheets[n] = s
      detail.update(status="pass", windows=len(s.centers))
    except Outside as e:
      detail.update(status="indeterminate", blocker=str(e))
    except (ValueError, RuntimeError, TypeError, ArithmeticError, OSError) as e:
      detail.update(status="error", blocker=type(e).__name__ + ":" + str(e)[:150])
      error = True
    retained[n] = detail
  intake = elapsed(start)
  for name in files:
    row, step = one(scope, key, name, entry, sheets, pdfnames, files, work, engine)
    times[row["code"]] = step
    receipt["drawings"][name] = row
    error = error or row["admission"] == "error"
  passed = [r for r in receipt["drawings"].values() if r["admission"] == "pass"]
  receipt.update(
    admission="error" if error else "pass" if passed else "indeterminate",
    native=any(r["units"] == "declared_mm" for r in passed),
  )
  if not files:
    receipt["blocker"] = "no_plate_source"
  return receipt, dict(pdf_ms=intake, drawings=times, total_ms=elapsed(start))


def trusted(folder, pin):
  root = folder / "release"
  x = load(folder / "receipt.json")
  if (
    not pin
    or x["content"] != pin
    or PIPE.identity(root) != pin
    or x["engine"] != fingerprint(freeze())
    or load(root / "engine.json") != freeze()
    or x["timing"] != file_sha(folder / "timing.json")
    or folder.is_symlink()
  ):
    raise ValueError("Untrusted or stale fixture receipt")
  return root


def build(source, out, version=None, prior=None):
  start = perf_counter()
  separate(source, out)
  PIPE.valid_out(out)
  frozen = freeze()
  engine = fingerprint(frozen)
  check(not version or version == engine, "Fixture policy drift")
  before = {}
  cached = set()
  if prior:
    separate(prior[0], out)
    root = trusted(*prior)
    before = load(root / "report.json")["products"]
  scopes, entries = inventory(source)
  report = {}
  costs = {}
  packets = {}
  all_names = {}
  reps = {}
  details = {}
  with TemporaryDirectory(dir=out.parent) as temp:
    stage = Path(temp) / "new"
    release = stage / "release"
    work = release / "parts"
    write(release / "engine.json", frozen)
    write(release / "inputs.json", entries)
    for key, loc in scopes.items():
      z = entries[key]
      if key in before and before[key]["source"] == z["scope"] and before[key]["admission"] != "error":
        row = before[key]
        ts = perf_counter()
        for rec in row["drawings"].values():
          folder = root / "parts" / rec["code"]
          if folder.exists():
            shutil.copytree(folder, work / rec["code"])
        cached.add(key)
        costs[key] = dict(cache_ms=elapsed(ts))
      else:
        row, cost = group(loc, key, z, work, engine)
        costs[key] = cost
      report[key] = row
      for data in row["drawings"].values():
        if data["admission"] != "pass" or row["admission"] == "error":
          continue
        packet = load(work / data["code"] / "packet.json")
        name = packet["name"]
        check(name not in all_names and name == data["tag"], "Task identity drift")
        forms = data["exercise"]["form"]
        rep = reps.setdefault(forms["rank"], name)
        all_names[name] = dict(
          product=key, code=data["code"], contract=data["contract"], form=forms, representative=rep
        )
        if rep == name:
          packets[name] = packet
    result = dict(format=VERSION, engine=engine, products=report, tasks=all_names)
    write(release / "report.json", result)
    issue_start = perf_counter()
    if packets:
      details = delivery.bundle(
        release / "harbor/primary",
        packets.values(),
        engine,
        project="fixture-support",
        version="10.0.0",
        title="Three-support equilibrium and independent drawing checks",
        kernel=tripod,
        checker=tripod_proof,
        instruction=statics.prompt,
      )
    issue_ms = elapsed(issue_start)
    records = [doc for v in report.values() for doc in v["drawings"].values()]
    summary = dict(
      format=VERSION,
      engine=engine,
      subjects=len(scopes),
      admission=dict(Counter(row["admission"] for row in report.values())),
      native=sum(item["native"] and item["admission"] == "pass" for item in report.values()),
      drawings=len(records),
      packet_count=len(all_names),
      classes=len(packets),
      product_releases=0,
      stages=dict(Counter(d["stage"] for d in records)),
      blockers=dict(Counter(d["blocker"] for d in records if d.get("blocker"))),
      delivery=details,
    )
    write(release / "summary.json", summary)
    check(frozen == freeze() and entries == inventory(source)[1], "Unstable build")
    if prior:
      trusted(*prior)
    body = PIPE.identity(release)
    timer = dict(pdf_and_design=costs, harbor_ms=issue_ms, elapsed_ms=elapsed(start), cached=sorted(cached))
    write(stage / "timing.json", timer)
    write(
      stage / "receipt.json", dict(format=VERSION, engine=engine, content=body, timing=file_sha(stage / "timing.json"))
    )
    stage.rename(out)
  return dict(summary, content=body, elapsed_ms=timer["elapsed_ms"], cached=len(cached))


def score(source, out, pin, tag, design):
  release = trusted(out, pin)
  check(inventory(source)[1] == load(release / "inputs.json"), "Changed inputs")
  report = load(release / "report.json")
  check(tag in report["tasks"], "Select a verified task")
  key = report["tasks"][tag]
  packet = load(release / "parts" / key["code"] / "packet.json")
  check(packet["name"] == tag, "Exercise identity drift")
  profile = packet["profile"]
  hard = qualified.judge(profile, tripod, qualified.candidate(design))
  extra = qualified.earned(profile, hard, packet["certificate"], tripod_proof)
  trusted(out, pin)
  return dict(status=hard["status"], decision=hard, efficiency=extra)


def main():
  p = ArgumentParser(description=__doc__)
  sub = p.add_subparsers(dest="mode", required=True)
  sub.add_parser("freeze")
  for key in ["verify", "build", "score"]:
    action = sub.add_parser(key)
    action.add_argument("source", type=Path)
    action.add_argument("output", type=Path)
    action.add_argument("--expect", required=key != "build")
    if key == "build":
      action.add_argument("--reuse", type=Path)
      action.add_argument("--engine")
    if key == "score":
      action.add_argument("tag")
      action.add_argument("design", type=Path)
  a = p.parse_args()
  if a.mode == "freeze":
    print(fingerprint(freeze()))
    return 0
  source, out = a.source.absolute(), a.output.absolute()
  if a.mode == "build":
    if bool(a.reuse) != bool(a.expect):
      p.error("Pair --reuse and --expect")
    result = build(source, out, a.engine, (a.reuse, a.expect) if a.reuse else None)
  elif a.mode == "verify":
    trusted(out, a.expect)
    with TemporaryDirectory(dir=out.parent) as tmp:
      result = build(source, Path(tmp) / "again")
    check(result["content"] == a.expect, "Cold reconstruction drift")
    trusted(out, a.expect)
  else:
    result = score(source, out, a.expect, a.tag, a.design)
  print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
  if a.mode == "score":
    return status_exit_code(result["status"])
  if result["admission"].get("error"):
    return 2
  return 0 if result["classes"] else 3


if __name__ == "__main__":
  raise SystemExit(main())
