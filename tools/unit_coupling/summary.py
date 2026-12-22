"""从各次扫描生成复核摘要、控制状态覆盖和反例记录。"""

from collections import Counter

from texsys.evidence import canonical_digest
from texsys.status import combine_statuses
from .simulation import point
from .views import LABELS


def summary(ctx, cases, mdr):
  states = Counter()
  transitions = Counter()
  for case in cases.values():
    for item in case["transitions"]:
      transitions[item["transition_id"]] += 1
    states.update(case["visited"])
  all_states = set(ctx["fsm"].states)
  all_transitions = {s.id for s in ctx["fsm"].transitions}
  decisions = {name: v["audit"]["status"] for name, v in cases.items()}
  return {
    "schema_version": 1,
    "kind": "texsys.aidc.unit-commissioning",
    "status": combine_statuses(decisions.values()),
    "input_digest": ctx["digest"],
    "dc05": ctx["base_digest"],
    "decisions": decisions,
    "counts": dict(Counter(decisions.values())),
    "authority": ctx["e10"]["authority"],
    "engineering_release": False,
    "signed": False,
    "verified_service_kw": None,
    "cases_digest": canonical_digest(cases),
    "mdr": {k: mdr[k] for k in ("due", "delivery", "assessments_due", "blocked")},
    "coverage": {
      "states": len(states),
      "transitions": len(transitions),
      "not_observed": sorted(all_states - states.keys()),
      "unused": sorted(all_transitions - transitions.keys()),
      "hits": dict(transitions),
    },
  }


def report(ctx, cases, proof, sweep):
  m = ctx["model"]
  e = ctx["e10"]
  cover = proof["coverage"]
  rows = [
    "# S2-Hall 联合仿真与虚拟联动复核",
    "",
    "**设计态试验。综合挑战存在失败，禁止签发。**" if proof["status"] == "fail" else "**设计态试验，禁止签发。**",
    "",
    f"输入 `{proof['input_digest']}`。双柜稳态依据 `{proof['dc05']}`。",
    "",
    "供电合格、冷源出力、供液温度和恢复是独立判据。已知反例保留失败，缺少反馈保持未决。下列数值均为假设下的计算结果。",
    "",
    "[运行顺序](SOO.md) · [联锁矩阵](interlocks.csv) · [测点](points.csv) · [试验脚本](IST.md) · [交付记录](mdr.json) · [双柜图模](dc05/M-01.svg)",
    "",
    "## 工况与首次异常",
    "",
    f"扫描间隔 {e['scan_s']} s，判定至第 {e['end_s']} 秒。供液研究限值 {e['maximum_supply_c']} °C。"
    f"恢复要求为回到 RUN、五处供液不高于 {e['recovered_supply_c']} °C 且供电与流量保持有效，连续 {e['recovered_hold_s']} s。"
    f"延长观察至第 {e['extension_end_s']} 秒，仅用于记录迟到恢复。工况名称链接至逐秒轨迹。",
    "",
    "| 虚拟工况 | 结果 | 峰值 °C | 首次供液超限 s | 确认恢复 s | 影响 kW | 首个异常或缺口 |",
    "|---|---|---:|---:|---:|---:|---|",
  ]
  for s in e["scenarios"]:
    name = s["id"]
    v = cases[name]
    a = v["audit"]
    peak = a["peak_c"]
    first = a["first_temperature"]
    issue = a["first_issue"]
    reason = issue["reason"] + f" @ {issue['at_s']:.2f} s" if issue else a["gaps"][0] if a["gaps"] else "—"
    if v["truncated"]:
      reason += "，热模型截断"
    rows.append(
      f"| [{s['title']}](traces/{name}.csv) | {LABELS[a['status']]} | {peak:.3f} | {first['at_s'] if first else '—'} | {a['recovery_confirmed_s'] or '—'} | {a['affected_it_kw']} | {reason} |"
    )
  rows += [
    "",
    "影响负荷按超限、低流量、断电或未及时恢复的供液范围去重。数值为零也可能缺证。仅电源中断时累计未供 IT 电量。截断行的峰值只覆盖停止外推前的样本。",
    "",
    "## 电源、冷量和仪表的时间差",
    "",
  ]
  for name in ("transfer", "delayed", "hidden", "locked", "ups"):
    d = cases[name]
    a = d["audit"]
    ev = d["events"]
    energy = d["balance"]

    def ts(key, events=ev):
      return f"{events[key]:g} s" if key in events else "未确认"

    rows += [
      f"### {name} · {LABELS[a['status']]}",
      "",
      f"开阀到位 {ts('open_proof_s')}，合格电源 {ts('qualified_s')}，投冷许可 {ts('plant_permit_s')}，满出力 {ts('full_capacity_s')}。"
      f"放冷 {energy['discharged_kj'] / 3600:.3f} kWh，后备电量消耗 {energy['ups_kj'] / 3600:.3f} kWh，未供 IT 电量 {a['unserved_it_kwh']:.3f} kWh。",
      "",
    ]
    if name == "hidden":
      s = a["points"][point(d["active"])]
      rows += [
        f"在用 CDU 供液物理峰值 {s['peak_c']:.3f} °C，同点读数峰值 {s['peak_reading_c']:.3f} °C。"
        "测温漂移仅改变该点的读数与报警。独立判定仍保留物理超限。",
        "",
        "![长延迟与测温负漂移](D16.svg)",
        "",
      ]
    if name == "locked":
      rows += ["到位与吸热分别核对。零放冷热量不能凭行程反馈消除失效。", ""]
  rows += [
    "## 有效蓄冷量敏感性",
    "",
    sweep["scope"],
    "",
    "| 工况 | 有效冷量 kWh | 物理确认 s | 含仪表误差确认 s | 供液峰值 °C | 已用 kWh | 结果 |",
    "|---|---:|---:|---:|---:|---:|---|",
  ]
  for p in sweep["samples"]:
    suffix = " · 加密" if p["mesh"] > 1 else ""
    rows.append(
      f"| {p['id']}{suffix} | {p['useful_kwh']} | {p['physics_s'] or '—'} | {p['reading_s'] or '—'} | {p['peak_c']:.3f} | {p['used_kwh']:.3f} | {LABELS[p['status']]} |"
    )
  rows += [
    "",
    "确认时间包括连续保持时长。加密行使用半步长及双倍分格。详细判定见 [sensitivity.json](sensitivity.json)。",
    "",
  ]
  rows += [
    "## 复核依据和适用范围",
    "",
    f"- {len(cases)} 个场景访问 {cover['states']} 个状态和 {cover['transitions']} 条转移。未命中转移为 {cover['unused']}。静态可达性和动态命中均不证明完备安全性。",
    f"- 蓄冷 {m['store']['useful_kwh']} kWh 为一次侧有效冷量，后备 {m['backup']['usable_ups_kwh']} kWh 为输入端等效电量，二者不相加。阀门、一次系统及备用为试算逻辑对象，未获实装确认。",
    "- 沿原管段和柜内支路混合水容求解。停流时保留滞水和负载发热。隔离支路断流时不自动把全部热量转移给另一组。无冷板热阻和结温验证。",
    f"- 按全轨迹检查电热与储量，最大累计收支残差 {max(abs(v['balance']['integrated_residual_kj']) for v in cases.values()):.3g} kJ。判定窗最大时间步差 {max(v['audit']['max_step_difference_k'] for v in cases.values()):.4f} K，空间加密差 {max(v['audit']['max_mesh_difference_k'] for v in cases.values()):.4f} K。差值仅指示离散误差。",
    "- 恒流绝热供液支管另按流体输运时间复核。缺少真实泵阀反馈、热交换器工况曲线、可用蓄冷保证和现场见证。控制动作和设备性能均不得用于现场指令。",
    "",
    f"独立判据 `{e['id']}`。轨迹摘要、逐点越限区间、迟到恢复、能量和输运复核见 [cases.json](cases.json)。未决外部依据仍在 [mdr.json](mdr.json) 中。",
  ]
  return "\n".join(rows) + "\n"
