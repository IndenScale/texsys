"""从同一状态机生成失电切换研究轨迹、运行顺序和虚拟测试记录。"""

import argparse
import json
from pathlib import Path
import sys

import aidc_transfer as thermal
import review_aidc_mdr as mdr
from aidc_delivery.bundle import DEFAULT_PROJECT, _ensure_current, location
from mdr.register import evidence, impact, read, register
from mdr.transfer import inputs
from texsys.evidence import canonical_digest, file_digest
from texsys.fsm import parse_fsm_spec, verify_fsm
from texsys.project import ProjectError


def matrix(definition):
  fsm = parse_fsm_spec(definition)
  result = verify_fsm(fsm).as_dict()
  if (
    result["status"] != "pass"
    or set(fsm.inputs) != {"supply_proved", "plant_ready", "flow_proved"}
    or set(fsm.outputs) != {"allow_cooling"}
    or fsm.state != "assumed"
    or fsm.initial_state != "BRIDGE"
    or not fsm.safety_critical
    or not fsm.safety_invariants
    or any(p.data_type != "boolean" for p in [*fsm.inputs.values(), *fsm.outputs.values()])
    or any(
      st.min_dwell_s or st.max_dwell_s is not None or "allow_cooling" not in st.outputs for st in fsm.states.values()
    )
    or any(tr.after_s is not None or tr.debounce_s or tr.actions or not tr.guard for tr in fsm.transitions)
    or fsm.fail_safe_state != "BLOCKED"
    or fsm.states["BLOCKED"].outputs.get("allow_cooling") is not False
  ):
    raise ValueError("状态机、测点或闭锁输出不满足研究工况")
  return fsm, result


def _outcome(run):
  verdict = run["assessment"]
  peak = max(verdict["sampled_peaks"].values(), key=lambda v: v["temperature_c"], default=None)
  first = run["exceedances"]
  return {
    "status": verdict["raw_status"],
    "peak": peak,
    "first_exceedance_s": first[0]["time_s"] if first else None,
    "points_exceeded": len(first) if peak else None,
    "affected_racks": len(run["affected_racks"]) if peak else None,
    "mixed_check": run["mixed_check"],
    "associated_it_kw": run["associated_it_kw"] if peak else None,
    "max_step_difference_k": run["max_step_difference_k"],
    "max_residual_kj": run.get("max_residual_kj"),
  }


def evaluate(model, definition, criteria, origin):
  fsm, verification = matrix(definition)
  baseline = model["settings"]["recovery_delay_s"]
  cases = {"reference": (baseline, True), "delayed": (180, True), "unproved": (baseline, False)}
  if baseline >= cases["delayed"][0]:
    raise ValueError("延迟工况须比原始重启时间更晚")
  traces = {
    key: thermal.experiment(model, fsm, criteria, delay_s=delay, flow_feedback=feedback)
    for key, (delay, feedback) in cases.items()
  }
  if not traces["unproved"]["events"] or traces["unproved"]["events"][0]["to"] != "BLOCKED":
    raise ValueError("循环未确认时未闭锁")
  outcomes = {k: _outcome(row) for k, row in traces.items()}
  identity = {
    **origin,
    "control": canonical_digest(definition),
    "criteria": canonical_digest(criteria),
    "model": canonical_digest(model),
    "cases": cases,
  }
  summary = {
    "snapshot": canonical_digest(identity),
    "status": "fail"
    if any(o["status"] == "fail" or o["mixed_check"]["status"] == "fail" for o in outcomes.values())
    else "indeterminate",
    "cases": outcomes,
    "engineering_release": False,
    "authority": "research-only",
    "witness": None,
  }
  basis = {"identity": identity, "verification": verification, "E10": criteria, "plant": model, "control": definition}
  return {"summary": summary, "basis": basis, **traces}


def study_impact(baseline, result):
  """给同一应交集合挂上研究轨迹。结果不写回工程。"""
  basis = result["basis"]
  original = baseline["register"]
  # Rebuild with the original definitions rather than treating recorded judgments as inputs.
  contract = read(mdr.REFERENCE / "transfer.json")
  if (
    canonical_digest(contract) != baseline["evidence"]["identity"]["contract"]
    or basis["identity"]["criteria"] != canonical_digest(contract["criteria"])
    or basis["identity"]["delivery"] != baseline["evidence"]["identity"]["delivery"]
    or basis["identity"]["review"] != baseline["summary"]["snapshot"]
  ):
    raise ValueError("联合试验的交付清单已变化")
  sources = baseline["evidence"]["sources"]
  if register(contract, sources)["items"] != original["items"]:
    raise ValueError("原始校审清单与证据不一致")
  control = basis["identity"]["control"]
  projections = {}
  for key in result["summary"]["cases"]:
    run = result[key]
    frozen = {k: v for k, v in basis["identity"].items() if k != "cases"}
    scenario = {"identity": frozen, "injection": run["assumptions"], "events": run["events"]}
    trial_sources = {
      "sequence": evidence("indeterminate", "basis.json#/control", control),
      "interlocks": evidence("indeterminate", "basis.json#/control/transitions", control),
      "script": evidence(
        "indeterminate",
        "review.md",
        {"control": control, "criteria": basis["identity"]["criteria"], "case": run["assumptions"]},
      ),
      "mixed": evidence(
        run["mixed_check"]["status"],
        "{case}.json#/history",
        {**scenario, "check": run["mixed_check"], "trace": canonical_digest(run.get("history", []))},
        present=bool(run.get("history")),
      ),
      "secondary": evidence(
        run["assessment"]["raw_status"],
        "{case}.json#/series",
        {**scenario, "observation": run["assessment"]["observation_digest"]},
        present=bool(run["series"]),
      ),
    }
    projections[key] = {
      **register(contract, {**sources, **trial_sources}),
      "trial_sources": trial_sources,
      "artifact": key + ".json",
    }
  return {
    "scope": "仅比较虚拟试验。缺失的控制接线、厂家与业主确认均保留。原校审包不变。",
    "engineering_release": False,
    "cases": projections,
    "changed_delay": impact(projections["reference"], projections["delayed"]),
    "missing_feedback": impact(projections["reference"], projections["unproved"]),
  }


def _comparison(result):
  run = result["delayed"]
  water = run["mixed_check"]
  if not run["series"]:
    return []
  limit = result["basis"]["E10"]["maximum"]
  peaks = result["summary"]["cases"]["delayed"]["peak"]
  times = {0, run["history"][-1][0], peaks["time_s"], water["first_s"]}
  times.update(x["time_s"] for x in run["exceedances"])
  rows = [
    "",
    "### 延迟工况的同一时刻对照",
    "",
    f"| 时刻 | 控制状态 | 混合水温（筛查值 {water['limit_c']} °C） | 最热供液口（研究上限 {limit} °C） |",
    "| --- | --- | --- | --- |",
  ]
  for n, (t, state, water_c, *_) in enumerate(run["history"]):
    if t in times:
      hot = max(series[n][1] for series in run["series"].values())
      rows.append(f"| {t:g} s | {state} | {water_c:.3f} °C | {hot:.3f} °C |")
  first = result["summary"]["cases"]["delayed"]["first_exceedance_s"]
  if first is not None and water["first_s"] is not None and water["first_s"] > first:
    rows.extend(
      [
        "",
        f"混合水温首次超过自身筛查值的采样，比供液口首次超过研究上限晚 {water['first_s'] - first:g} s。两者的测点和限值不同。",
      ]
    )
  if "changes" in result:
    delta = result["changes"]["changed_delay"]["affected"]
    titles = result["changes"]["cases"]["reference"]["items"]
    rows.extend(
      [
        "",
        "### 重启延迟变化后需重验的交付项",
        "",
        "在同一份试验清单中比较参考和延迟工况。现场及竣工义务保留到未来节点。原项目的交付状态不变。",
        "",
        "| 编号 | 结论或文件 | 变化来源 | 处置 |",
        "| --- | --- | --- | --- |",
      ]
    )
    for key, change in sorted(delta.items(), key=lambda item: (titles[item[0]]["volume"], item[0])):
      row = titles[key]
      sources = [*sorted(change["changed_sources"]), *change["via"]]
      action = "到期重新取证" if row["delivery"] == "future" else "重新校审"
      rows.append(f"| {key} | {row['title']} | {'、'.join(sources)} | {action} |")
  return rows


def _guard(tree):
  for op, label in (("any", " 或 "), ("all", " 且 ")):
    if op in tree:
      return "（" + label.join(_guard(child) for child in tree[op]) + "）"
  if "not" in tree:
    return "非" + _guard(tree["not"])
  signal = tree["var"] if "var" in tree else tree["quality"] + " 质量"
  value = json.dumps(tree["value"], ensure_ascii=False)
  return f"`{signal} {tree['op']} {value}`"


def report(result):
  base = result["basis"]
  spec = base["control"]
  loops = base["plant"]["loops"]
  c = base["E10"]
  rows = [
    "# 失电切换与供液温度联合试验",
    "",
    "本报告用于设计研究。全部切换均在仿真中执行。无现场操作授权、厂家保证或见证记录。",
    "",
    f"交付快照 `{base['identity']['delivery']}`",
    "",
    f"研究快照 `{result['summary']['snapshot']}`",
    "",
    "## D16　受保护测点的温度结果",
    "",
    f"假设 {c['plant_out']} 已隔离。市电中断后 {c['blackout_s']} s 取得备用电源反馈。"
    f"共 {len(loops)} 个供液口，限值 {c['maximum']} °C，观测 {c['start_s']} 至 {c['end_s']:,} s，"
    f"采样间隔 {c['step_s']} s。重启时间从备用电源确认起计。",
    "",
    "| 情景 | 重启时间 | 峰值及采样时刻 | 首次确定超限 | 超限口数 | 研究判定 |",
    "| --- | --- | --- | --- | --- | --- |",
  ]
  labels = {"reference": "参考", "delayed": "延迟", "unproved": "循环未证实"}
  for key, label in labels.items():
    row = result["summary"]["cases"][key]
    delay = result[key]["assumptions"]["restart_delay_s"]
    peak = row["peak"]
    first = row["first_exceedance_s"]
    when = f"{first} s" if first is not None else ("未见" if peak else "无法判定")
    value = f"{peak['temperature_c']:.3f} °C（{peak['time_s']} s）" if peak else "未求解"
    count = row["points_exceeded"] if peak else "待定"
    rows.append(f"| {label} | {delay} s | {value} | {when} | {count} | `{row['status']}` |")
  rows.extend(["", "仅核对采样时刻。步长差用于数值敏感性检查，换热模型误差未知。关联机柜负荷不能换算成实际损失。"])
  for key, label in labels.items():
    run = result[key]
    trace = " → ".join(f"{e['at_s']:g} s 进入 `{e['to']}`" for e in run["events"])
    rows.extend(["", f"**{label}**　{trace or '无转移'}。"])
    if run["exceedances"]:
      fault = run["exceedances"][0]
      recovered = fault["back_in_band_s"]
      recovery = f"{recovered} s 起保持在限值内" if recovered is not None else "观察结束时仍未恢复"
      rows.append(
        f"首批超限包含 `{fault['point']}`，{fault['time_s']} s 采样为 {fault['temperature_c']:.3f} °C，"
        f"该点{recovery}。全时窗关联 {len(run['affected_racks'])} 柜。"
      )
  rows.extend(_comparison(result))
  rows.extend(
    [
      "",
      "## C31 与 C32　运行顺序和联锁矩阵",
      "",
      spec["source"],
      f"初态为 `{spec['initial_state']}`。每步按优先级从高到低选取一个满足条件的转移。",
      "",
      "| 当前状态 | 优先级 | 触发条件 | 目标状态 | 允许投冷 | 说明 |",
      "| --- | --- | --- | --- | --- | --- |",
    ]
  )
  for tr in sorted(spec["transitions"], key=lambda row: (-row["priority"], row["id"])):
    source = tr["from"]
    start = "、".join(source) if isinstance(source, list) else source
    allow = "是" if spec["states"][tr["to"]]["outputs"]["allow_cooling"] else "否"
    rows.append(f"| {start} | {tr['priority']} | {_guard(tr['guard'])} | {tr['to']} | {allow} | {tr['reason']} |")
  rows.extend(
    [
      "",
      "## F06　虚拟联动测试脚本",
      "",
      "1. 载入同一交付快照和 E10 判据，核对冷源、供电列、负荷、机柜身份及下表测点。",
      f"2. 在仿真时刻 0 注入市电中断。设循环已确认，按表列时间模拟备用电源和冷源就绪信号。"
      f"从状态机输出取得投冷许可，按 {base['plant']['settings']['ramp_s']} s 斜坡和功率上限加载。",
      "3. 只改变冷源就绪延迟，重放相同时窗。对每个采样检查温度及步长差，记录首次超限、最后控制转移和恢复时刻。",
      "4. 恢复参考延迟，撤除循环确认。预期闭锁，停止温度判定。缺测、闭锁和超限分别记录。",
      "5. 归档事件、热量平衡残差和各点轨迹。现场测试另需经批准的条件、操作程序与见证。F08 留空。",
      "",
      "### 控制和监测点表",
      "",
      "| 点名 | 方向 | 类型或单位 | 对应对象 |",
      "| --- | --- | --- | --- |",
    ]
  )
  for kind, direction in (("inputs", "输入"), ("outputs", "输出")):
    for port in spec[kind]:
      rows.append(f"| `{port['name']}` | {direction} | {port['type']} | {spec['model']} |")
  for point, loop in sorted(loops.items()):
    rows.append(f"| `{point}` | 观测 | °C | {'、'.join(loop['racks'])} |")
  return "\n".join(rows) + "\n"


def replay(root):
  root = root.resolve()
  baseline = mdr.replay(root)
  if baseline["summary"]["basis_changed"]:
    raise ValueError("候选工程与独立判据不符")
  directory = location(root)
  control = root / "mdr/transfer-control.json"

  def versions():
    return {
      "driver": file_digest(Path(__file__)),
      "solver": file_digest(Path(thermal.__file__)),
      "fsm": file_digest(control),
    }

  current = versions()
  identity = baseline["evidence"]["identity"]
  origin = {**current, "delivery": identity["delivery"], "review": baseline["summary"]["snapshot"]}
  criteria = baseline["register"]["criteria"]
  model = thermal.plant(inputs(directory), baseline["capacity"], criteria)
  result = evaluate(model, read(control), criteria, origin)
  result["changes"] = study_impact(baseline, result)
  if current != versions() or identity != mdr._basis(root)[-1]:
    raise ValueError("运行期间状态机、校审基线或求解器变化")
  _ensure_current(root, read(directory / "build/build.json"))
  return result


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("-p", "--project", default=DEFAULT_PROJECT, type=Path)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--output", type=Path)
  mode.add_argument("--verify", type=Path)
  args = parser.parse_args()
  try:
    result = replay(args.project)
    folder = args.output or args.verify
    if args.output:
      folder.parent.mkdir(parents=True, exist_ok=True)
    mdr.export(result, folder, replaying=bool(args.verify), markdown=report(result))
  except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, ProjectError) as exc:
    print(
      json.dumps({"status": "error", "engineering_release": False, "error": str(exc)}, ensure_ascii=False),
      file=sys.stderr,
    )
    return 2
  print(
    json.dumps({**result["summary"], "directory": str(folder), "replay": "identical" if args.verify else "created"})
  )
  return 1 if result["summary"]["status"] == "fail" else 3


if __name__ == "__main__":
  raise SystemExit(main())
