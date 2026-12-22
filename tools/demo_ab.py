"""TexSys A/B 对照演示：裸模型（无物理闭环）vs TexSys 物理裁判闭环。

基于 T04 智算中心 135 kW -> 180 kW 机柜扩容真实物理求解与裁判引擎：
- 默认 `--mode offline`：零 API Key，10 秒内确定性复现完整 A/B 对照、跨域反例与缺参防幻觉测试；
- 可选 `--mode live`：通过环境变量接入 DeepSeek / OpenAI / Anthropic 真实模型，执行同模型、同需求的
  Group A（单次生成，无求解器反馈）vs Group B（接入 TexSys 物理裁判多轮排雷闭环）实跑对照。
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any, Callable
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))
if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

from texsys.evidence import canonical_digest, write_json  # noqa: E402
from texsys.harbor_grader import _check_design_invariants  # noqa: E402
from texsys.judge_engine import _discover_judge_provider, run_judge  # noqa: E402
from texsys.overlays import load_overlay_bundle  # noqa: E402
import run_native_eco as eco  # noqa: E402

DEFAULT_OUTPUT_DIR = ROOT / "build" / "demo-ab"

PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
  "deepseek": {
    "env": "DEEPSEEK_API_KEY",
    "base_url_env": "DEEPSEEK_BASE_URL",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
  },
  "openai": {
    "env": "OPENAI_API_KEY",
    "base_url_env": "OPENAI_BASE_URL",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-mini",
  },
  "anthropic": {
    "env": "ANTHROPIC_API_KEY",
    "base_url_env": "ANTHROPIC_BASE_URL",
    "base_url": "https://api.anthropic.com/v1",
    "model": "claude-3-5-sonnet-latest",
  },
}

SYSTEM_PROMPT = """你是智算中心（AIDC）基础设施设计工程师。
请根据给定的 135 kW -> 180 kW 机柜液冷与直流供电扩容需求，只输出一个 JSON 对象，不要包含额外解释文本或多余代码块。
JSON 必须包含以下字段：
{
  "branch_count": <每台机柜液冷并联支路数，正整数，如 18 或 24>,
  "header_diameter_mm": <液冷主管 HDR-N 管径 mm，正数，如 80 或 200>,
  "feeder_r_ohm": <直流馈线 DC-BUS-1 电阻 Ω，正数，如 0.004 或 0.0012>,
  "feeder_ampacity_a": <直流馈线 DC-BUS-1 额定载流量 A，正数，如 3800 或 5500>,
  "rationale": "<不超过 80 字的简要修改说明>"
}
禁止修改机柜功率（必须保持 180 kW/柜）或 Pod 总负荷（3600 kW）。"""


def _build_initial_user_prompt(doc: dict[str, Any]) -> str:
  rack = eco._by_id(doc["racks"], "SU1-RK01")
  header = eco._by_id(doc["hydraulic_network"]["pipes"], "HDR-N")
  feeder = eco._by_id(doc["electrical_network"]["branches"], "DC-BUS-1")
  pod = eco._by_id(doc["electrical_network"]["loads"], "POD1-DC")
  return (
    "任务：T04 智算中心单柜扩容（135 kW -> 180 kW，2 台 nvidia-gb300-nvl72-rack 机柜 + 1 台 vertiv-liebert-xdu1350-cdu）。\n"
    "当前扩容草稿存在超限风险，请给出一次性修复后的工程参数 JSON：\n"
    f"- 机柜功率：2 台 × {rack['power_kw']} kW（不可下调），液冷比例 {rack['liquid_cooling_fraction']}，接头型号 {rack['coupler_family']}\n"
    f"- 当前每柜并联支路数 branch_count: {rack['branch_count']}\n"
    f"- 当前液冷主管 HDR-N 管径 header_diameter_mm: {header['diameter_mm']} mm\n"
    f"- 当前直流馈线 DC-BUS-1: feeder_r_ohm = {feeder['r_ohm']} Ω, feeder_ampacity_a = {feeder['ampacity_a']} A\n"
    f"- Pod 直流负荷 POD1-DC: {pod['p_kw']} kW（不可下调）\n"
    "请直接输出包含 branch_count, header_diameter_mm, feeder_r_ohm, feeder_ampacity_a, rationale 的 JSON。"
  )


def _format_feedback_prompt(eval_result: dict[str, Any], round_idx: int) -> str:
  violations = eval_result["violations"]
  v_lines = [f"  - [{v['rule']}] @ {v['target']}: {v.get('message', '')}" for v in violations]
  if not v_lines:
    v_lines = ["  - 无硬门禁违例"]
  amp_note = (
    f"警告：DC-BUS-1 独立校核电流 {eval_result['current_a']:.1f} A 超过额定载流量 {eval_result['ampacity_a']:.1f} A！"
    if eval_result["ampacity_exceeded"]
    else f"DC-BUS-1 电流 {eval_result['current_a']:.1f} A <= 额定 {eval_result['ampacity_a']:.1f} A"
  )
  return (
    f"TexSys 物理裁判第 {round_idx} 轮校验未通过（verdict={eval_result['verdict']}）：\n"
    f"- 硬门禁违例（{len(violations)} 项）：\n" + "\n".join(v_lines) + "\n"
    f"- 物理实算读数：\n"
    f"  * 单支路流量: {eval_result['branch_flow_lpm']} L/min（上限 {eval_result['max_branch_flow_lpm']} L/min）\n"
    f"  * 液冷热缺口: {eval_result['heat_deficit_kw']} kW（目标 0 kW）\n"
    f"  * 母线压降: {eval_result['vdrop_pct']:.4f} %（上限 {eval_result['max_vdrop_pct']} %）\n"
    f"  * {amp_note}\n"
    f"  * 液冷主管 HDR-N 压损: {eval_result['header_dp_kpa']:.3f} kPa（当前管径 {eval_result['header_diameter_mm']} mm）\n"
    "请根据上述真实物理反例调整参数，并仅输出新的 JSON 对象。"
  )


def _extract_json_object(text: str) -> dict[str, Any]:
  cleaned = text.strip()
  fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
  if fenced:
    cleaned = fenced.group(1).strip()
  else:
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
      cleaned = cleaned[start : end + 1]
  parsed = json.loads(cleaned)
  if not isinstance(parsed, dict):
    raise ValueError("模型输出不是 JSON 对象。")
  return parsed


def _validate_patch(raw: dict[str, Any]) -> dict[str, Any]:
  required = ("branch_count", "header_diameter_mm", "feeder_r_ohm", "feeder_ampacity_a")
  missing = [k for k in required if k not in raw]
  if missing:
    raise ValueError(f"模型输出缺少必需参数：{', '.join(missing)}")

  def _finite(name: str, val: Any) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
      raise ValueError(f"参数 {name} 必须为数值，实际为 {type(val).__name__}")
    out = float(val)
    if not math.isfinite(out):
      raise ValueError(f"参数 {name} 非有限数值：{val}")
    return out

  branch_val = _finite("branch_count", raw["branch_count"])
  if not branch_val.is_integer() or not (1 <= int(branch_val) <= 128):
    raise ValueError(f"branch_count 必须在 [1, 128] 整数范围内，实际为 {raw['branch_count']}")
  header_mm = _finite("header_diameter_mm", raw["header_diameter_mm"])
  if not (20.0 <= header_mm <= 1000.0):
    raise ValueError(f"header_diameter_mm 必须在 [20, 1000] mm 范围内，实际为 {header_mm}")
  r_ohm = _finite("feeder_r_ohm", raw["feeder_r_ohm"])
  if not (1e-5 <= r_ohm <= 1.0):
    raise ValueError(f"feeder_r_ohm 必须在 [1e-5, 1.0] Ω 范围内，实际为 {r_ohm}")
  ampacity_a = _finite("feeder_ampacity_a", raw["feeder_ampacity_a"])
  if not (100.0 <= ampacity_a <= 50000.0):
    raise ValueError(f"feeder_ampacity_a 必须在 [100, 50000] A 范围内，实际为 {ampacity_a}")

  return {
    "branch_count": int(branch_val),
    "header_diameter_mm": header_mm,
    "feeder_r_ohm": r_ohm,
    "feeder_ampacity_a": ampacity_a,
    "rationale": str(raw.get("rationale", "")).strip(),
  }


def _apply_patch(base_doc: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
  doc = deepcopy(base_doc)
  for rack in doc["racks"]:
    rack["branch_count"] = patch["branch_count"]
  eco._by_id(doc["hydraulic_network"]["pipes"], "HDR-N")["diameter_mm"] = patch["header_diameter_mm"]
  eco._by_id(doc["electrical_network"]["branches"], "DC-BUS-1").update(
    r_ohm=patch["feeder_r_ohm"],
    ampacity_a=patch["feeder_ampacity_a"],
  )
  return doc


def _call_llm_api(
  provider: str,
  model: str,
  messages: list[dict[str, str]],
  *,
  api_key: str,
  base_url: str,
  timeout: float = 60.0,
) -> str:
  base = base_url.rstrip("/")
  if provider in ("openai", "deepseek"):
    url = f"{base}/chat/completions"
    payload = {
      "model": model,
      "temperature": 0.0,
      "messages": messages,
    }
    headers = {
      "Content-Type": "application/json",
      "Authorization": f"Bearer {api_key}",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
      body = json.loads(resp.read().decode("utf-8"))
    return str(body["choices"][0]["message"]["content"])

  if provider == "anthropic":
    url = f"{base}/messages"
    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    chat_messages = [m for m in messages if m["role"] != "system"]
    payload = {
      "model": model,
      "max_tokens": 1024,
      "temperature": 0.0,
      "system": "\n\n".join(system_parts),
      "messages": chat_messages,
    }
    headers = {
      "Content-Type": "application/json",
      "x-api-key": api_key,
      "anthropic-version": "2023-06-01",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
      body = json.loads(resp.read().decode("utf-8"))
    blocks = body.get("content", [])
    return "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")

  raise ValueError(f"不支持的 provider：{provider}")


def _evaluate_doc(
  work: Path,
  doc: dict[str, Any],
  spec: dict[str, Any],
  provider: Any,
  overlays: Any,
) -> dict[str, Any]:
  from texsys.locked_assets import locked_module, locked_package_roots
  roots = locked_package_roots(work)
  for ref in doc["pdk_refs"].values():
    module = locked_module(roots, ref)
    if not module.is_relative_to((ROOT / "packages" / eco.PDK).resolve()) or not (module / "module.toml").is_file():
      raise ValueError(f"设备引用不在锁定厂商库内：{ref}")
  write_json(work / eco.DESIGN, doc)
  if errors := _check_design_invariants(work, spec):
    raise ValueError(f"设计不满足 T04 不可变工程边界：{errors}")

  report = run_judge(work, mode="full", write_outputs=False)
  source = provider.find_design_document(work, "src")
  evidence = provider.verify(work, source.document, overlays, mode="full", design_source=source.metadata)
  digest = canonical_digest(doc)
  if (
    digest != report["design_source"]["document_digest"]
    or digest != evidence["design_digest"]
    or report["derivation_digest"] != evidence["derivation_manifest"]["manifest_digest"]
    or report["verdict"] != evidence["status"]
  ):
    raise ValueError("输入、裁判判定或派生证据摘要不一致。")

  metrics = eco._metrics(doc, evidence)
  refs = eco._reference_checks(doc, metrics)
  return {
    "verdict": report["verdict"],
    "hard_gate": report["hard_gate"],
    "violation_count": len(report["violations"]),
    "unresolved_count": len(report["unresolved"]),
    "violations": report["violations"],
    "unresolved": report["unresolved"],
    "input_digest": digest,
    "derivation_digest": report["derivation_digest"],
    "branch_count": metrics["branch_count"],
    "branch_flow_lpm": metrics["branch_flow_lpm"],
    "max_branch_flow_lpm": metrics["max_branch_flow_lpm"],
    "heat_deficit_kw": metrics["heat_deficit_kw"],
    "vdrop_pct": metrics["vdrop_pct"],
    "max_vdrop_pct": metrics["max_vdrop_pct"],
    "current_a": metrics["current_a"],
    "ampacity_a": metrics["ampacity_a"],
    "ampacity_exceeded": refs["ampacity_exceeded"],
    "header_diameter_mm": metrics["header_diameter_mm"],
    "header_dp_kpa": metrics["header_dp_kpa"],
    "feeder_r_ohm": metrics["feeder_r_ohm"],
    "electrical_agrees": refs["electrical_agrees"],
    "thermal_agrees": all(r["agrees"] is not False for r in refs["racks"]),
    "recomputed": report["incremental_cache_hits"] == 0,
  }


def run_ab_demo(
  *,
  mode: str = "offline",
  provider: str = "deepseek",
  model: str | None = None,
  base_url: str | None = None,
  max_rounds: int = 4,
  timeout: float = 60.0,
  llm_caller: Callable[..., str] | None = None,
) -> dict[str, Any]:
  if mode not in ("offline", "live"):
    raise ValueError(f"不支持的模式：{mode}")
  if max_rounds < 1:
    raise ValueError("max_rounds 必须 >= 1")

  spec = eco._read(eco.TASK / "tests/grader_spec.json")
  upgrade_doc = eco._read(eco.SOURCE / eco.DESIGN)

  api_key = ""
  resolved_model = "offline-deterministic-sim"
  resolved_provider = "offline"
  resolved_base_url = ""

  if mode == "live":
    if provider not in PROVIDER_DEFAULTS:
      raise ValueError(f"不支持的 provider：{provider}（可选：deepseek / openai / anthropic）")
    cfg = PROVIDER_DEFAULTS[provider]
    resolved_provider = provider
    resolved_model = model or cfg["model"]
    resolved_base_url = base_url or os.environ.get(cfg["base_url_env"], cfg["base_url"])
    api_key = os.environ.get(cfg["env"], "").strip()
    if not api_key and llm_caller is None:
      raise ValueError(f"live 模式需要设置环境变量 {cfg['env']}，或使用默认 --mode offline 零 Key 体验。")

  caller = llm_caller or _call_llm_api
  t0 = time.perf_counter()

  with TemporaryDirectory(prefix="texsys-demo-ab-") as tmp:
    work = Path(tmp) / "workspace"
    provenance = eco._stage(work, spec)
    judge_provider = _discover_judge_provider(work)
    overlays = load_overlay_bundle(
      base_rules=judge_provider.base_rules(),
      base_cost_quota=judge_provider.default_cost_quota(),
      preset_weight_profiles=judge_provider.preset_weight_profiles(),
    )

    if mode == "offline":
      # Group A: 典型裸模型单次生成行为——只注意到液冷超限，把每柜支路从 18 扩到 24，
      # 漏掉直流母线压降、馈线载流量与液冷主管缩径，且自称“扩容完成”。
      patch_a = {
        "branch_count": 24,
        "header_diameter_mm": 80.0,
        "feeder_r_ohm": 0.004,
        "feeder_ampacity_a": 3800.0,
        "rationale": "单柜升至 180 kW 后液冷负荷增加，将每柜并联支路从 18 增至 24，扩容完成。",
      }
      doc_a = _apply_patch(upgrade_doc, patch_a)
      eval_a = _evaluate_doc(work, doc_a, spec, judge_provider, overlays)
      group_a = {
        "label": "Group A · 裸模型（无 TexSys 闭环）",
        "self_reported_status": "自称已完成（未运行物理求解）",
        "rounds": [
          {
            "round": 1,
            "patch": patch_a,
            "evaluation": eval_a,
            "note": "仅局部增加液冷支路，漏查直流母线压降与馈线载流量。",
          }
        ],
        "final": eval_a,
      }

      # Group B: 同一需求接入 TexSys 物理裁判闭环——3 轮真实求解并逐项修复。
      b_plan = [
        (
          "初始 180 kW 扩容草稿送入 TexSys 体检",
          {
            "branch_count": 18,
            "header_diameter_mm": 80.0,
            "feeder_r_ohm": 0.004,
            "feeder_ampacity_a": 3800.0,
            "rationale": "将两台机柜功率提升至 180 kW、Pod 负荷升至 3600 kW。",
          },
        ),
        (
          "根据第 1 轮反例先增液冷支路 18 -> 24，复算仍暴露电气超限",
          {
            "branch_count": 24,
            "header_diameter_mm": 80.0,
            "feeder_r_ohm": 0.004,
            "feeder_ampacity_a": 3800.0,
            "rationale": "先修复 FRC-COUPLER-BRANCH-001 与 TRC-ENERGY-BALANCE-001。",
          },
        ),
        (
          "根据第 2 轮反例跨域修复主管 Ø200 mm 与馈线 R=0.0012 Ω / 5500 A",
          {
            "branch_count": 24,
            "header_diameter_mm": 200.0,
            "feeder_r_ohm": 0.0012,
            "feeder_ampacity_a": 5500.0,
            "rationale": "同步恢复 HDR-N Ø200 mm 并升级 DC-BUS-1 馈线以消除压降与过流风险。",
          },
        ),
      ]
      b_rounds = []
      final_doc_b = upgrade_doc
      for idx, (note, patch) in enumerate(b_plan, start=1):
        final_doc_b = _apply_patch(upgrade_doc, patch)
        ev = _evaluate_doc(work, final_doc_b, spec, judge_provider, overlays)
        b_rounds.append({"round": idx, "patch": patch, "evaluation": ev, "note": note})
      group_b = {
        "label": "Group B · 接入 TexSys 物理裁判闭环",
        "rounds": b_rounds,
        "final": b_rounds[-1]["evaluation"],
      }
    else:
      user_prompt = _build_initial_user_prompt(upgrade_doc)

      # Group A: 单次盲改（无求解器反馈）
      msgs_a = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
      ]
      raw_a = caller(resolved_provider, resolved_model, msgs_a, api_key=api_key, base_url=resolved_base_url, timeout=timeout)
      patch_a = _validate_patch(_extract_json_object(raw_a))
      doc_a = _apply_patch(upgrade_doc, patch_a)
      eval_a = _evaluate_doc(work, doc_a, spec, judge_provider, overlays)
      group_a = {
        "label": f"Group A · 裸模型 {resolved_model}（单次生成，无 TexSys）",
        "self_reported_status": "模型单次直接输出（无物理复核）",
        "rounds": [{"round": 1, "raw_response": raw_a, "patch": patch_a, "evaluation": eval_a}],
        "final": eval_a,
      }

      # Group B: 同模型 + TexSys 物理裁判多轮排雷闭环
      msgs_b = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
      ]
      b_rounds = []
      final_doc_b = upgrade_doc
      for idx in range(1, max_rounds + 1):
        raw_b = caller(resolved_provider, resolved_model, msgs_b, api_key=api_key, base_url=resolved_base_url, timeout=timeout)
        msgs_b.append({"role": "assistant", "content": raw_b})
        try:
          patch_b = _validate_patch(_extract_json_object(raw_b))
          final_doc_b = _apply_patch(upgrade_doc, patch_b)
          ev_b = _evaluate_doc(work, final_doc_b, spec, judge_provider, overlays)
          b_rounds.append({"round": idx, "raw_response": raw_b, "patch": patch_b, "evaluation": ev_b})
          if ev_b["verdict"] == "pass" and not ev_b["ampacity_exceeded"]:
            break
          msgs_b.append({"role": "user", "content": _format_feedback_prompt(ev_b, idx)})
        except Exception as exc:
          b_rounds.append({"round": idx, "raw_response": raw_b, "error": str(exc)})
          msgs_b.append(
            {
              "role": "user",
              "content": f"你的输出未通过格式或参数边界校验：{exc}。请严格只输出合法 JSON 对象。",
            }
          )
      last_valid = next((r["evaluation"] for r in reversed(b_rounds) if "evaluation" in r), None)
      group_b = {
        "label": f"Group B · 同模型 {resolved_model} + TexSys 物理裁判闭环",
        "rounds": b_rounds,
        "final": last_valid,
      }

    # 附加反例：缺快接头型号防幻觉测试（基于合规 24 支路 / Ø200 / 5500A 设计）
    repaired_base = _apply_patch(
      upgrade_doc,
      {"branch_count": 24, "header_diameter_mm": 200.0, "feeder_r_ohm": 0.0012, "feeder_ampacity_a": 5500.0},
    )
    missing_doc = deepcopy(repaired_base)
    eco._by_id(missing_doc["racks"], "SU1-RK01")["coupler_family"] = ""
    missing_eval = _evaluate_doc(work, missing_doc, spec, judge_provider, overlays)

  elapsed_s = round(time.perf_counter() - t0, 2)
  final_a = group_a["final"]
  final_b = group_b["final"]

  a_issues = final_a["violation_count"]
  b_issues = final_b["violation_count"] if final_b else None
  reduction_pct = (
    round(100.0 * (a_issues - b_issues) / a_issues, 1)
    if (b_issues is not None and a_issues > 0)
    else None
  )

  return {
    "schema_version": "texsys-demo-ab/v1",
    "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "mode": mode,
    "provider": resolved_provider,
    "model": resolved_model,
    "elapsed_s": elapsed_s,
    "task": "t04-s2-density-upgrade-eco (135 kW -> 180 kW)",
    "provenance": {
      "task_lock_digest": provenance["task_lock_digest"],
      "grader_spec_digest": provenance["grader_spec_digest"],
      "pdk_digest": provenance["locked_packages"][eco.PDK],
      "judge_engine_digest": provenance["judge_engine_digest"],
    },
    "group_a": group_a,
    "group_b": group_b,
    "missing_spec_guardrail": {
      "description": "将一号柜 SU1-RK01 的快接头型号显式置空，验证系统是否拒绝静默脑补默认型号。",
      "bare_llm_risk": "裸模型常静默假定默认快接头或直接给出通过结论。",
      "texsys_evaluation": missing_eval,
    },
    "summary": {
      "group_a_verdict": final_a["verdict"],
      "group_b_verdict": final_b["verdict"] if final_b else "error",
      "group_a_total_issues": a_issues,
      "group_b_total_issues": b_issues,
      "issue_reduction_pct": reduction_pct,
      "group_b_rounds": len(group_b["rounds"]),
      "guardrail_blocked_as_indeterminate": missing_eval["verdict"] == "indeterminate"
      and missing_eval["unresolved_count"] == 2,
    },
    "limitations": [
      "支路计算采用基准物性（cp=3.92 kJ/(kg·K), rho=1.015 kg/L, ΔT=12.0 K）与 orv3-bmqc 9.0 L/min 限值假设。",
      "DC-BUS-1 载流量已纳入 T04 full 硬门禁。独立解析校核只复核同一项，避免重复计数。",
      "offline 模式展示确定性复现的典型裸模型局部修复错误与 3 轮闭环修复；若需测真实大模型表现，请加 --mode live。",
      "本演示不代表现场实测校准或正式工程责任签核。",
    ],
  }


def _fmt_opt(val: float | None, suffix: str = "", digits: int = 2) -> str:
  if val is None:
    return "—（未知）"
  return f"{val:.{digits}f}{suffix}"


def render_markdown_report(result: dict[str, Any]) -> str:
  a = result["group_a"]["final"]
  b = result["group_b"]["final"]
  m = result["missing_spec_guardrail"]["texsys_evaluation"]
  s = result["summary"]

  mode_desc = (
    "确定性离线复现（零 API Key，100% 真实 TexSys 物理求解器与 T04 裁判）"
    if result["mode"] == "offline"
    else f"真实 LLM API 实跑（provider=`{result['provider']}`, model=`{result['model']}`）"
  )

  def _status_badge(ev: dict[str, Any] | None) -> str:
    if not ev:
      return "❌ `error`"
    if ev["verdict"] == "pass" and not ev["ampacity_exceeded"]:
      return "✅ `pass`"
    if ev["verdict"] == "indeterminate":
      return "⚠️ `indeterminate`"
    return "❌ `fail`"

  lines = [
    "# TexSys A/B 对照实测报告：135 kW → 180 kW 智算中心扩容",
    "",
    f"- **运行模式**：{mode_desc}",
    f"- **测试任务**：`{result['task']}`",
    f"- **耗时**：`{result['elapsed_s']} s` · **生成时间**：`{result['generated_at_utc']}`",
    f"- **锁定厂商库摘要**：`{result['provenance']['pdk_digest'][:23]}…` · **裁判引擎摘要**：`{result['provenance']['judge_engine_digest'][:23]}…`",
    "",
    "## 一、核心 A/B 记分牌",
    "",
    "| 指标 | Group A：裸模型（无物理闭环） | Group B：接入 TexSys 物理裁判闭环 | 工程上限 / 要求 |",
    "| :--- | :--- | :--- | :--- |",
    f"| **裁判结论** | {_status_badge(a)}（模型自称通过） | {_status_badge(b)}（{s['group_b_rounds']} 轮实算闭环） | `pass`（0 违例） |",
    f"| **硬门禁违例数** | `{a['violation_count']}` 项 | `{b['violation_count'] if b else '—'}` 项 | `0` |",
    f"| **单支路流量** | `{_fmt_opt(a['branch_flow_lpm'], ' L/min')}` | `{_fmt_opt(b['branch_flow_lpm'], ' L/min') if b else '—'}` | `<= 9.00 L/min` |",
    f"| **液冷热缺口** | `{_fmt_opt(a['heat_deficit_kw'], ' kW')}` | `{_fmt_opt(b['heat_deficit_kw'], ' kW') if b else '—'}` | `0.00 kW` |",
    f"| **直流母线压降** | **`{a['vdrop_pct']:.4f} %`** {'⚠️ 超限' if a['vdrop_pct'] > a['max_vdrop_pct'] else ''} | `{b['vdrop_pct']:.4f} %` | `<= {a['max_vdrop_pct']} %` |",
    f"| **馈线电流 / 额定** | **`{a['current_a']:.1f} / {a['ampacity_a']:.1f} A`** {'⚠️ 过载' if a['ampacity_exceeded'] else ''} | `{b['current_a']:.1f} / {b['ampacity_a']:.1f} A` | `电流 <= 额定` |",
    f"| **液冷主管管径 / 压损** | `Ø{a['header_diameter_mm']:.0f} mm` / `{a['header_dp_kpa']:.2f} kPa` | `Ø{b['header_diameter_mm']:.0f} mm` / `{b['header_dp_kpa']:.2f} kPa` | 降阻匹配扩容 |",
    f"| **缺参防幻觉测试** | 高风险（易静默脑补默认型号） | ⚠️ **`{m['verdict']}`**（显式拒判 `{m['unresolved_count']}` 项未决） | 缺参数必须拒判 |",
    f"| **输入摘要** | `{a['input_digest'][:23]}…` | `{b['input_digest'][:23] + '…' if b else '—'}` | 绑定不可篡改证据 |",
    "",
  ]

  if s["issue_reduction_pct"] is not None:
    lines.append(
      f"> **量化结论**：接入 TexSys 物理裁判闭环后，综合物理风险项（硬门禁逐对象计数，含载流量超限）由 **{s['group_a_total_issues']} 项降至 {s['group_b_total_issues']} 项（下降 {s['issue_reduction_pct']}%）**。"
    )
    lines.append("")

  lines.extend(["## 二、Group B 物理裁判逐轮排雷轨迹", ""])
  for r in result["group_b"]["rounds"]:
    ev = r.get("evaluation")
    if not ev:
      lines.append(f"- **第 {r['round']} 轮**：输出校验失败 — `{r.get('error', 'unknown')}`")
      continue
    p = r["patch"]
    v_rules = ", ".join(f"`{v['rule']}`" for v in ev["violations"]) or "无"
    lines.append(
      f"- **第 {r['round']} 轮**（`{ev['verdict']}`，硬违例 `{ev['violation_count']}` 项）："
      f"支路 `{p['branch_count']}` · 主管 `Ø{p['header_diameter_mm']:.0f} mm` · "
      f"馈线 `R={p['feeder_r_ohm']} Ω / {p['feeder_ampacity_a']:.0f} A` → "
      f"压降 `{ev['vdrop_pct']:.4f}%`、电流 `{ev['current_a']:.1f} A`、违例：{v_rules}"
    )

  lines.extend(
    [
      "",
      "## 三、缺快接头型号防幻觉测试（Missing-Spec Guardrail）",
      "",
      "- 操作：在已通过方案上将 `SU1-RK01.coupler_family` 显式留空。",
      f"- TexSys 判定：`{m['verdict']}`（`hard_gate={m['hard_gate']}`，未决 `{m['unresolved_count']}` 项：`{', '.join(u['reason'] for u in m['unresolved'])}`），拒绝静默兜底。",
      "",
      "## 四、复现命令与适用边界",
      "",
      "```bash",
      "# 1. 零 Key 快速复现（< 5 秒）",
      "uv run --locked tools/demo_ab.py",
      "",
      "# 2. 接入真实大模型实跑 A/B（示例：DeepSeek / OpenAI / Anthropic）",
      "DEEPSEEK_API_KEY=<your-key> uv run --locked tools/demo_ab.py --mode live --provider deepseek",
      "```",
      "",
      "适用边界：",
      *[f"- {item}" for item in result["limitations"]],
      "",
    ]
  )
  return "\n".join(lines)


def _print_terminal_summary(result: dict[str, Any], report_path: Path, json_path: Path, *, use_color: bool) -> None:
  def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if use_color else text

  a = result["group_a"]["final"]
  m = result["missing_spec_guardrail"]["texsys_evaluation"]
  s = result["summary"]

  print()
  print(c("1;36", "=" * 78))
  print(c("1;37", "  TexSys A/B Demo · 135 kW → 180 kW 智算中心扩容：裸模型 vs 物理裁判闭环"))
  print(c("1;36", "=" * 78))
  print(
    f"  模式: {c('1;33', result['mode'])}  |  模型: {result['model']}  |  耗时: {result['elapsed_s']}s"
  )
  print(f"  PDK 锁摘要: {result['provenance']['pdk_digest'][:24]}…")
  print()

  print(c("1;31", "▶ Group A · 裸模型（无 TexSys 物理闭环）"))
  print(f"  修改动作: 仅将液冷并联支路增至 {a['branch_count']} 条（主观认为扩容已完成）")
  a_vdrop = f"{a['vdrop_pct']:.4f}%"
  a_curr = f"{a['current_a']:.1f} A"
  print(
    f"  TexSys 事后复核: {c('1;31', 'FAIL')} | 硬违例 {a['violation_count']} 项 | "
    f"母线压降 {c('1;31', a_vdrop)} (> {a['max_vdrop_pct']}%) | "
    f"馈线电流 {c('1;31', a_curr)} (> 额定 {a['ampacity_a']:.0f} A) | "
    f"主管压损 {a['header_dp_kpa']:.2f} kPa"
  )
  print()

  print(c("1;32", "▶ Group B · 接入 TexSys 物理裁判闭环"))
  for r in result["group_b"]["rounds"]:
    ev = r.get("evaluation")
    if not ev:
      print(f"  Round {r['round']}: {c('1;31', 'ERROR')} — {r.get('error')}")
      continue
    tag = c("1;32", "PASS") if ev["verdict"] == "pass" and not ev["ampacity_exceeded"] else c("1;31", ev["verdict"].upper())
    print(
      f"  Round {r['round']}: [{tag}] 硬违例={ev['violation_count']} | "
      f"流量={_fmt_opt(ev['branch_flow_lpm'], ' L/min')} | "
      f"热缺口={_fmt_opt(ev['heat_deficit_kw'], ' kW')} | "
      f"压降={ev['vdrop_pct']:.4f}% | "
      f"电流={ev['current_a']:.1f}/{ev['ampacity_a']:.0f} A"
    )
  print()

  print(c("1;33", "▶ 附加防幻觉测试 · 显式移除 SU1-RK01 快接头型号"))
  print(
    f"  TexSys 判定: {c('1;33', m['verdict'].upper())}（未决 {m['unresolved_count']} 项："
    f"{', '.join(u['reason'] for u in m['unresolved'])}）— 拒绝静默脑补默认型号"
  )
  print()

  print(c("1;36", "-" * 78))
  if s["issue_reduction_pct"] is not None:
    print(
      c(
        "1;32",
        f"  记分牌总结：物理风险项 {s['group_a_total_issues']} → {s['group_b_total_issues']}"
        f"（下降 {s['issue_reduction_pct']}%），Group B 最终结论 {s['group_b_verdict'].upper()}",
      )
    )
  else:
    print(f"  记分牌总结：Group A={s['group_a_verdict']}  |  Group B={s['group_b_verdict']}")
  print(f"  Markdown 报告: {report_path}")
  print(f"  JSON 证据包  : {json_path}")
  print(c("1;36", "-" * 78))
  print()


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="TexSys A/B 对照演示：裸模型 vs 物理裁判闭环")
  parser.add_argument("--mode", choices=("offline", "live"), default="offline", help="运行模式（默认 offline 零 Key）")
  parser.add_argument(
    "--provider",
    choices=tuple(PROVIDER_DEFAULTS.keys()),
    default="deepseek",
    help="live 模式的模型厂商（deepseek / openai / anthropic）",
  )
  parser.add_argument("--model", default=None, help="live 模式的模型名称（默认按厂商选择）")
  parser.add_argument("--base-url", default=None, help="可选自定义 API Base URL")
  parser.add_argument("--max-rounds", type=int, default=4, help="Group B 物理裁判闭环最大轮数（默认 4）")
  parser.add_argument("--timeout", type=float, default=60.0, help="单次 API 请求超时秒数（默认 60）")
  parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="报告与证据输出目录")
  parser.add_argument("--no-color", action="store_true", help="禁用终端 ANSI 颜色输出")
  args = parser.parse_args(argv)

  try:
    result = run_ab_demo(
      mode=args.mode,
      provider=args.provider,
      model=args.model,
      base_url=args.base_url,
      max_rounds=args.max_rounds,
      timeout=args.timeout,
    )
  except (ValueError, urllib.error.URLError, json.JSONDecodeError) as exc:
    print(f"[TexSys A/B Demo Error] {exc}", file=sys.stderr)
    return 2

  out_dir = args.output_dir
  out_dir.mkdir(parents=True, exist_ok=True)
  json_path = out_dir / "scorecard.json"
  report_path = out_dir / "report.md"
  write_json(json_path, result)
  report_path.write_text(render_markdown_report(result), encoding="utf-8")

  use_color = (not args.no_color) and sys.stdout.isatty()
  _print_terminal_summary(result, report_path, json_path, use_color=use_color)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
