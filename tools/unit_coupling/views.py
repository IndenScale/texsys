"""从冻结判据、实际控制定义和测点绑定投影虚拟联动复核资料。"""

import csv
import json

from .simulation import point, protected

INPUTS = {
  "run": "运行请求",
  "power": "控制电源可用",
  "source": "外部电源合格",
  "flow": "活动 CDU 流量证实",
  "ready": "冷源重启就绪",
  "stable": "冷源满出力",
  "reset": "复位请求",
}
OUTPUTS = {"pump": "循环泵请求", "cool": "冷源投运许可", "store": "放冷阀开请求"}
LABELS = {"pass": "通过", "fail": "失败", "indeterminate": "未决"}


def save(path, header, rows):
  with path.open("w", encoding="utf-8-sig", newline="") as stream:
    w = csv.writer(stream, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)


def trace(root, run):
  tags = sorted(run["trace"][0]["physical"])
  reads = sorted(run["trace"][0]["readings"])
  names = ["plant", "storage", "input", "hx"]
  cols = [
    "t_s",
    "state",
    *INPUTS,
    *OUTPUTS,
    "pump_running",
    "valve_fraction",
    "plant_capacity_kw",
    "cold_kwh",
    "ups_kwh",
    "demand_kw",
    "it_kw",
    "fws_c",
    "hot_return_c",
    "peak_rack_out_c",
    "isolated",
    "bad_quality",
    "alarms",
    *[n + "_interval_kj" for n in names],
    *tags,
    *[s + "/reading" for s in reads],
  ]

  def rows():
    for r in run["trace"]:
      yield [
        r["t"],
        r["state"],
        *[int(r["inputs"][k]) for k in INPUTS],
        *[int(r["commands"][k]) for k in OUTPUTS],
        int(r["pump_running"]),
        r["valve_fraction"],
        r["available_plant_kw"],
        r["cold_kwh"],
        r["reserve_kwh"],
        r["demand_kw"],
        r["it_kw"],
        r["fws_c"],
        r["hot_return_c"],
        r["peak_rack_out_c"],
        r["closed"],
        ",".join(r["bad_quality"]),
        ",".join(r["alarms"]),
        *[r.get("interval_kj", {}).get(n) for n in names],
        *[r["physical"][k] for k in tags],
        *[r["readings"][k] for k in reads],
      ]

  save(root / "traces" / (run["id"] + ".csv"), cols, rows())


def logic(node):
  if not node:
    return "无条件"
  for op, joiner in (("all", " 且 "), ("any", " 或 ")):
    if op in node:
      return "（" + joiner.join(logic(k) for k in node[op]) + "）"
  if "not" in node:
    return "非" + logic(node["not"])
  if "value" not in node:
    raise ValueError("SOO 未支持的条件")
  name = node.get("var") or node.get("quality")
  tag = (INPUTS | OUTPUTS).get(name, name)
  if "quality" in node:
    tag += "信号质量"
  v = node["value"]
  if type(v) is bool:
    v = "真" if v else "假"
  return f"{tag} {node['op']} {v}"


def control(root, ctx):
  fsm = ctx["fsm"]
  m = ctx["model"]
  ctl = m["control"]
  states = {k: [int(s.outputs.get(out, fsm.outputs[out].default)) for out in OUTPUTS] for k, s in fsm.states.items()}
  with (root / "dc05/points.csv").open(encoding="utf-8-sig") as stream:
    before = {s["测点"]: s for s in csv.DictReader(stream)}
  if before.keys() != ctx["data"]["assembly"]["points"].keys():
    raise ValueError("联锁点位遗漏")
  signals = []
  for key, item in sorted(before.items()):
    linked = key.rsplit("/", 1)[0] + "/V"
    if linked != item["邻接阀"] or not item["阀门 GlobalId"]:
      raise ValueError("邻接阀身份不符")
    kind = key[-2:]
    use = "管网试算"
    if kind == "FT":
      use = "活动 CDU 循环证明" if item["对象"] in ctx["e10"]["cdus"] else "柜侧最低流量验证"
    if kind == "TT" and key.startswith("supply/"):
      use = "供液监测与独立判定"
    signals.append(
      [
        key,
        item["对象"],
        item["物理量"],
        {"FT": "L/min", "TT": "°C", "PT": "kPa(g)"}[kind],
        use,
        linked,
        item["阀门 GlobalId"],
        "测点需求，未实装",
      ]
    )
  for k, v in (INPUTS | OUTPUTS).items():
    signals.append([k, fsm.model, v, "1", "状态机输入" if k in INPUTS else "状态机输出", "", "", "逻辑量，接线待证"])
  for key, obj, unit, desc in [
    ("valve_fraction", m["store"]["valve"], "1", "阀位反馈"),
    ("storage_interval_kj", m["store"]["asset"], "kJ", "放冷热量"),
    ("cold_kwh", m["store"]["asset"], "kWh", "可用冷量"),
    ("fws_c", m["primary"]["asset"], "°C", "一次混合水温"),
    ("plant_capacity_kw", m["primary"]["asset"], "kW", "恢复出力上限"),
    ("ups_kwh", "UPS-A / UPS-B", "kWh", "等效后备电量"),
  ]:
    signals.append([key, obj, desc, unit, "模拟状态", "", "", "研究假设，无实物反馈"])
  save(root / "points.csv", ["标识", "对象", "名称", "单位", "用途", "邻接阀", "邻接阀 GlobalId", "状态"], signals)
  transitions = []
  matrix = []
  prose = [
    "# S2-Hall 运行顺序说明书 · 研究稿",
    "",
    f"控制定义 `{fsm.model}`，摘要 `{ctx['checks']['digest']}`。本文件供虚拟联动复核。真实接线、供电切换、设备能力和授权未确认。",
    "",
    "## 采样与执行",
    "",
    f"预置 {fsm.initial_state}，按 1 s 扫描。先更新外部事件，读取上一拍执行请求与当前设备可用性，再求一次最高优先级转移。"
    "同优先级按标识排序。物理模型按新输出推进到下一次扫描，信号质量单列。闭锁时以物理电源状态约束泵是否真正运行。",
    "",
    f"流量证明取在用 CDU 供液 FT，门槛 {ctl['flow_proof_lpm']} L/min。在用 CDU 和四组机柜供液 TT 达到 {ctl['alarm_c']} °C 置监视报警，"
    f"不高于 {ctl['clear_c']} °C 时复归。读数无效时保持前一报警并记录信号质量。报警不直接改变热源和独立验收判据。",
    "",
    f"假设一次侧放冷阀 `{m['store']['valve']}` 全行程 {m['store']['stroke_s']} s。阀门开到位与实际放冷热量分别验证。"
    "备用合格后由设备重启延迟和独立出力斜坡约束冷源。满出力反馈与柜侧恢复分别记录。",
    "",
    "## 模式与请求",
    "",
    "| 模式 | 循环泵 | 冷源许可 | 放冷开阀 | 最短驻留 s |",
    "|---|---:|---:|---:|---:|",
  ]
  for name, row in states.items():
    prose.append(f"| {name} | " + " | ".join(map(str, row)) + f" | {fsm.states[name].min_dwell_s:g} |")
  prose += ["", "## 转移与联锁", ""]
  for tr in sorted(fsm.transitions, key=lambda t: (-t.priority, t.id)):
    cond = logic(tr.guard)
    src = "、".join(tr.sources)
    wait = tr.after_s or 0.0
    transitions.append([tr.id, src, tr.target, tr.priority, tr.preemptive, wait, tr.debounce_s, cond, tr.reason])
    matrix.append([tr.id, src, cond, tr.priority, tr.target, *states[tr.target], tr.reason])
    prose.extend(
      [
        f"### {tr.id} · {tr.target}",
        "",
        tr.reason,
        "",
        f"适用模式为 {src}。优先级 {tr.priority}，{'可抢占' if tr.preemptive else '遵守驻留时间'}，"
        f"等待 {wait:g} s，条件连续有效 {tr.debounce_s:g} s。",
        "",
        f"触发条件为 {cond}。",
        "",
      ]
    )
  prose += ["## 运行不变量", ""]
  for inv in fsm.safety_invariants:
    prose.append(f"- {inv.id}　{inv.description}  {logic(inv.condition)}")
  (root / "SOO.md").write_text("\n".join(prose) + "\n", encoding="utf-8")
  save(
    root / "transitions.csv",
    ["转移", "起点", "终点", "优先级", "可抢占", "等待 s", "去抖 s", "逻辑", "意图"],
    transitions,
  )
  save(root / "interlocks.csv", ["转移", "起点", "条件", "优先级", "终点", *OUTPUTS.values(), "意图"], matrix)


def tests(root, ctx):
  e = ctx["e10"]
  m = ctx["model"]
  out = [
    "# S2-Hall 综合联动试验脚本草案",
    "",
    f"依据 `{e['id']}`。{e['authority']}",
    "",
    "## 前提与独立判定",
    "",
    "核对同版项目输入、选用电源列和 CDU、隔离范围、支路配对、测点身份、时间同步与误差预算。基线需处于稳态。"
    "以下注入仅作用于仿真。现场方案、风险控制、终止和恢复授权均须由项目责任方另行审定。",
    "",
    f"- 从 {e['start_s']} s 记录至 {e['end_s']} s，每 {e['scan_s']} s 一次。两柜各 {e['rack_kw']} kW。仅计划卸载时段免除满载要求。切换工况要求不中断。每支路流量至少为参考点的 {e['flow_fraction_min']:.0%}。",
    f"- 在用 CDU 与四个柜侧供液点温度不超过 {e['maximum_supply_c']} °C。测温误差按 ±{e['sensor_error_k']} K 试算。失联、误差跨限或缺少证据时保持未决，保留已发现的失败。",
    f"- 失电时 {e['stroke_limit_s']} s 内分别核对阀位和实际放冷。{e['backup_limit_s']} s 内核对备用供电，合格后至少等待 {e['minimum_restart_s']} s。记录投冷许可、实际排热与出力到位。",
    f"- 恢复须回到 RUN，保持供电、流量和有效反馈，所有受检供液点回落至 {e['recovered_supply_c']} °C 以内并持续 {e['recovered_hold_s']} s，且保持至验收窗口结束。延长观察不追认原窗口通过。",
    "- 超出介质试算域时停止热外推并保留首个越界。脚本仅填写预期和观测对象。实测值、见证和签署栏留空。",
    "",
    "## 逐案注入与见证",
    "",
  ]
  records = []
  for s in e["scenarios"]:
    active, rail = s.get("active", "XDU-01"), s.get("rail", "A")
    tags = protected(ctx, active)
    inj = {k: v for k, v in s.items() if k not in ("active", "rail", "id", "title", "type")}
    if s["type"] == "transfer":
      inj = {
        "utility_loss_s": 0,
        "qualified_s": m["backup"]["qualify_s"],
        "restart_s": m["backup"]["restart_s"],
        "stroke_s": m["store"]["stroke_s"],
        "ramp_s": m["backup"]["ramp_s"],
        "store_kwh": m["store"]["useful_kwh"],
        "ups_kwh": m["backup"]["usable_ups_kwh"],
        **inj,
      }
    elif s["type"] == "cycle":
      inj = {"stop_request_s": 0, **inj}
    details = json.dumps(inj, ensure_ascii=False, sort_keys=True)
    out.extend(
      [
        f"### {s['id']} · {s['title']}",
        "",
        f"单列 {rail}，在用 {active}。其余列和 CDU 不分担负载。按照上述判据独立记录物理值及仪表读数。",
        "",
        f"试验输入为 `{details}`。",
        "",
        f"重点测点为 {'、'.join(tags)}。同步记录各支路 FT、泵请求、泵运行、阀位和一次侧放冷热量。",
        "",
      ]
    )
    for tag in (
      tags
      + [point(t.split("/", 1)[1].removesuffix("/drop/TT"), "FT") for t in tags]
      + ["valve_fraction", "storage_interval_kj", "source", "ready", "it_kw"]
    ):
      records.append([s["id"], rail, active, e["id"], tag, details, "", "", "", "", ""])
  (root / "IST.md").write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
  save(
    root / "IST.csv",
    [
      "工况",
      "供电列",
      "活动 CDU",
      "判据",
      "观测项",
      "虚拟注入",
      "实测值",
      "测量误差",
      "证据引用",
      "见证人",
      "签署时间",
    ],
    records,
  )
