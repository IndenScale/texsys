"""One offline ledger for traceable sample denominators, engineering claims and independent replays."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import annual_sources  # noqa:E402
import bitmaps  # noqa:E402
import controllers  # noqa:E402
import issuance  # noqa:E402
import catalogues  # noqa:E402
import economics  # noqa:E402
import history  # noqa:E402
import populations  # noqa:E402
import reading  # noqa:E402
import shipping  # noqa:E402
import directories  # noqa:E402
import requests_report  # noqa:E402
import conditional  # noqa:E402
import editions  # noqa:E402
import planes  # noqa:E402
import dispatches  # noqa:E402
import conditions  # noqa:E402
from trials import Evidence, canonical, digest, demand, ROOT  # noqa:E402


def table(data):
  rows = []

  def add(v, label, phase, unit, n, issued, tasks, forms, link, **notes):
    demand(
      all(type(j) is int and j >= 0 for j in (n, issued, tasks, forms))
      and n >= issued
      and tasks >= issued
      and tasks >= forms
      and (tasks > 0) == (forms > 0),
      "Broken denominators",
    )
    demand(link in data["inputs"], "Unattested source " + link)
    rows.append(
      dict(
        version=v,
        label=label,
        phase=phase,
        unit=unit,
        n=n,
        issued=issued,
        tasks=tasks,
        classes=forms,
        source=link,
        **notes,
      )
    )

  for role, title, kind in [
    ("K", "键盘声明", "设计"),
    ("A", "AI 与高性能计算系统", "系统"),
    ("R", "数据中心方案", "参考设计"),
  ]:
    a = data["origin"]["initial"][role]
    total = a["by_split"]["all"]
    add(
      5,
      title,
      role,
      kind,
      total["n"],
      total["verified"],
      total["tasks"],
      a["classes"],
      "transfer-5/all.json",
      median_ms=a["median_ms"],
    )
  for old in data["history"]:
    add(
      old["version"],
      old["label"],
      old["phase"],
      old["unit"],
      old["n"],
      old["issued"],
      old["tasks"],
      old["classes"],
      old["source"],
      batch_ms=old["batch_ms"],
    )
  for phase, panel in data["boards"]["panels"].items():
    v = panel["statistics"]["summary"]
    add(
      21,
      "固件与几何联合检具",
      phase,
      "定义",
      v["groups"],
      v["verified"],
      v["boards"],
      v["classes"],
      "transfer-21/indexed-" + phase + "/study.json",
      reuse=v["reuse"],
      special=v["specific"],
    )
  for phase, panel in data["meters"]["panels"].items():
    v = panel["summary"]
    add(
      22,
      "全时段功率配置",
      phase,
      "计量组",
      v["groups"],
      v["verified"],
      v["verified"],
      v["published"],
      "transfer-22/" + phase + "-observed/compiled/study.json",
      reuse=v["reuse"],
      special=v["special_cases"],
    )
  for phase, panel in data["references"]["panels"].items():
    v = panel["summary"]
    add(
      23,
      "网络布线约束",
      phase,
      "手册",
      v["registered"],
      v["issued"],
      v["tasks"],
      v["classes"],
      "transfer-23/joint-" + phase + ".json",
      reuse=v["reuse"],
      special=v["dedicated_admitted"],
    )
  for phase, panel in data["annual"]["groups"].items():
    add(
      28,
      "双温余热利用",
      phase,
      "登记行",
      panel["groups"],
      panel["issued"],
      panel["issued"],
      panel["classes"],
      "transfer-28/controls-" + phase + ".json",
      batch_ms=panel["ms"],
    )
  for stage, prefix in (("frozen", ""), ("repaired", "west/")):
    for phase, panel in data["devices"]["phases"].items():
      for name, label in (("wiring", "整组控制器排程"), ("fixture", "整组检具工位")):
        item = panel[name][stage]
        add(
          29,
          label + ("复修" if prefix else ""),
          phase,
          "目录",
          panel["catalog"]["families"],
          item["families"],
          item["tasks"],
          item["classes"],
          "transfer-29/" + prefix + "study-" + phase + "-" + name + ".json",
        )
  for phase, values in data["catalogues"]["phases"].items():
    for key, label in [("device", "设备声明上架"), ("rack", "机架声明配载"), ("keyboard", "键盘目录直连扩展")]:
      v = values["sources"][key]
      add(
        31,
        label,
        phase,
        "声明",
        v["n"],
        v["tasks"],
        v["tasks"],
        v["forms"],
        "transfer-31/group-" + phase + ".json",
        projected=v["projected"],
        read=v["read"],
        old=v["prior_documents"],
        entities=v["entities"],
      )
  for row in data["deliveries"]:
    subset = {k: v for k, v in row.items() if k not in ("trial", "version")}
    add(row["version"], **subset)
  for phase, panel in data["directories"]["phases"].items():
    for name, d in panel["parts"].items():
      kind = d["kind"] == "keyboard"
      add(
        38,
        "键盘目录" if kind else "技术资料目录",
        name,
        "材料组" if kind else "地址",
        d["total"],
        d["current"]["issued"],
        d["task_count"],
        d["classes"],
        f"transfer-38/run/{phase}.json",
        clean=d["current"]["clean"],
        previous=d["original"]["issued"],
        special=d["specific_implementations"],
      )
  for phase, panel in data["requests"]["phases"].items():
    # A replay of the six scopes on the original roster, not a second product intake.
    whole = panel["same"]
    item = whole["questions"]["combined"]
    add(
      40,
      "六项同时请求",
      phase,
      "材料组",
      item["n"],
      item["issued"],
      item["tasks"],
      item["classes"],
      whole["source"],
      clean=item["clean"],
      reads=item["requests"],
    )
  for phase, e in data["editions"]["phases"].items():
    i = e["summary"]
    add(
      42,
      "专业合同合并发行",
      phase,
      "材料组",
      i["groups"],
      i["issued"],
      i["tasks"],
      i["distinct"],
      e["source"],
      clean=i["clean"],
      occurrences=i["scoped_occurrences"],
      representatives=i["classes"],
    )
  for phase, panel in data["planes"]["phases"].items():
    if phase == "all":
      continue
    r = panel["combined"]
    add(
      43,
      "双网平面配线",
      phase,
      "设备定义",
      r["groups"],
      r["issued"],
      r["issued"],
      r["classes"],
      f"transfer-43/results/{phase}.json",
      entities=r["named"],
      extra=r["increment"],
    )
  for phase, q in data["dispatch"]["phases"].items():
    s = q["total"]
    add(
      44,
      "键盘与网络自动分派",
      phase,
      "材料组",
      s["n"],
      s["issued"],
      s["issued"],
      s["classes"],
      f"transfer-44/results/{phase}.json",
      entities=s["entities"],
      previous=s["prior"],
    )
  for phase, v in data["conditions"]["phases"].items():
    add(
      45,
      "有对象和阶段的功率声明" if phase in conditions.COSTS else "既有运营商复核",
      phase,
      "地址",
      v["n"],
      v["issued"],
      v["task_count"],
      v["classes"],
      f"transfer-45/{phase}.json",
      previous=v["earlier"],
      union=v["union"],
      unique=v["unique"],
      raw_issued=v["raw_issued"],
    )
  return sorted(rows, key=lambda r: r["version"])


def compile_report(root=ROOT, artifacts=None):
  index = Evidence(root)
  engine = index.compute()
  discovery = directories.report(index)
  data = dict(
    format="texsys.transfer.crosscheck/1",
    products_released=0,
    origin=populations.origin(index),
    history=history.legacy(index),
    boards=populations.boards(index),
    meters=populations.meters(index),
    references=populations.references(index),
    costs=economics.study(index, artifacts / "incremental" if artifacts else None),
    bitmap=bitmaps.verify(index, artifacts / "decisions" if artifacts else None),
    pairs=reading.pairs(index),
    triads=reading.triads(index),
    annual=annual_sources.report(index),
    devices=controllers.report(index),
    issuance=issuance.report(index, artifacts),
    catalogues=catalogues.report(index),
    deliveries=shipping.report(index),
    directories=discovery,
    requests=requests_report.report(index, discovery),
    conditional=conditional.report(index),
    editions=editions.report(index, discovery, artifacts),
    planes=planes.report(index, artifacts),
    dispatch=dispatches.report(index, artifacts),
    conditions=conditions.report(index, artifacts),
    trials=engine,
    inputs=dict(index.inputs),
    pending=sorted(set(index.missing)),
  )
  data["rows"] = table(data)
  # Flat input registry is authoritative for the complete ledger.
  data["trials"]["included"] = sorted(data["trials"]["included"])
  return data


def results(summary):
  data = summary["trials"]
  notes = [
    "# 工程覆盖和回放索引",
    "",
    "按签发记录复核。每一行先看来源单位。不同轮次会复用同一来源和试题，表格不作跨行合计。任务说明所列条件之外的整机与整站交付资格均为未决。原始数据、控制样本和计量明细见[汇总文件](summary.json)。",
    "",
    "## 资料到可执行任务",
    "",
    "出题数按至少有一道题的原始单位计算。关联工装以完整角色覆盖为准，单侧题只计入题数。题数含同一来源衍生的任务。决策类按当批工程可行域或该版定义去重，跨批可能重复。所有阶段详见各行原收据。复修是已知失效模式的同批重放。",
    "",
    "|版|研究对象|分组|来源单位|可出题/全部|题数|决策类|",
    "|---|---|---|---|---:|---:|---:|",
  ]
  for r in summary["rows"]:
    notes.append(
      f"|{r['version']}|[{r['label']}](../{r['source']})|{r['phase']}|{r['unit']}|{r['issued']}/{r['n']}|{r['tasks']}|{r['classes']}|"
    )
  stats = summary["conditions"]
  notes.extend(
    [
      "",
      "## 留出迁移与复用",
      "",
      "第 38 轮目录、第 40 轮深读和第 42 轮发行共用材料。第 41 轮重放已归档的动作，未增加模型运行。第 45 轮表中仅列新入口。保留旧入口后，同一地址有一道题就计一次。新旧判断的工程角色没有合并。",
      "",
      "|资料|收到地址|独立文件|原有题地址|新入口有题地址|并集有题地址|并集有题文件|",
      "|---|---:|---:|---:|---:|---:|---:|",
    ]
  )
  for key, label in [("all", "本轮"), ("blind", "其中两批留出"), ("history", "旧地址复核")]:
    v = stats[key]
    notes.append(
      f"|{label}|{v['available']}/{v['n']}|{v['unique']}|{v['earlier']}|{v['issued']}|{v['union']}/{v['n']}|{v['raw_union']}/{v['unique']}|"
    )
  sample = summary["issuance"]["panels"]["initial"]
  tests = summary["issuance"]["repetitions"]["summary"]
  notes.extend(
    [
      "",
      "## 重复输入及模型波动",
      "",
      f"[同一批签发任务](../transfer-30/stability.json)含 {sample['contracts']:,} 条合同，{sample['observations']:,} 种可见输入和 {sample['forms']:,} 个决策类。只计覆盖一次。各类不保证来自不同的实际产品。",
      "",
      f"[同题三次重测](../transfer-30/repeatability.json)各使用 {tests['tasks']} 道题。固定策略每次通过 {tests['controls']['constant']} 道。三次得分有差异时，计数说明取哪一次。",
      "",
      "|提交方式|三次合格数|均合格|至少一次合格|合格状态改变|均达下界|至少一次达下界|",
      "|---|---|---:|---:|---:|---:|---:|",
    ]
  )
  for name, label in [("direct", "直接设计"), ("program", "隔离程序")]:
    metrics = tests["arms"][name]
    values = " · ".join(str(x["passed"]) for x in metrics["rounds"].values())
    p = metrics["passed"]
    b = metrics["optimal"]
    notes.append(f"|{label}|{values}|{p['all']}|{p['any']}|{p['changed']}|{b['all']}|{b['any']}|")
  notes.extend(
    [
      "",
      "## 不读题的合格率",
      "",
      "[固定方案](../transfer-31/blind.json)取开发组覆盖最多原始声明的一个合法提交。先按可出题的声明计，再按各阶段相对历史新出现的决策类计。分母为零的格子用短横线。留出结果仅用于诊断。",
      "",
      "|任务|组别|可执行声明|组内决策类|新增决策类|固定方案通过的声明|固定方案通过的新类|固定方案达到下界的新类|",
      "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
  )
  for key, label in [("racksteps", "机架配载"), ("directbanks", "直接扩展")]:
    for phase in ("dev", "first", "second"):
      row = summary["catalogues"]["phases"][phase]["profiles"][key]
      tests = row["support"]["frequency_support"]
      r = tests["records"]
      z = tests["new"]

      def format_count(count, denominator):
        return f"{count}/{denominator}" if denominator else "—"

      n = z["total"]
      notes.append(
        f"|{label}|{phase}|{row['tasks']}|{row['classes']}|{n}|{r['passed']}/{r['total']}|{format_count(z['passed'], n)}|{format_count(z['optimal'], n)}|"
      )
  notes.extend(
    [
      "",
      "## 隔离运行",
      "",
      f"已核对 {len(data['series'])} 组，共 {data['invocations']:,} 次不同运行。每道题的各列使用同一分母。两数分别给出合格和达到该版下界的数量。单数仅代表合格。空列用短横线。常量与旧版复用策略的输入权限见各批协议。",
      "",
      "|版|执行收据|分组|题数|参考|空提交|常量或复用|直接答题|隔离程序|执行数|",
      "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
  )
  states = Counter()
  for row in data["series"]:

    def outcome(name):
      values = row["roles"].get(name)
      if not values:
        return "—"
      states.update(values["statuses"])
      if values["optimal"] is None:
        return str(values["passed"])
      return f"{values['passed']} · {values['optimal']}"

    cells = [
      outcome(k) for k in ("oracle", "nop", "constant" if "constant" in row["roles"] else "reuse", "direct", "program")
    ]
    p = row["receipt"]
    notes.append(
      f"|{row['version']}|[{'/'.join(Path(p).parts[1:-1]) or Path(p).stem}](../{p})|{row['group']}|{row['count']}|{'|'.join(cells)}|{row['trials']}|"
    )
  demand(states == data["observed"], "Incomplete reporting")
  if summary["pending"]:
    notes.extend(
      ["", "## 未归档的试验", "", "未收齐的回放不计入上表。", "", *["- `" + v + "`" for v in summary["pending"]]]
    )
  return "\n".join(notes) + "\n"


def check_path(path, content, write):
  if write:
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(content)
  demand(path.is_file() and not path.is_symlink() and path.read_bytes() == content, "Regenerate " + str(path))


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("--output", type=Path, default=ROOT / "reporting")
  p.add_argument("--artifacts", type=Path)
  p.add_argument("--write", action="store_true")
  p.add_argument("--require-complete", action="store_true")
  a = p.parse_args()
  data = compile_report(artifacts=a.artifacts)
  demand(not a.require_complete or not data["pending"], "Pending receipts")
  main = canonical(data) + b"\n"
  check_path(a.output / "summary.json", main, a.write)
  check_path(a.output / "results.md", results(data).encode(), a.write)
  print(
    len(data["inputs"]),
    "receipts",
    len(data["rows"]),
    "populations",
    data["trials"]["invocations"],
    "trials",
    len(data["pending"]),
    "pending",
    digest(main),
  )


if __name__ == "__main__":
  main()
