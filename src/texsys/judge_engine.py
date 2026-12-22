"""Domain-neutral incremental judge dispatcher, cache manager, and chief-engineer review formatter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.formal import check_project
from texsys.overlays import OverlayBundle, load_overlay_bundle
from texsys.packages import project_packages
from texsys.project import ProjectError, inspect_project
from texsys.snapshots import input_records
from texsys.status import STATUSES, combine_statuses, status_exit_code

STATUS_TO_EXIT_CODE = {status: status_exit_code(status) for status in STATUSES}


def _collect_project_input_digests(root: Path, source_dir: str, assets_dir: str) -> dict[str, str]:
  return {record["path"]: record["digest"] for record in input_records(root, source_dir, assets_dir)}


def _discover_judge_provider(root: Path) -> Any | None:
  """Load judges exclusively from the project's locked dependency closure."""
  try:
    pkgs = project_packages(root)
  except Exception as error:
    raise ProjectError(f"JUDGE-PROVIDER-LOAD: cannot load locked project dependencies: {error}") from error
  for pkg in pkgs:
    try:
      provider = pkg.judge_provider()
    except Exception as error:
      raise ProjectError(
        f"JUDGE-PROVIDER-LOAD: package {pkg.name!r} failed to load its judge provider: {error}"
      ) from error
    if provider is not None:
      return provider
  raise ProjectError(
    "JUDGE-PROVIDER-MISSING: no judge provider is declared by the locked project dependencies; "
    "host-installed packages are never used."
  )


def format_chief_engineer_review_markdown(report: dict[str, Any]) -> str:
  """Render human-auditable Chinese chief-engineer review briefing."""
  verdict = str(report.get("verdict", "indeterminate")).upper()
  score = float(report.get("score_100", 0.0))
  diag_score = float(report.get("diagnostic_score_100", 0.0))
  mode = report.get("mode", "strict-derived")
  lines: list[str] = [
    f"# 工程设计校审简报（{report.get('project_name', 'project')}）",
    "",
    f"- **总判定结论**：`{verdict}`（硬门禁 `hard_gate={report.get('hard_gate')}`，运行模式 `{mode}`）",
    f"- **综合价值评分**：**{score:.2f} / 100**（诊断潜在分：{diag_score:.2f} / 100）",
    f"- **派生溯源摘要**：`{report.get('derivation_digest', 'none')}`",
    f"- **增量缓存命中**：`{report.get('incremental_cache_hits', 0)}` 次",
    "",
    "## 一、硬门禁与规范校核明细",
    "",
  ]
  violations = report.get("violations") or []
  unresolved = report.get("unresolved") or []
  waived = report.get("waived_violations") or []
  if not violations and not unresolved:
    if verdict == "PASS" and report.get("hard_gate") is True and not waived:
      lines.append("本次所选模式的已执行检查通过。适用范围和待补依据仍需独立复核。")
    else:
      lines.append("工程门禁未通过。须核对原始求解状态、证据完整性及豁免记录。")
  else:
    if violations:
      lines.extend(["| 规则编号 | 检查域 | 对象 | 违例说明 |", "| :--- | :--- | :--- | :--- |"])
      for v in violations[:20]:
        lines.append(
          f"| `{v.get('rule', '-')}` | {v.get('domain', '-')} | `{v.get('target', '-')}` | {v.get('message', '')} |"
        )
    if unresolved:
      lines.extend(["", "### 未决项（Indeterminate）", ""])
      for u in unresolved[:15]:
        lines.append(f"- `{u.get('reason', '-')}` (`{u.get('target', '-')}`): {u.get('message', '')}")
  if waived:
    lines.extend(["", "### 受控豁免记录（Waivers）", ""])
    for w in waived:
      wv = w.get("waiver") or {}
      lines.append(
        f"- `{w.get('rule')}` (`{w.get('target')}`): 批准人 `{wv.get('approver', '-')}` — {wv.get('reason', '')}"
      )

  lines.extend(["", "## 二、五维工程价值评价", ""])
  dims = report.get("dimensions") or {}
  weights = report.get("weights") or {}
  if dims:
    lines.extend(["| 评价维度 | 权重 | 得分 (/100) | 关键指标摘要 |", "| :--- | ---: | ---: | :--- |"])
    for key, dim in dims.items():
      w_pct = float(weights.get(key, 0.0)) * 100.0
      lines.append(
        f"| `{key}` | {w_pct:.1f}% | {float(dim.get('score_100', 0.0)):.2f} | {dim.get('summary', '')} |"
      )
  else:
    lines.append("当前工程未启用多维价值评估器。")

  lines.extend(["", "## 三、Top 瓶颈裕度与改进梯度建议", ""])
  bottlenecks = report.get("top_bottlenecks") or []
  if bottlenecks:
    lines.extend(["| 约束 | 领域 | 实测值 | 限值 | 裕度 (%) | 状态 |", "| :--- | :--- | ---: | ---: | ---: | :---: |"])
    for b in bottlenecks[:6]:
      lines.append(
        f"| `{b['constraint_id']}` | {b.get('domain', '')} | {b['observed']} {b.get('unit', '')} | "
        f"{b['limit']} {b.get('unit', '')} | {b['margin_pct']:.2f}% | {b['status']} |"
      )
  hints = report.get("sensitivity_hints") or []
  if hints:
    lines.extend(["", "### 灵敏度梯度提示（供优化参考）", ""])
    for h in hints[:5]:
      lines.append(
        f"- `{h['variable']}`（当前 `{h['current_value']}`）：建议方向 `{h['recommended_direction']}` "
        f"（分值灵敏度 `{h['score_sensitivity']}`，最紧裕度灵敏度 `{h['worst_margin_sensitivity']}`）"
      )

  unsat = report.get("unsat_core") or {}
  if int(unsat.get("conflict_count", 0)) > 0:
    lines.extend(["", "## 四、当前设计的冲突与调整线索", ""])
    lines.append(f"- 冲突条目数：**{unsat['conflict_count']}**，耦合变量：`{', '.join(unsat.get('coupled_variables') or [])}`")
    for mh in unsat.get("minimal_relaxation_hints") or []:
      lines.append(f"  - {mh}")

  lines.extend([
    "",
    "## 五、人工责任确认栏",
    "",
    "| 签核角色 | 责任人 | 结论 | 备注 / 风险接受声明 |",
    "| :--- | :--- | :--- | :--- |",
    "| 专业校审人 | 待签署 | [ ] 通过 / [ ] 退回 | 核对非零违例与外部求解器适用边界 |",
    "| 项目总工程师 | 待签署 | [ ] 批准 / [ ] 附条件批准 | 确认豁免条款及权重配置与业主要求一致 |",
  ])
  return "\n".join(lines) + "\n"


def run_judge(
  root: Path,
  *,
  mode: str = "strict-derived",
  pdk_overlay: Path | None = None,
  rule_profile: Path | None = None,
  cost_quota: Path | None = None,
  weights: str | Path | dict[str, Any] | None = None,
  weather_epw: Path | None = None,
  climate_profile: str = "temperate",
  write_outputs: bool = True,
) -> dict[str, Any]:
  """Execute domain-neutral verification, incremental cache lookup, and 5D valuation."""
  if mode not in {"fast", "full", "strict-derived"}:
    raise ProjectError(f"Unsupported judge mode: {mode!r}. Expected fast|full|strict-derived.")

  resolved_root = root.expanduser().resolve()
  project = inspect_project(resolved_root)
  if project is None:
    raise ProjectError(f"No texsys.toml found at {resolved_root}")

  provider = _discover_judge_provider(resolved_root)
  base_rules = provider.base_rules() if provider is not None else {}
  base_cost_quota = provider.default_cost_quota() if provider is not None and hasattr(provider, "default_cost_quota") else None
  preset_weights = provider.preset_weight_profiles() if provider is not None and hasattr(provider, "preset_weight_profiles") else None
  overlays: OverlayBundle = load_overlay_bundle(
    base_rules=base_rules,
    base_cost_quota=base_cost_quota,
    preset_weight_profiles=preset_weights,
    pdk_overlay_dir=pdk_overlay,
    rule_profile_path=rule_profile,
    cost_quota_path=cost_quota,
    weights_spec=weights,
  )

  def snapshot():
    inputs = _collect_project_input_digests(resolved_root, project.source, project.assets)
    if pdk_overlay and pdk_overlay.resolve() != resolved_root / "pdk-overlays":
      raise ProjectError("PDK overlays must be explicit project-local sources.")
    overlay_root = resolved_root / "pdk-overlays"
    if overlay_root.is_symlink():
      raise ProjectError("Invalid linked project PDK directory.")
    for path in sorted(overlay_root.rglob("*")):
      if path.is_symlink() or not path.resolve().is_relative_to(resolved_root):
        raise ProjectError("Invalid linked project PDK source.")
      if path.is_file():
        inputs[path.relative_to(resolved_root).as_posix()] = file_digest(path)
    for key, path in (("weather", weather_epw), ("rules", rule_profile), ("cost", cost_quota),
                      ("weights", weights if isinstance(weights, Path) else None)):
      if path:
        inputs["external:" + key] = file_digest(path.expanduser().resolve())
    return inputs

  input_digests = snapshot()
  cache_key = canonical_digest({
    "mode": mode,
    "inputs": input_digests,
    "judge": file_digest(Path(__file__)),
    "core": {name: file_digest(Path(__file__).with_name(name)) for name in (
      "locked_assets.py", "dependencies.py", "pdk.py", "overlays.py", "package_runtime.py", "derivation.py", "formal.py",
    )},
    "overlays": overlays.digest(),
    "climate_profile": climate_profile,
  }).split(":")[-1]

  cache_dir = resolved_root / project.build / "judge-cache"
  cache_file = cache_dir / f"{cache_key}.json"
  # A project writer can recalculate a record's self-digest. Always re-evaluate the physical gate.
  # Reuse an existing report artifact only after independent equality to the regenerated record.
  if cache_dir.is_symlink() or not cache_dir.resolve().is_relative_to(resolved_root) or cache_file.is_symlink():
    raise ProjectError("Judge cache must be a regular project-local artifact.")
  cached = None
  if cache_file.is_file():
    try:
      candidate = json.loads(cache_file.read_text(encoding="utf-8"))
      if isinstance(candidate, dict) and candidate.pop("record_digest", None) == canonical_digest(candidate):
        cached = candidate
    except (OSError, ValueError):
      pass

  # 1. Run formal SDL check if src/system.sdl.json exists
  formal_violations: list[dict[str, Any]] = []
  formal_unresolved: list[dict[str, Any]] = []
  if (resolved_root / project.source / "system.sdl.json").is_file():
    chk = check_project(resolved_root)
    for d in chk.diagnostics:
      d_rule = getattr(d, "rule", getattr(d, "code", "FORMAL-CHECK"))
      d_file = getattr(d, "file", getattr(d, "path", "src/system.sdl.json"))
      d_status = str(getattr(d, "status", getattr(d, "severity", "fail"))).lower()
      entry = {"rule": d_rule, "domain": "FORMAL", "target": d_file, "message": d.message}
      if d_status in {"fail", "error"}:
        formal_violations.append(entry)
      elif d_status != "pass":
        formal_unresolved.append({"reason": d_rule, "target": d_file, "message": d.message})

  # 2. Run domain judge provider if design document exists
  verification: dict[str, Any] = {"status": "pass", "violations": [], "unresolved": [], "waived_violations": []}
  valuation: dict[str, Any] = {
    "hard_gate": not formal_violations and not formal_unresolved,
    "total_score_100": 0.0,
    "diagnostic_score_100": 0.0,
    "weights": overlays.objective_weights,
    "dimensions": {},
    "top_bottlenecks": [],
    "sensitivity_hints": [],
    "unsat_core": {"conflict_count": 0, "rules": [], "coupled_variables": [], "minimal_relaxation_hints": []},
  }
  derivation_digest = ""
  design_source: dict[str, Any] = {}

  if provider is not None:
    found = provider.find_design_document(resolved_root, project.source)
    if found is not None:
      if hasattr(found, "document") and hasattr(found, "metadata"):
        _doc_path, design_doc = found.path, found.document
        design_source = dict(found.metadata)
        verify_kwargs = {"design_source": design_source}
      else:
        _doc_path, design_doc = found
        design_source = {
          "path": _doc_path.relative_to(resolved_root).as_posix(),
          "source_kind": "provider-design-input",
          "authority": "unclassified-design-input",
          "document_digest": canonical_digest(design_doc),
        }
        verify_kwargs = {}
      verification = provider.verify(resolved_root, design_doc, overlays, mode=mode, **verify_kwargs)
      derivation_digest = (verification.get("derivation_manifest") or {}).get("manifest_digest", "")
      # Combine formal + domain verdicts before valuation hard_gate
      all_v = formal_violations + list(verification.get("violations") or [])
      all_u = formal_unresolved + list(verification.get("unresolved") or [])
      verification["violations"] = all_v
      verification["unresolved"] = all_u
      verification["status"] = combine_statuses([
        verification["status"],
        "fail" if all_v else "pass",
        "indeterminate" if all_u else "pass",
      ])
      valuation = provider.valuate(
        resolved_root,
        design_doc,
        verification,
        overlays,
        weather_epw=weather_epw,
        climate_profile=climate_profile,
      )
    else:
      formal_unresolved.append({"reason": "MISSING-DESIGN-DOCUMENT", "target": project.source,
                                "message": "No design document to evaluate."})
      verification["violations"] = formal_violations
      verification["unresolved"] = formal_unresolved
      verification["status"] = "fail" if formal_violations else "indeterminate"

  if snapshot() != input_digests:
    raise ProjectError("Judge inputs changed during verification or valuation.")
  if verification["status"] == "pass" and valuation.get("hard_gate") is not True:
    verification["status"] = "indeterminate"
    verification["unresolved"].append({"reason": "valuation-basis-not-established", "target": "verification",
                                       "message": "Valuation has no matching verified operating point."})
  verdict = verification["status"]
  hard_gate = verdict == "pass"
  report: dict[str, Any] = {
    "schema_version": 1,
    "kind": "texsys-judge-report",
    "project_name": project.name,
    "mode": mode,
    "verdict": verdict,
    "exit_code": STATUS_TO_EXIT_CODE[verdict],
    "hard_gate": hard_gate,
    "score_100": float(valuation.get("total_score_100", 0.0)) if hard_gate else 0.0,
    "diagnostic_score_100": float(valuation.get("diagnostic_score_100", 0.0)),
    "weights": valuation.get("weights", {}),
    "weight_profile_name": overlays.weight_profile_name,
    "dimensions": valuation.get("dimensions", {}),
    "violations": verification.get("violations", []),
    "unresolved": verification.get("unresolved", []),
    "waived_violations": verification.get("waived_violations", []),
    "policy_warnings": list(verification.get("policy_warnings") or []) + list(valuation.get("policy_warnings") or []),
    "top_bottlenecks": valuation.get("top_bottlenecks", []),
    "sensitivity_hints": valuation.get("sensitivity_hints", []),
    "unsat_core": valuation.get("unsat_core", {}),
    "derived_bom": valuation.get("derived_bom", []),
    "applied_cost_quota": overlays.cost_quota,
    "derivation_digest": derivation_digest,
    "design_source": design_source,
    "overlay_digest": overlays.digest(),
    "cache_key": cache_key,
    "incremental_cache_hits": 0,
  }

  digest = canonical_digest(report)
  if verdict != "error" and cached is not None and canonical_digest(cached) == digest:
    report = cached
    report["incremental_cache_hits"] = 1
  elif verdict != "error":
    write_json(cache_file, {**report, "record_digest": digest})
  if write_outputs:
    report_json = resolved_root / project.build / "judge" / "judge-report.json"
    review_md = resolved_root / project.build / "judge" / "chief-engineer-review.md"
    write_json(report_json, report)
    review_md.parent.mkdir(parents=True, exist_ok=True)
    review_md.write_text(format_chief_engineer_review_markdown(report), encoding="utf-8")
    report["report_json_path"] = report_json.relative_to(resolved_root).as_posix()
    report["review_md_path"] = review_md.relative_to(resolved_root).as_posix()
  return report
