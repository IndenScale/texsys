"""TexSys A/B 对照演示（offline 确定性与 live 闭环）的回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools import demo_ab  # noqa: E402


@pytest.mark.integration
def test_demo_ab_offline_cli_end_to_end(tmp_path: Path) -> None:
  out_dir = tmp_path / "ab-out"
  rc = demo_ab.main(["--mode", "offline", "--output-dir", str(out_dir), "--no-color"])
  assert rc == 0

  scorecard_path = out_dir / "scorecard.json"
  report_path = out_dir / "report.md"
  assert scorecard_path.is_file() and report_path.is_file()

  raw_json = scorecard_path.read_text(encoding="utf-8")
  assert str(ROOT) not in raw_json and str(tmp_path) not in raw_json and "texsys-demo-ab-" not in raw_json

  data = json.loads(raw_json)
  assert data["schema_version"] == "texsys-demo-ab/v1"
  assert data["mode"] == "offline"
  assert data["summary"]["group_a_verdict"] == "fail"
  assert data["summary"]["group_b_verdict"] == "pass"
  assert data["summary"]["group_a_total_issues"] == 2
  assert data["summary"]["group_b_total_issues"] == 0
  assert data["summary"]["issue_reduction_pct"] == 100.0
  assert data["summary"]["group_b_rounds"] == 3
  assert data["summary"]["guardrail_blocked_as_indeterminate"] is True

  assert data["group_a"]["final"]["violation_count"] == 2
  assert data["group_a"]["final"]["ampacity_exceeded"] is True
  assert data["group_b"]["final"]["violation_count"] == 0
  assert data["group_b"]["final"]["ampacity_exceeded"] is False
  assert data["group_b"]["final"]["electrical_agrees"] is True
  assert data["group_b"]["final"]["thermal_agrees"] is True

  report_md = report_path.read_text(encoding="utf-8")
  assert "核心 A/B 记分牌" in report_md
  assert "下降 100.0%" in report_md
  assert "indeterminate" in report_md


@pytest.mark.integration
def test_demo_ab_live_loop_uses_real_counterexamples() -> None:
  seen_feedback: list[str] = []
  calls = {"count": 0}

  def fake_llm(
    provider: str,
    model: str,
    messages: list[dict[str, str]],
    **kwargs: Any,
  ) -> str:
    calls["count"] += 1
    assert provider == "deepseek"
    assert model == "deepseek-chat"
    if len(messages) == 2:
      # Group A（第 1 次）与 Group B 第 1 轮：只加支路、忘改母线
      return json.dumps(
        {
          "branch_count": 24,
          "header_diameter_mm": 80,
          "feeder_r_ohm": 0.004,
          "feeder_ampacity_a": 3800,
          "rationale": "仅增支路",
        }
      )
    # Group B 第 2 轮：应收到真实物理反例，再给出跨域修复
    seen_feedback.append(messages[-1]["content"])
    return (
      "```json\n"
      + json.dumps(
        {
          "branch_count": 24,
          "header_diameter_mm": 200,
          "feeder_r_ohm": 0.0012,
          "feeder_ampacity_a": 5500,
          "rationale": "按反例同步修复主管与馈线",
        }
      )
      + "\n```"
    )

  result = demo_ab.run_ab_demo(
    mode="live",
    provider="deepseek",
    max_rounds=3,
    llm_caller=fake_llm,
  )
  assert calls["count"] == 3  # 1x Group A + 2x Group B
  assert len(seen_feedback) == 1
  assert "RULE-PROFILE-MAX_BUSWAY_VDROP_PCT" in seen_feedback[0]
  assert "4634.2" in seen_feedback[0]
  assert result["summary"]["group_a_verdict"] == "fail"
  assert result["summary"]["group_b_verdict"] == "pass"
  assert result["summary"]["group_b_rounds"] == 2
  assert result["summary"]["issue_reduction_pct"] == 100.0


def test_demo_ab_live_requires_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
  monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
  rc = demo_ab.main(["--mode", "live", "--provider", "deepseek", "--output-dir", str(tmp_path)])
  assert rc == 2


@pytest.mark.parametrize(
  "bad_patch",
  [
    {"branch_count": 24},  # 缺字段
    {"branch_count": 0, "header_diameter_mm": 200, "feeder_r_ohm": 0.0012, "feeder_ampacity_a": 5500},
    {"branch_count": 24.5, "header_diameter_mm": 200, "feeder_r_ohm": 0.0012, "feeder_ampacity_a": 5500},
    {"branch_count": True, "header_diameter_mm": 200, "feeder_r_ohm": 0.0012, "feeder_ampacity_a": 5500},
    {"branch_count": 24, "header_diameter_mm": 200, "feeder_r_ohm": -0.001, "feeder_ampacity_a": 5500},
    {"branch_count": 24, "header_diameter_mm": float("nan"), "feeder_r_ohm": 0.0012, "feeder_ampacity_a": 5500},
  ],
)
def test_validate_patch_rejects_invalid_and_oob(bad_patch: dict[str, Any]) -> None:
  with pytest.raises(ValueError):
    demo_ab._validate_patch(bad_patch)
