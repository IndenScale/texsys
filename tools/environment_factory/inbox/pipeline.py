"""Batch compiler for content-addressed materials. User files are never on the module search path."""

from __future__ import annotations
from collections import Counter
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[2]
LAB = ROOT / "benchmarks/transfer"
CODE = HOME.parent
sys.path[:0] = [str(HOME), str(CODE), str(ROOT / "src"), str(LAB)]
os.environ.update(HARBOR_DISABLE_TELEMETRY="1", HARBOR_ALLOW_TELEMETRY="0", LITELLM_LOCAL_MODEL_COST_MAP="true")

from intake import file_sha, write  # noqa: E402
from issue import issue, fingerprint  # noqa: E402
from material import discover, separate, Unit  # noqa: E402
from sensing import EVIDENCE, LIMITS, extract  # noqa: E402
from texsys.environments.contracts import Outside, SOURCE_FILES, recipes  # noqa: E402
from texsys.environments.verify import from_file  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from measure import ProblemClasses  # noqa: E402

VERSION = "texsys.environment.intake/1"


def freeze():
  """A generator seal includes local policy, the frozen tool adapters and the files in issued sandbox images."""
  paths = [
    *(
      HOME / p
      for p in ["pipeline.py", "material.py", "sensing.py", "produce.py", "profiles.toml", "pyproject.toml", "uv.lock"]
    ),
    *(
      CODE / p
      for p in [
        "intake.py",
        "issue.py",
        "compile.py",
        "construct.py",
        "challenge.py",
        "contacts.py",
        "resources.py",
        "scope.py",
        "system_records.py",
        "allocation.py",
        "table_reader.py",
        "columns.toml",
        "native/read_boards.py",
        "native/observe.py",
        "native/circuits.py",
        "native/pyproject.toml",
        "native/uv.lock",
      ]
    ),
    *(ROOT / "src/texsys" / p for p in SOURCE_FILES),
    *(
      LAB / p
      for p in ["structured/profile.toml", "measure.py", "harbor_pack.py", "questions.py", "score.py", "publish.py"]
    ),
    *(
      ROOT / "benchmarks/engineering" / p
      for p in ["build.py", "runtime/Containerfile", "runtime/pyproject.toml", "runtime/uv.lock"]
    ),
  ]
  bridge = load(EVIDENCE)["environment"]
  return dict(
    format=VERSION,
    files={str(p.relative_to(ROOT)): file_sha(p) for p in paths},
    board={k: bridge[k] for k in ("kicad", "image", "adapter", "plugin")},
  )


def milliseconds(t):
  return round(1000 * (perf_counter() - t), 5)


def empty(unit: Unit):
  return dict(
    label="Source " + unit.key,
    stage="source",
    medium="unknown",
    admission="indeterminate",
    inputs=unit.signature,
    observations=[],
    blockers=[],
    tasks={},
    qa={},
    extensions={},
    support={},
  )


def one(unit: Unit, folder: Path, engine: str):
  """No verified task until both independent controls and the challenge suite finish."""
  start = perf_counter()
  row = empty(unit)
  elapsed = {"cached": False}
  try:
    read = extract(unit.source.read(), unit.log.read() if unit.log else None)
    elapsed["read_ms"] = milliseconds(start)
    facts = read.facts
    row.update(
      medium=read.medium, stage=read.stage, blockers=read.issues, observations=sorted(facts), support=read.support
    )
    entry = dict(label=read.medium + " document " + unit.key, origin="urn:" + unit.source.seal, seal=unit.source.seal)
    evidence = dict(read.evidence, source=entry["seal"], packet=unit.signature, encoding=read.medium)
    if read.stage == "facts":
      if not facts or read.issues:
        raise ValueError("Non-admissible observation")
      if len(list(recipes(facts))) > LIMITS["max_study_items"]:
        raise Outside("too_many_tasks")
      offered = issue(folder, entry, facts, evidence, engine)
      elapsed.update({k: offered.pop(k) for k in list(offered) if k.endswith("_ms")})
      row.update(offered)
      if row["stage"] == "verified":
        if not row["tasks"] or any(v["conflicts"] for v in row["qa"].values()):
          raise ValueError("Controls incomplete")
        row["admission"] = "pass"
      elif row["stage"] == "quarantine":
        row["admission"] = "fail"
    else:
      write(folder / "disposition.json", dict(facts=facts, evidence=evidence))
      if read.stage == "error":
        row["admission"] = "error"
  except Outside as exc:
    row.update(stage="unsupported", admission="indeterminate", tasks={}, blockers=[str(exc)])
  except Exception as exc:
    # A reader failure must remain observable. No implicit fallback to a different medium or a prior solution.
    row.update(stage="error", admission="error", tasks={}, blockers=[type(exc).__name__])
    elapsed["detail"] = str(exc)[:320]
  if row["admission"] != "pass" and folder.exists():
    for stage in folder.iterdir():
      if stage.is_dir():
        shutil.rmtree(stage)
  elapsed["wall_ms"] = milliseconds(start)
  return row, elapsed


def related(keys, units, compiled, engine, prior):
  """One byte-identical declaration may have multiple logs. One conflicting log invalidates the whole group."""
  rows = {}
  durations = {}
  context = fingerprint([units[k].signature for k in keys])
  can_reuse = prior and all(
    (cached := prior[0].get(k))
    and cached["inputs"] == units[k].signature
    and cached.get("context") == context
    and cached["stage"] != "error"
    for k in keys
  )
  for key in keys:
    start = perf_counter()
    if can_reuse:
      storage = prior[1] / key
      if storage.is_dir():
        shutil.copytree(storage, compiled / key)
      rows[key] = prior[0][key]
      durations[key] = dict(wall_ms=milliseconds(start), cached=True)
    else:
      rows[key], durations[key] = one(units[key], compiled / key, engine)
      rows[key]["context"] = context
  if can_reuse or len(keys) == 1:
    return rows, durations
  failed = [k for k in keys if units[k].log and rows[k]["admission"] != "pass"]
  for key, row in rows.items():
    if row["admission"] != "pass" or (units[key].log and not failed):
      continue
    reason = "unresolved_sibling_evidence" if failed else "paired_evidence_available"
    row.update(stage="quarantine", admission="indeterminate", blockers=[reason], tasks={}, qa={}, extensions={})
    row["support"]["related"] = failed or [k for k in keys if units[k].log]
    for folder in (compiled / key).iterdir():
      if folder.is_dir():
        shutil.rmtree(folder)
  return rows, durations


def report(units, compiled, engine, prior=None):
  rows = {}
  durations = {}
  groups = {}
  for key, unit in units.items():
    groups.setdefault(unit.source.seal, []).append(key)
  for keys in groups.values():
    batch, costs = related(sorted(keys), units, compiled, engine, prior)
    rows.update(batch)
    durations.update(costs)
  signature = fingerprint(rows)
  result = dict(format=VERSION, selected="all", subjects=rows, semantic_digest=signature, engine=engine)
  write(compiled / "report.json", result)
  return result, durations


def collect(compiled, study, package, release):
  index = {}
  groups = ProblemClasses()
  jobs = []
  checks = Counter()
  if package:
    from publish import source_cases, certify

    stream = source_cases(compiled, study["semantic_digest"])
  for code, row in sorted(study["subjects"].items()):
    if row["admission"] != "pass":
      if row["tasks"]:
        raise ValueError("Observed task without eligibility")
      continue
    for variant, seal in sorted(row["tasks"].items()):
      folder = compiled / code / variant
      profile = load(folder / "contract.json")
      key = code + "/" + variant
      family = profile["recipe"]["family"]
      track = "diagnostics" if family == "diagnose" else "primary"
      if profile["digest"] != seal:
        raise ValueError("Detached contract")
      rep = groups.add(key, profile["recipe"])
      index[key] = dict(
        representative=rep,
        contract=seal,
        family=family,
        track=track,
        task=rep.lower().replace("/", "-"),
        source=row["inputs"]["primary"],
      )
      if package:
        job = next(stream)
        name, actual, record, oracle, _ = job
        if name != key.lower().replace("/", "-") or actual != profile:
          raise ValueError("Task order or policy drift")
        checks.update(certify(folder, profile, oracle, record))
        if rep == key:
          jobs.append(job)
  if package and next(stream, None) is not None:
    raise ValueError("Inconsistent publication set")
  summary = dict(
    format=VERSION,
    engine=study["engine"],
    semantic=study["semantic_digest"],
    items=index,
    variants=len(index),
    classes=len(groups.problems),
    families=dict(Counter(r["family"] for r in index.values())),
    tracks=dict(Counter(r["track"] for k, r in index.items() if r["representative"] == k)),
    certified=dict(checks),
  )
  if package and index:
    from harbor_pack import materialize

    tag = "7.0.0-" + fingerprint(summary)[7:23]
    for track, n in summary["tracks"].items():
      qa = materialize(release / "harbor" / track, jobs, fingerprint(summary), track, tag)
      if len(qa) != n:
        raise ValueError("Missing independently executable class")
  write(release / "tasks.json", summary)
  return summary


def identity(folder: Path):
  from harbor_pack import inventory

  return fingerprint(inventory(folder))


def read_receipt(out, expected, version=None):
  if not expected or out.is_symlink():
    raise ValueError("An external content receipt is required.")
  release = out / "release"
  receipt = load(out / "receipt.json")
  if receipt["content"] != expected or identity(release) != expected:
    raise ValueError("Release inventory differs from external receipt")
  pinned = version or freeze()
  if receipt.get("format") != VERSION or receipt.get("engine") != fingerprint(pinned):
    raise ValueError("Invalid runtime metadata")
  if load(release / "engine.json") != pinned:
    raise ValueError("Runtime is no longer pinned to this build")
  if receipt["timings"] != file_sha(out / "timings.json"):
    raise ValueError("Run times changed")
  if {p.name for p in out.iterdir()} != {"receipt.json", "timings.json", "release"}:
    raise ValueError("Unexpected artifact")
  return release


def valid_out(out):
  if out.exists() or out.is_symlink():
    raise ValueError("Use a fresh result directory")
  out.parent.mkdir(parents=True, exist_ok=True)


def build(src, out, *, package=True, previous=None, require_engine=None):
  separate(src, out)
  valid_out(out)
  start = perf_counter()
  version = freeze()
  pin = fingerprint(version)
  if require_engine and pin != require_engine:
    raise ValueError("Generator no longer matches the requested revision")
  prior = None
  if previous:
    old, expected = previous
    separate(src, old)
    separate(old, out)
    existing = read_receipt(old, expected, version) / "compiled"
    prior = load(existing / "report.json", max_bytes=128 * 1024**2)["subjects"], existing
  units, seen = discover(src)
  scan = milliseconds(start)
  with TemporaryDirectory(dir=out.parent) as tmp:
    dest = Path(tmp) / "run"
    release = dest / "release"
    compiled = release / "compiled"
    write(release / "engine.json", version)
    write(release / "inputs.json", seen)
    census, durations = report(units, compiled, pin, prior)
    t = perf_counter()
    tasks = collect(compiled, census, package, release)
    export = milliseconds(t)
    if discover(src)[1] != seen or freeze() != version:
      raise ValueError("Material or generator changed during evaluation")
    if previous:
      read_receipt(*previous, version)
    cases = census["subjects"].values()
    counts = Counter(x["admission"] for x in cases)
    stats = dict(
      format=VERSION,
      documents=seen["documents"],
      files=seen["files"],
      materials=seen["materials"],
      recognized=sum(x["medium"] not in {"unrecognized", "unknown", "ambiguous_json"} for x in cases),
      observed=sum(bool(x["observations"]) for x in cases),
      admission=dict(counts),
      eligible=counts["pass"],
      eligible_entries=sum(census["subjects"][v["subject"]]["admission"] == "pass" for v in seen["entries"].values()),
      variants=tasks["variants"],
      classes=tasks["classes"],
      tracks=tasks["tracks"],
      family_instances=tasks["families"],
      harbor=package,
      product_releases=0,
    )
    write(release / "summary.json", stats)
    content = identity(release)
    cached = sum(1 for v in durations.values() if v["cached"])
    if len(units) != len(durations):
      raise ValueError("Missing cost row")
    timing = dict(
      total_ms=milliseconds(start),
      discovery_ms=scan,
      export_ms=export,
      cached=cached,
      computed=len(durations) - cached,
      cache_authority=previous[1] if previous else None,
      units=durations,
    )
    write(dest / "timings.json", timing)
    receipt = dict(format=VERSION, engine=pin, content=content, timings=file_sha(dest / "timings.json"))
    write(dest / "receipt.json", receipt)
    if out.exists() or out.is_symlink():
      raise ValueError("Destination already exists")
    dest.rename(out)
  return dict(**stats, engine=pin, content=content, cached=cached, elapsed_ms=timing["total_ms"])


def verify(src, out, expected):
  separate(src, out)
  release = read_receipt(out, expected)
  with TemporaryDirectory(dir=out.parent) as tmp:
    fresh = Path(tmp) / "fresh"
    package = load(release / "summary.json")["harbor"]
    rebuilt = build(src, fresh, package=package)
    if rebuilt["content"] != expected:
      raise ValueError("Replay differs from trusted release")
  read_receipt(out, expected)
  return rebuilt


def score(src, out, expected, task, submission):
  separate(src, out)
  release = read_receipt(out, expected)
  if discover(src)[1] != load(release / "inputs.json"):
    raise ValueError("Source inventory changed. Rebuild before scoring.")
  index = load(release / "tasks.json", max_bytes=128 * 1024**2)["items"]
  if task not in index:
    raise ValueError("No such task in the sealed release")
  contract = load(release / "compiled" / task / "contract.json")
  if contract["digest"] != index[task]["contract"]:
    raise ValueError("Missing task binding")
  return from_file(contract, submission)
