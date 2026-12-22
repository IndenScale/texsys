"""重放原始失败案，在独立锁定项目内对 180 kW 双柜改造作条件筛查。"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.status import combine_statuses, status_exit_code

from mdr.register import impact, read
from unit_design import basis, deliveries, observations
from unit_design.drawing import plan
from unit_design.exchange import export
from unit_design.report import calculation, schedules
from unit_design.study import evaluate, perturb


def generate(project, root):
  if root.exists() or root.is_symlink():
    raise FileExistsError(f"证据目录已存在 {root}")
  inputs, cfg, cat, docs = basis.snapshot(project)
  digest = canonical_digest(inputs)
  parent, prior = basis.original()
  reference = basis.comparison(project, cfg, cat)
  trial = evaluate(parent, cfg, cat, reference)
  trial.update(fluid=parent["hydraulic_network"]["fluid"], site=parent["site_conditions"], input_digest=digest)
  alternate, second, change = perturb(parent, cfg, cat, reference, trial)
  root.mkdir(parents=True, exist_ok=False)
  for source, expected in inputs["project"].items():
    target = root / "inputs" / source
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_bytes((project / source).read_bytes())
    if file_digest(target) != expected:
      raise ValueError("输入在复制中变化 " + source)
  contract = read(root / "inputs/mdr/unit.json")

  def project_outputs(dest, design, study, version):
    check, ids = export(project, dest / "unit.ifc", study)
    counts = schedules(dest, study, cat, ids)
    if dest == root:
      write_json(dest / "observations.json", observations.extract(study, ids))
    (dest / "M-01.svg").write_text(plan(design, study, version), encoding="utf-8")
    status = combine_statuses(
      (study["screen"], check["status"], docs["status"], *(v["status"] for v in study["interfaces"].values()))
    )
    (dest / "calculations.md").write_text(
      calculation(study, prior, design, cat, docs, change, check, status, version), encoding="utf-8"
    )
    ledger = deliveries.build(contract, dest, design, cat, docs, prior, study, check, inputs["tools"])
    return check, counts, status, ledger

  ifc, counts, status, ledger = project_outputs(root, cfg, trial, digest)
  with TemporaryDirectory() as tmp:
    second.update(fluid=trial["fluid"], site=trial["site"])
    revision = canonical_digest({"before": digest, "design": alternate})
    _, _, _, recomputed = project_outputs(Path(tmp), alternate, second, revision)
  change["mdr"] = impact(ledger, recomputed)
  change["alternative_digest"] = revision
  change["alternative_sources"] = recomputed["source_index"]
  write_json(root / "mdr.json", ledger)
  for name, body in (
    ("trial", trial),
    ("sources", docs),
    ("comparison", reference),
    ("parent", prior),
    ("change", change),
    ("ifc-check", ifc),
  ):
    write_json(root / (name + ".json"), body)
  cases = {mode + "/" + key: value for mode, t in trial["trials"].items() for key, value in t["cases"].items()}
  challenges = {
    mode + "/" + key: item["status"] for mode, t in trial["trials"].items() for key, item in t["challenges"].items()
  }
  if inputs != basis.snapshot(project)[0]:
    raise ValueError("运行期间输入或依赖已变更")
  report = {
    "schema_version": 1,
    "kind": "texsys.aidc.density-unit",
    "inputs": inputs,
    "input_digest": digest,
    "status": status,
    "original": prior["status"],
    "documents": docs["status"],
    "ifc": ifc["status"],
    "screen": trial["screen"],
    "cases": cases,
    "challenges": challenges,
    "scope": "设计态筛查，挑战场景不表示业主已确认的保障范围。",
    "counts": counts,
    "mdr": {k: ledger[k] for k in ("due", "delivery", "assessments_due", "blocked")},
    "unresolved": sorted(trial["interfaces"]),
    "verified_service_kw": None,
    "engineering_release": False,
    "signed": False,
    "files": basis.row._files(root),
  }
  write_json(root / "report.json", report)
  return report


def verify(project, root):
  if root.is_symlink() or not root.is_dir():
    raise ValueError("需要无链接的完整证据目录")
  expected = basis.row._files(root)
  with TemporaryDirectory() as tmp:
    directory = Path(tmp) / "replay"
    result = generate(project, directory)
    actual = basis.row._files(directory)
  if expected != basis.row._files(root):
    raise ValueError("重放中证据包已变动")
  changed = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
  if changed:
    return {"status": "indeterminate", "replay": "mismatch", "changed": changed, "engineering_release": False}
  return {**result, "replay": "identical"}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--project", "-p", type=Path, default=basis.DEFAULT)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--output", type=Path)
  mode.add_argument("--verify", type=Path)
  args = parser.parse_args()
  project = args.project.resolve()
  try:
    if args.verify:
      result = verify(project, args.verify)
    else:
      result = {**generate(project, args.output), "replay": "created"}
    brief = {k: v for k, v in result.items() if k not in ("inputs", "files", "challenges", "cases")}
    if "cases" in result:
      brief["cases"] = len(result["cases"])
      brief["failed_challenges"] = list(result["challenges"].values()).count("fail")
  except (FileNotFoundError, KeyError) as exc:
    brief = {"status": "indeterminate", "missing": str(exc), "engineering_release": False}
  except Exception as exc:
    brief = {"status": "error", "error": f"{type(exc).__name__}: {exc}", "engineering_release": False}
  print(json.dumps(brief, ensure_ascii=False))
  return status_exit_code(brief["status"])


if __name__ == "__main__":
  sys.exit(main())
