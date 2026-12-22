"""Replay the first successful algorithm per family. The host never imports generated source."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory"))
from intake import configure, digest, encode, file_sha, write  # noqa: E402

configure()
from texsys.strict_json import load  # noqa: E402
from texsys.environments.verify import evaluate  # noqa: E402
from adjudicate import judge  # noqa: E402
from observations import reconcile  # noqa: E402
import program  # noqa: E402
from questions import public  # noqa: E402


def seeds(raw, image):
  source = {}
  for directory in raw:
    doc = load(directory / "run.json")
    if (
      doc["runner"] != file_sha(HERE / "program.py")
      or doc["image"] != image
      or doc["counts"]["tasks"] != len(doc["results"])
    ):
      raise ValueError("program receipt mismatch")
    for entry in sorted(doc["results"], key=lambda d: d["task"]):
      key = entry["kind"]
      if not entry["reward"] or key in source:
        continue
      turn = entry["submission"]
      folder = directory / entry["task"] / str(turn)
      code = load(folder / "program.json")["code"]
      signature = digest(code.encode())
      if signature != entry["actions"][turn - 1]["source"]:
        raise ValueError("program drift")
      source[key] = dict(
        task=entry["task"],
        record=entry["record"],
        code=code,
        signature=signature,
        candidate=entry["turns"][turn - 1]["candidate"],
        run=file_sha(directory / "run.json"),
      )
  return source


def assignment(roots):
  seen = {}
  for i, folder in enumerate(roots):
    report = load(folder / "report.json")
    for code, row in sorted(report["subjects"].items()):
      if row["stage"] != "verified":
        continue
      for name, expected in sorted(row["tasks"].items()):
        key = code + "/" + name
        if key in seen:
          if expected != seen[key][0]:
            raise ValueError("conflicting runs")
          continue
        path = folder / key
        contract = load(path / "contract.json")
        if contract["digest"] != expected:
          raise ValueError("contract drift")
        record = public(contract, load(path / "initial.json"), row["label"], code)
        seen[key] = (expected, contract, record, "source" if i == 0 else "external")
  return seen


def trial(key, info, seed, image, out):
  expected, contract, record, section = info
  item = dict(
    contract=expected,
    record=digest(encode(record)),
    section=section,
    kind=record["kind"],
    unit=contract["recipe"]["field"],
    solution=seed["signature"],
  )
  initial = key.lower().replace("/", "-") == seed["task"]
  if initial:
    item["section"] = "control"
  try:
    _, design = program.sandbox(seed["code"], record, image)
  except (ValueError, RecursionError, OverflowError, TypeError, UnicodeError) as exc:
    if initial:
      raise ValueError("control failed " + key) from exc
    return dict(item, status="action_error", reason=type(exc).__name__)
  if len(encode(design)) > record["resources"]["bytes"]:
    if initial:
      raise ValueError("control overflow " + key)
    return dict(item, status="action_error", reason="byte_budget")
  report = evaluate(contract, encode(design))
  recipe = contract["recipe"]
  value = judge(recipe, design)
  if initial and (report["candidate"] != seed["candidate"] or report["status"] != "pass"):
    raise ValueError("unrepeatable control " + key)
  if (value is not None) != bool(report["reward"]) or (value is not None and value != report["quality"]["value"]):
    raise ValueError("independent disagreement " + key)
  if not report["issue"]:
    reconcile(recipe, design, report)
  write(out / "candidates" / key / "design.json", design)
  return dict(
    item,
    status=report["status"],
    candidate=report["candidate"],
    issue=report["issue"],
    failed=sorted({x["rule"] for x in report["checks"] if x["status"] != "pass"}),
    objective=value,
    score=report["digest"],
    quality=report["quality"],
  )


def run(raw, roots, out, threads):
  image = program.runtime()
  algorithms = seeds(raw, image)
  study = assignment(roots)
  out.mkdir(parents=True, exist_ok=False)
  if set(algorithms) != {info[2]["kind"] for info in study.values()}:
    raise ValueError("missing algorithm")
  controls = {
    key for key, info in study.items() if key.lower().replace("/", "-") == algorithms[info[2]["kind"]]["task"]
  }
  if len(controls) != len(algorithms):
    raise ValueError("source tasks not found")
  rows = {}
  counts = defaultdict(Counter)

  def attempt(key):
    return trial(key, study[key], algorithms[study[key][2]["kind"]], image, out)

  receipt = dict(
    format="texsys.transfer.reuse/1",
    image=image,
    policy=file_sha(HERE / "reuse.md"),
    runner=file_sha(Path(__file__)),
    study=[load(p / "report.json")["semantic_digest"] for p in roots],
    seeds={key: {k: v for k, v in data.items() if k != "code"} for key, data in algorithms.items()},
  )
  write(out / "freeze.json", receipt)
  # Controls complete first. A failed source stops all transfers.
  for key in sorted(controls):
    rows[key] = attempt(key)
  print("controls", len(rows), flush=True)
  with ThreadPoolExecutor(max_workers=threads) as pool:
    tests = sorted(set(study) - controls)
    for idx, (key, row) in enumerate(zip(tests, pool.map(attempt, tests), strict=True), 1):
      rows[key] = row
      if idx % 100 == 0:
        print(idx, flush=True)
  for row in rows.values():
    counts[row["section"] + " " + row["kind"]][row["status"]] += 1
  report = dict(receipt, tasks=rows, counts=dict(counts))
  write(out / "report.json", report)
  print({k: dict(v) for k, v in counts.items()})


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("out", type=Path)
  p.add_argument("--traces", type=Path, nargs=2, required=True)
  p.add_argument("--studies", type=Path, nargs="+", required=True)
  p.add_argument("--threads", type=int, choices=(1, 2, 3, 4), default=2)
  a = p.parse_args()
  run(a.traces, a.studies, a.out, a.threads)
