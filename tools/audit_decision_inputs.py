"""用同一 T04 输入复核来源、过载豁免、旧解重用以及缓存完整性。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.judge_engine import _discover_judge_provider, run_judge
from texsys.overlays import load_overlay_bundle

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.run_native_eco import DESIGN, TASK, _read, _stage, designs  # noqa: E402


def audit():
  design = designs()["repaired"]
  rows = {}
  with TemporaryDirectory() as tmp:
    project = Path(tmp) / "workspace"
    inputs = _stage(project, _read(TASK / "tests/grader_spec.json"))
    provider = _discover_judge_provider(project)
    overlays = load_overlay_bundle(base_rules=provider.base_rules(), base_cost_quota=provider.default_cost_quota(),
                                   preset_weight_profiles=provider.preset_weight_profiles())
    write_json(project / DESIGN, design)
    source = provider.find_design_document(project, "src")
    if not source or source.document != design:
      raise RuntimeError("missing original candidate")
    base = provider.verify(project, design, overlays, mode="full", design_source=source.metadata)
    rated = provider.valuate(project, design, base, overlays)
    rows["normal"] = {"matches": base["status"] == "pass" and rated["hard_gate"] and rated["total_score_100"] > 0,
                      "status": base["status"], "input_digest": canonical_digest(design), "score": rated["total_score_100"]}
    for key in ("digest", "missing", "priority", "path", "source-kind", "stale-disk"):
      meta = deepcopy(source.metadata)
      if key == "digest":
        meta["document_digest"] = canonical_digest({})
      elif key == "missing":
        del meta["document_digest"]
      elif key == "priority":
        meta["priority"] = 2
      elif key == "path":
        meta["path"] = "src/aidc.intent.json"
      elif key == "source-kind":
        meta["source_kind"] = "design-intent"
      elif key == "stale-disk":
        write_json(project / DESIGN, {**design, "project_name": "updated"})
      result = provider.verify(project, design, overlays, mode="full", design_source=meta)
      expected = "indeterminate" if key == "missing" else "fail"
      issues = result["unresolved"] + result["violations"]
      rows[key] = {"status": result["status"], "expected": expected, "issues": issues,
                   "metadata": meta, "on_disk": canonical_digest(_read(project / DESIGN)),
                   "matches": result["status"] == expected and not result["domain_results"] and
                   any(v.get("rule") == "JUDGE-SOURCE-AUTHORITY-001" and v.get("target") == DESIGN
                       and v.get("reason") == ("missing-source-metadata" if key == "missing" else "source-mismatch")
                       for v in issues)}
    overload = deepcopy(design)
    branch, = overload["electrical_network"]["branches"]
    branch["ampacity_a"] = 4500
    write_json(project / DESIGN, overload)
    reused = provider.valuate(project, overload, base, overlays)
    rows["stale-solution"] = {"matches": not reused["hard_gate"] and reused["total_score_100"] == 0 and
                              reused["diagnostic_score_100"] == 0, "hard_gate": reused["hard_gate"],
                              "score": reused["total_score_100"], "original": canonical_digest(design),
                              "current": canonical_digest(overload), "warnings": reused.get("policy_warnings", [])}
    trial = run_judge(project, mode="full", write_outputs=False)
    cache = project / "build" / "judge-cache" / (trial["cache_key"] + ".json")
    before = _read(cache)
    altered = {**before, "verdict": "pass", "exit_code": 0, "hard_gate": True, "violations": [], "score_100": 100}
    altered.pop("record_digest")
    altered["record_digest"] = canonical_digest(altered)
    write_json(cache, altered)
    repeated = run_judge(project, mode="full", write_outputs=False)
    again = run_judge(project, mode="full", write_outputs=False)
    rows["changed-cache"] = {"original": before["record_digest"], "tamper": altered["record_digest"],
                             "replayed": _read(cache)["record_digest"], "verdict": repeated["verdict"],
                             "matches": trial["verdict"] == "fail" and trial == repeated and
                             again["incremental_cache_hits"] == 1 and _read(cache) == before}
    rule = "EEO-BRANCH-AMPACITY-001"
    waiver = Path(tmp) / "profile.json"
    write_json(waiver, {"schema_version": 1, "waivers": [
      {"rule_id": rule, "approver": "synthetic-test", "reason": "regression only"},
    ]})
    waived = run_judge(project, mode="full", write_outputs=False, rule_profile=waiver)
    rows["waiver"] = {"verdict": waived["verdict"], "score": waived["score_100"],
                      "waived_violations": waived["waived_violations"],
                      "matches": waived["verdict"] == "fail" and not waived["hard_gate"] and waived["score_100"] == 0 and
                      any(v["rule"] == rule and v["target"] == branch["id"] for v in waived["waived_violations"])}
  return {"driver": file_digest(Path(__file__)), "inputs": inputs, "cases": rows, "engineering_release": False,
          "status": "pass" if all(r["matches"] for r in rows.values()) else "fail"}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  out = parser.parse_args().output
  out.parent.mkdir(parents=True, exist_ok=True)
  report = audit()
  with out.open("x", encoding="utf-8") as stream:
    json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    stream.write("\n")
  print(json.dumps({"status": report["status"], "mismatched": [k for k, v in report["cases"].items() if not v["matches"]]}))
  raise SystemExit(int(report["status"] != "pass"))
