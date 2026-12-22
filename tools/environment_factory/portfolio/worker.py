"""One verified evaluator in one locked project. Only the orchestrator selects a driver."""

from __future__ import annotations
from argparse import ArgumentParser
from importlib import import_module
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from specs import BASE, CATALOG, EQUIPMENT, LANES, ROOT  # noqa:E402


def load_driver(name):
  _, scope, module, api = LANES[name]
  sys.path.insert(0, str(BASE / scope))
  lib = import_module(module)
  if api in {"raw", "grouped", "batch"}:
    io = import_module("batches" if api == "batch" else "source_batch")
    lock = io.freeze(lib)
    if api == "grouped":
      io = import_module("material_sets")
  else:
    io = lib
    lock = lib.freeze()
  from intake import digest, encode, file_sha

  if api == "notice":
    lock = dict(gate=lock, catalog=CATALOG)
    if EQUIPMENT.is_file() and file_sha(EQUIPMENT) != CATALOG:
      raise ValueError("Different equipment catalogue")
  files = set()
  for module in list(sys.modules.values()):
    handle = getattr(module, "__file__", None)
    if handle and str(handle).endswith(".py"):
      file = Path(handle).resolve()
      if file.is_relative_to(ROOT) and ".venv" not in file.parts and not file.is_relative_to(BASE / "portfolio"):
        files.add(file.relative_to(ROOT).as_posix())

  # Include statically pinned resources that a worker imports lazily.
  def extra(x):
    if isinstance(x, dict):
      for k, v in x.items():
        if k.startswith(("tools/", "src/", "benchmarks/")) and isinstance(v, str) and v.startswith("sha256:"):
          f = ROOT / k
          if not f.is_file() or not f.resolve().is_relative_to(ROOT) or file_sha(f) != v:
            raise ValueError("Missing pinned component")
          files.add(k)
        else:
          extra(v)
    elif type(x) in {list, tuple}:
      for v in x:
        extra(v)

  extra(lock)
  return lib, io, api, dict(engine=digest(encode(lock)), files={k: file_sha(ROOT / k) for k in sorted(files)})


def notice(lib, src, out, prior):
  previous = out / "original"
  sheet = EQUIPMENT if EQUIPMENT.is_file() else None
  revision = CATALOG if sheet else None
  first = lib.regrade.sizing.build(
    src, previous, sheet=sheet, revision=revision, prior=(prior[0] / "original", prior[1]["basis"]) if prior else None
  )
  current = lib.regrade.build(src, previous, first["content"], out / "review", sheet, revision)
  policy = lib.fingerprint(lib.freeze())
  gate = lib.screen_release(src, out / "review", current["content"], policy)
  lib.write(out / "gate.json", gate)
  if gate["blocked"] or (current["instances"] and not gate["release"]):
    raise ValueError("Conflicting material escaped pre-screening")
  return dict(content=current["content"], basis=first["content"], veto=gate["digest"], classes=current["classes"])


def build(lib, io, api, lock, src, out, prior):
  if api == "notice":
    return notice(lib, src, out, prior)
  reuse = (prior[0], prior[1]["content"]) if prior else None
  if api == "declaration":
    meta = lib.build(src, out, previous=reuse, require_engine=lock)
  elif api == "inventory":
    meta = lib.build(src, out, many=True, expected=lock)
  elif api == "jig":
    meta = lib.build(src, out, version=lock, prior=reuse)
  else:
    meta = io.build(lib, src, out, lock, reuse)
  if meta["engine"] != lock:
    raise ValueError("Wrong engine for material")
  return dict(content=meta["content"], classes=meta["classes"])


def score_notice(lib, src, out, receipt, task, design):
  from edition import decision, TRANSPORT
  import assessment
  import procurement
  import graded_cli

  current = out / "review"
  policy = lib.fingerprint(lib.freeze())
  report = lib.screen_release(src, current, receipt["content"], policy)
  lib.check(
    receipt["veto"] == report["digest"] and task in report["allow"] and report["release"] == receipt["content"],
    "Notice withheld",
  )
  release = lib.trusted(current, receipt["content"])
  row = lib.load(release / "report.json")["tasks"][task]
  data = lib.load(release / "parts" / row["entry"] / (task + ".json"))
  key, profile = data["job"][:2]
  lib.check(key == task and profile["digest"] == row["contract"], "Notice contract mismatch")
  judge = procurement.evaluate if profile["variant"] == "procure" else assessment.evaluate
  result = judge(profile, graded_cli.read(design))
  return dict(
    status=result["status"], decision=result, efficiency=decision(profile, data["certificate"], result, TRANSPORT)
  )


def score(lib, io, api, src, out, receipt, task, design):
  pin = receipt["content"]
  if api == "notice":
    return score_notice(lib, src, out, receipt, task, design)
  if api == "inventory":
    release = lib.trusted(src, out, pin)
    row = lib.load(release / "catalog.json")["tasks"][task]
    key, profile = lib.load(release / "parts" / row["scope"] / "jobs" / (task + ".json"))[:2]
    if key != task or profile["digest"] != row["contract"]:
      raise ValueError("Inventory contract mismatch")
    grade = lib.dossier.window.from_file if row["family"] == "batch" else lib.dossier.from_file
    return grade(profile, design)
  if api in {"declaration", "jig"}:
    return lib.score(src, out, pin, task, design)
  return io.score(lib, src, out, pin, task, design)


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("name", choices=tuple(LANES))
  parser.add_argument("request", type=Path)
  parser.add_argument("response", type=Path)
  a = parser.parse_args()
  cfg = json.loads(a.request.read_bytes())
  driver, io, api, lock = load_driver(a.name)
  if cfg["action"] == "lock":
    result = lock
  else:
    if cfg["lock"] != lock["engine"]:
      raise ValueError("Pinned driver changed")
    src = Path(cfg["src"])
    out = Path(cfg["out"])
    if cfg["action"] == "build":
      saved = cfg.get("reuse")
      prior = None if not saved else (Path(saved["folder"]), saved["record"])
      result = build(driver, io, api, lock["engine"], src, out, prior)
    elif cfg["action"] == "score":
      result = score(driver, io, api, src, out, cfg["receipt"], cfg["task"], Path(cfg["design"]))
    else:
      raise ValueError("Unsupported request")
  from intake import write

  write(a.response, result)


if __name__ == "__main__":
  main()
