"""复算程序化 AIDC 参考工况。训练与留出评测均使用同一 Gym 动作和失效矩阵。"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys_datacenter import rl_env, synthesis
from texsys_datacenter.fault_matrix import DEFAULT_OUTAGES_S
from texsys_datacenter.rl_env import TexSysGymEnv, sample_procedural_scenario

DEFAULT_ACTION = {
  "row_count": 4,
  "aisle_width_m": 1.8,
  "cdu_topology": "end-of-row",
  "tcs_header_dn_mm": 150,
  "buffer_tank_m3": 10.0,
  "fws_supply_c": 18.0,
  "pid_profile": "balanced",
}


def _peak_warnings(matrix: dict[str, Any]) -> list[dict[str, Any]]:
  """Flag observed high-side clipping without claiming coverage between trajectory samples."""
  if not matrix:
    return []
  upper = matrix["plant"]["cdu_liberty"]["axes"]["fws_supply_c"][1]
  return [
    {"scenario": case["scenario"], "peak_buffer_c": peak, "cdu_table_max_fws_c": upper}
    for case in matrix["scenarios"]
    if (peak := case.get("thermal_limits", {}).get("peak_buffer_c")) is not None and peak > upper
  ]


def evaluate(*, split: str, seed: int, outages_s: list[int], action: dict[str, Any]) -> dict[str, Any]:
  """Record both the reset reference and one action, including the inputs affecting reward."""
  env = TexSysGymEnv(max_steps=1, fault_outages_s=outages_s)
  _, baseline = env.reset(seed=seed, split=split)
  _, reward, terminated, truncated, info = env.step(action)
  replay = {"split": split, "seed": seed, "outages_s": outages_s, "action": action}
  result = {
    "schema_version": 1,
    "kind": "texsys.aidc.fault-evaluation",
    "scope": (
      "独立的程序化 Gym 研究工况。采用通用参考曲线与灰箱响应，曲线额定值与合成设备额定值可不同，"
      "沿用参考求解器的查表限幅。仅比较单点扰动，未验证 UPS 电量或真实设备穿越能力。"
      "不代表 T04、T11 或工程签核。"
    ),
    "replay": replay,
    "model_digests": {p.name: file_digest(p) for p in (Path(rl_env.__file__), Path(synthesis.__file__))},
    "above_cdu_table_temperature": {
      "baseline": _peak_warnings(baseline["baseline_fault_matrix"]),
      "candidate": _peak_warnings(info.get("fault_matrix", {})),
    },
    "scenario": asdict(sample_procedural_scenario(seed, split)),
    "baseline": baseline,
    "evaluation": info,
    "status": info["status"],
    "reward": reward,
    "terminated": terminated,
    "truncated": truncated,
  }
  result["input_digest"] = canonical_digest({
    "replay": replay, "scenario": result["scenario"], "model_digests": result["model_digests"],
    "baseline": baseline["baseline_fault_matrix"]["input_digest"],
    "candidate": info.get("fault_matrix", {}).get("input_digest"),
  })
  result["digest"] = canonical_digest(result)
  return result


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  parser.add_argument("--replay", type=Path, help="从已有报告重算并比较结果摘要")
  parser.add_argument("--split", choices=("train", "heldout_test"))
  parser.add_argument("--seed", type=int)
  parser.add_argument("--outages-s", type=int, nargs="+")
  parser.add_argument("--action", help="完整的 Gym 动作 JSON")
  parser.add_argument("--buffer-tank-m3", type=float, help="仅调整动作中的蓄冷罐容积")
  args = parser.parse_args()
  previous_digest = None
  if args.replay and args.replay.resolve() == args.output.resolve():
    parser.error("重放需写入另一文件。")
  try:
    if args.replay:
      if any(x is not None for x in (args.split, args.seed, args.action, args.outages_s, args.buffer_tank_m3)):
        raise ValueError("重放与修改参数不能同时进行。")
      previous = json.loads(args.replay.read_text(encoding="utf-8"))
      if not isinstance(previous, dict) or previous.get("kind") != "texsys.aidc.fault-evaluation":
        raise ValueError("请选择由本入口生成的故障评测报告。")
      previous_digest = previous.pop("digest")
      if previous_digest != canonical_digest(previous):
        raise ValueError("源报告摘要不匹配。")
      settings = previous["replay"]
    else:
      settings = {
        "split": args.split or "train", "seed": 42 if args.seed is None else args.seed,
        "outages_s": args.outages_s or list(DEFAULT_OUTAGES_S),
        "action": DEFAULT_ACTION if args.action is None else json.loads(args.action),
      }
    action = settings["action"]
    if not isinstance(action, dict):
      raise ValueError("Action must be a JSON object.")
    if args.buffer_tank_m3 is not None:
      settings["action"] = {**action, "buffer_tank_m3": args.buffer_tank_m3}
    result = evaluate(**settings)
  except (KeyError, TypeError, OSError, ValueError) as exc:
    result = {"status": "error", "reason": str(exc)}
  write_json(args.output, result)
  matrix = result.get("evaluation", {}).get("fault_matrix", {})
  print(json.dumps({
    "status": result["status"], "reason": result.get("reason") or result.get("evaluation", {}).get("error"),
    "passed": matrix.get("passed_count"), "total": matrix.get("total_count"),
    "worst_margins": matrix.get("worst_margins"), "digest": result.get("digest"),
    **({"replay_matches": previous_digest == result.get("digest")} if previous_digest else {}),
  }, ensure_ascii=False))
  if previous_digest and previous_digest != result.get("digest"):
    return 3
  return {"pass": 0, "fail": 1, "indeterminate": 2, "error": 3}[result["status"]]


if __name__ == "__main__":
  raise SystemExit(main())
