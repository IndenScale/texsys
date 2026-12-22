"""在只接收单份设计数据的独立进程中用受锁项目重算，分离硬门槛与质量指标。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from texsys.assessment import assess, finite
from texsys.evidence import canonical_json_digest, write_json
from texsys.status import combine_statuses, status_exit_code
from texsys.strict_json import load


def changed(a, b, trail=()):
  if isinstance(a, dict) and isinstance(b, dict):
    for key in sorted(a.keys() | b.keys()):
      if key not in a or key not in b:
        yield (*trail, key)
      else:
        yield from changed(a[key], b[key], (*trail, key))
  elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
    for idx, (x, y) in enumerate(zip(a, b)):
      yield from changed(x, y, (*trail, str(idx)))
  elif a != b or (isinstance(a, bool) != isinstance(b, bool)):
    yield trail


def allowed(path, selectors):
  for selector in selectors:
    if selector == "/":
      return True
    fields = selector[1:].split("/")
    if len(path) >= len(fields) and all(x == "*" or x == y for x, y in zip(fields, path)):
      return True
  return False


def grade(project, profile, candidate):
  limit = profile["resources"]["bytes"]
  if not candidate.is_file() or candidate.is_symlink() or candidate.stat().st_size == 0:
    return {"reward": 0, "status": "indeterminate", "issue": "no readable submission", "metrics": {}}
  try:
    design = load(candidate, max_bytes=limit)
    if not isinstance(design, dict):
      raise ValueError("A design must be a JSON object.")
    blocked = ["/" + "/".join(path) for path in changed(profile["initial"], design)
               if not allowed(path, profile["editable"])]
    if blocked:
      return {"reward": 0, "status": "fail", "issue": "immutable data changed",
              "paths": blocked[:12], "metrics": {}, "candidate": canonical_json_digest(design)}
  except (ValueError, RecursionError) as exc:
    return {"reward": 0, "status": "error", "issue": str(exc)[:240], "metrics": {}}

  with TemporaryDirectory() as scratch:
    frozen = Path(scratch) / "design.json"
    frozen.write_text(json.dumps(design, ensure_ascii=False, allow_nan=False))
    report = assess(project, frozen)
  limits = {}
  for field, maximum in profile["limits"].items():
    value = report["metrics"].get(field)
    status = ("pass" if value <= maximum else "fail") if finite(value) else "indeterminate"
    limits[field] = {"maximum": maximum, "value": value, "status": status}
  verdict = combine_statuses([report["status"], *(v["status"] for v in limits.values())])
  return {"reward": int(verdict == "pass"), "status": verdict, "engineering": report["status"],
          "profile": profile["name"], "basis": report["basis"], "record_digest": canonical_json_digest(profile),
          "report_digest": report["digest"], "candidate": report["candidate"], "metrics": report["metrics"],
          "observed": report["observed"], "required": report["required"], "limits": limits,
          "issues": [row for row in report["checks"] if row["status"] != "pass"], "issue": report["issue"]}


def feedback(outcome):
  return {**{k: v for k, v in outcome.items() if k in
             ("status", "engineering", "issue", "paths", "limits", "metrics", "observed", "required")},
          "issues": [{k: row[k] for k in ("target", "rule", "case", "status", "value", "op", "limit", "unit", "detail")}
                     for row in outcome.get("issues", [])[:24]]}


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument("--record", type=Path, default=Path(__file__).parent / "record.json")
  parser.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  parser.add_argument("--logs", type=Path)
  parser.add_argument("--project", type=Path)
  args = parser.parse_args()
  profile = load(args.record)
  project = args.project or args.record.parent / "examples/review"
  if canonical_json_digest(load(project / "src/brief.json")) != canonical_json_digest(profile["brief"]):
    raise ValueError("Frozen assessment brief changed.")
  result = grade(project, profile, args.candidate)
  if args.logs is not None:
    write_json(args.logs / "checks.json", result)
    write_json(args.logs / "reward.json", {"reward": result["reward"]})
  print(json.dumps(feedback(result), ensure_ascii=False, allow_nan=False))
  return 0 if args.logs else status_exit_code(result["status"])


if __name__ == "__main__":
  raise SystemExit(main())
