"""PB-10: Harbor L4 & TexSysGymEnv Possibility-Space Trajectory Diagnostic Analyzer."""

from __future__ import annotations

from texsys.formal import _load_json
from pathlib import Path
from typing import Any

from texsys.pyramid_trace import validate_pyramid_trace


class PyramidEpisodeTraceError(ValueError):
  exit_code = 2


def _collect_candidate_violations(trace: dict[str, Any], candidate_id: str) -> set[str]:
  evals = (trace.get("evaluations") or {}).get(candidate_id) or {}
  codes: set[str] = set()
  for sid, sc_eval in evals.items():
    if not isinstance(sc_eval, dict):
      continue
    diags = sc_eval.get("diagnostics") or []
    for d in diags:
      code = str(d.get("code") or d.get("rule") or "")
      if code:
        codes.add(f"{sid}:{code}")
    if sc_eval.get("status") not in ("pass", None) and not diags:
      codes.add(f"{sid}:FAIL")
  return codes


def analyze_pyramid_trace(trace: dict[str, Any], *, report_path: Path | None = None) -> dict[str, Any]:
  if not isinstance(trace, dict) or not trace.get("candidates"):
    raise PyramidEpisodeTraceError("Empty trace: no candidate steps found.")
  replay = validate_pyramid_trace(trace, training=True)
  candidates = list(trace["candidates"])

  explicit_steps = [c["step_idx"] for c in candidates if "step_idx" in c]
  if explicit_steps:
    if len(explicit_steps) != len(candidates):
      raise PyramidEpisodeTraceError("Inconsistent step_idx annotations across candidate sequence.")
    for expected, actual in enumerate(explicit_steps, start=explicit_steps[0]):
      if actual != expected:
        raise PyramidEpisodeTraceError(f"Broken step sequence: expected step_idx={expected}, got {actual}.")

  transitions: list[dict[str, Any]] = []
  seen_states: set[tuple[str, ...]] = set()
  thrash_steps = 0
  regression_steps = 0
  prev_violations: set[str] | None = None
  prev_cid: str | None = None

  for idx, cand in enumerate(candidates):
    cid = str(cand["candidate_id"])
    cur_v = _collect_candidate_violations(trace, cid)
    sig = tuple(sorted(cur_v))
    is_thrash = (idx > 0) and (sig in seen_states) and (len(cur_v) > 0)
    if is_thrash:
      thrash_steps += 1
    seen_states.add(sig)
    if prev_violations is not None:
      resolved = sorted(prev_violations - cur_v)
      induced = sorted(cur_v - prev_violations)
      if induced:
        regression_steps += 1
      transitions.append({
        "step": idx, "from_candidate": prev_cid, "to_candidate": cid,
        "edit_summary": (cand.get("edit_diff") or {}).get("summary", ""),
        "resolved_violations": resolved, "induced_violations": induced,
        "net_delta": len(cur_v) - len(prev_violations),
        "cross_domain_regression": bool(induced), "oscillation_thrash": is_thrash,
      })
    prev_violations, prev_cid = cur_v, cid

  n_steps = len(candidates)
  first_pareto = next((i for i, c in enumerate(candidates) if c.get("pareto_optimal")), None)
  conv_eff = round(1.0 / max(1, first_pareto), 4) if (first_pareto is not None and first_pareto > 0) else (1.0 if first_pareto == 0 else 0.0)
  thrash_rate = round(thrash_steps / max(1, n_steps - 1), 4)
  eco_survival = round(sum(1 for c in candidates if c.get("all_scenarios_pass")) / n_steps, 4)

  result = {
    "schema_version": 2, "scope": replay["scope"], "engineering_valid": False, "project_name": trace.get("project_name", "unknown"),
    "candidate_count": n_steps, "scenario_count": len(trace.get("scenarios") or []),
    "pareto_reached": first_pareto is not None, "first_pareto_step": first_pareto,
    "pareto_convergence_efficiency": conv_eff, "thrash_steps": thrash_steps,
    "thrash_rate": thrash_rate, "cross_domain_regression_steps": regression_steps,
    "eco_survival_rate": eco_survival, "pareto_frontier": list(trace.get("pareto_frontier") or []),
    "transitions": transitions,
  }

  if report_path is not None:
    md = [
      f"# 可能性空间演化轨迹诊断报告：{result['project_name']}", "",
      f"记录范围为 `{replay['scope']}`，不用于签核。", "",
      "## 1. 核心收敛指标", "",
      "| 指标 | 数值 |", "| :--- | :--- |",
      f"| 候选演化步数 | `{n_steps}` |",
      f"| 帕累托收敛效率 | `{conv_eff:.4f}` |",
      f"| 跨专业连带回归步数 | `{regression_steps}` |",
      f"| 无效打转率（Thrash Rate） | `{thrash_rate * 100:.1f}%` |",
      f"| 全工况存活率 | `{eco_survival * 100:.1f}%` |", "",
      "## 2. 跨步违例转移矩阵", "",
      "| 步序 | 迁移路径 | 消除违例 | 新诱发违例 | 净变化 |", "| :---: | :--- | :--- | :--- | :---: |",
    ]
    for tr in transitions:
      md.append(f"| {tr['step']} | `{tr['from_candidate']}` → `{tr['to_candidate']}` | {', '.join(tr['resolved_violations']) or '—'} | {', '.join(tr['induced_violations']) or '—'} | `{tr['net_delta']:+d}` |")
    md.append("")
    out = report_path.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(md), encoding="utf-8")
    result["report_path"] = str(out)
  return result


def analyze_pyramid_trace_file(trace_path: Path, *, workspace: Path | None = None, report_path: Path | None = None) -> dict[str, Any]:
  path = trace_path.expanduser().resolve()
  if not path.is_file():
    raise PyramidEpisodeTraceError(f"Trace file not found: {trace_path}")
  from texsys.pyramid_trace import load_pyramid_trace

  data = _load_json(path.read_text(encoding="utf-8"))
  if not isinstance(data, dict) or data.get("schema_version") != 1:
    data = load_pyramid_trace(path, workspace=workspace)
  return analyze_pyramid_trace(data, report_path=report_path)
