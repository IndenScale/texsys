"""Object schedules and explanations projected from a contract, an action and a fresh verifier ledger."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import chain

FAMILY = {
  "fixture": ("接点测试排程", "测试帧", "帧", "接点的行列是逻辑测试端点。实物针脚、件号与压合节拍须另核。"),
  "fabric": (
    "计算网络分组",
    "成本指数",
    "点",
    "独立分组内部按等速链路计量。端口数与备用条件来自题设，未校核跨组带宽、线长及光功率。",
  ),
  "transfer": (
    "整柜双路转供",
    "单路峰值",
    "kW",
    "按机柜有功功率做静态整柜切换。切换时序、冲击电流、保护及现场共因故障待查。",
  ),
  "thermal": (
    "冷却模块选型",
    "成本指数",
    "点",
    "恒定热负荷下按铭牌容量估算，两个回路分开校核。未计算水力、控制与环境降额。",
  ),
  "diagnose": (
    "单点故障定位",
    "选中测点",
    "个",
    "故障集限于健康态和每个端点单独失效。测点理想，探针位置来自锁定的上游设计。",
  ),
}
RULE = {
  "one_per_row": "行端独占",
  "one_per_column": "列端独占",
  "all_contacts": "接点齐全",
  "package_separation": "同节点链路分离",
  "no_empty_leaf": "叶交换机接入",
  "leaf_ports": "叶端口预算",
  "spine_ports": "脊端口预算",
  "surviving_cut": "损失一台脊交换机后的链路容量",
  "node_balance": "节点数守恒",
  "power_balance": "功率守恒",
  "train_capacity": "单路有功功率",
  "bay_count": "模块位数",
  "heat_duty": "热负荷与剩余容量",
  "detect_loss": "识别异常",
  "isolate_loss": "区分故障",
}
UNITS = {
  "contact": "接点",
  "missing": "缺项",
  "ports": "端口",
  "links": "链路",
  "nodes": "节点",
  "modules": "模块",
  "kW": "kW",
  "W": "W",
  "missed": "漏测",
  "ambiguous": "混淆",
}
METHOD = {
  "terminal_degree": "最大端点度与可行着色",
  "component_bound": "按连通分量的端点数计下界",
  "bipartite_construction": "二分图星形子图打包",
  "pod_partition": "端口容量枚举与分组动态规划",
  "lost_largest_cover": "最大模块退出后的整数覆盖",
  "loss_average": "失一路后的平均负载",
  "common_reserve": "共用备用路径构造",
  "integer_program": "整数规划与可行解对账",
}


def require(ok, detail):
  if not ok:
    raise ValueError(detail)


def readings(report):
  """Compact, uniquely addressed evidence rows. Keep source order stable for highlighting."""
  return [[c[k] for k in ("rule", "target", "case", "value", "limit", "unit", "margin")] for c in report["checks"]]


def fixture(f, o, plan, signal):
  sites = f["sites"]
  extra = signal.get("contacts", [])
  if extra:
    require(len(extra) == len(sites), "Lost component identity")
  for i, ((r, c), step) in enumerate(zip(sites, plan, strict=True)):
    source = "接点 " + str(i)
    anchor = "sites[" + str(i) + "]"
    if extra:
      touch = extra[i]
      require(touch["ends"] == [signal["banks"][0][r], signal["banks"][1][c]], "Contact trace mismatch")
      source = touch["switch"] + " · " + touch["series"]
      anchor = "contacts[" + str(i) + "]"
    yield (
      f"K{i:03d}",
      source,
      1,
      "处",
      f"R{r} / C{c}",
      f"帧 {step}",
      anchor,
      [
        ("one_per_row", f"row {r}", f"frame {step}"),
        ("one_per_column", f"column {c}", f"frame {step}"),
        ("all_contacts", "matrix"),
      ],
    )


def fabric(f, o, plan, signal):
  ports = f["packages_per_node"] * o["links_per_package"]
  for i, (copies, n, leaves, spines) in enumerate(plan):
    label = f"组型 {i} × {copies}"
    source = "nodes × packages_per_node"
    for letter, name, qty, unit, strategy in [
      ("N", "节点", n, "个", f"每节点 {ports} 条接入"),
      ("L", "叶交换机", leaves, "台", f"{o['ports']} 端口"),
      ("S", "脊交换机", spines, "台", f"{o['ports']} 端口"),
      ("A", "接入链路", n * ports, "条", "按叶编号循环分配"),
      ("U", "上行链路", leaves * spines, "条", "叶与脊完全互连"),
    ]:
      checks = [(None, "pod " + str(i)), ("node_balance", "all pods")]
      yield (f"P{i:02d}-{letter}", name, qty * copies, unit, label, strategy, source, checks)


def transfer(f, o, plan, signal):
  nr = f["active"] + f["reserve"]
  items = ((p, row) for p, row in enumerate(f["distribution"]) for _ in range(row["count"]))
  for i, ((a, b), (g, entry)) in enumerate(zip(plan, items, strict=True)):
    label = entry.get("type", "机柜")
    states = [(t, "loss " + str(t)) for t in range(nr)]
    checks = [("power_balance", "plant")]
    for lost, key in chain([(None, "normal")], states):
      active = b if lost == a else a
      checks.append(("train_capacity", f"train {active}", key))
    yield (
      f"R{i:03d}",
      label,
      1,
      "柜",
      str(entry["kw"]) + " kW",
      f"常用 T{a} / 备用 T{b}",
      f"distribution[{g}]",
      checks,
    )


def thermal(f, o, plan, signal):
  for name, side, letter, counts in zip(["液冷", "风冷"], ["liquid", "air"], ["L", "A"], plan, strict=True):
    for k, n in zip(o[side + "_kw"], counts, strict=True):
      if n:
        yield (
          letter + str(k),
          name + "模块",
          n,
          "台",
          str(k) + " kW",
          f"单台退出剩余 {sum(c * q for c, q in zip(o[side + '_kw'], counts, strict=True)) - k} kW",
          side + "_pct",
          [(None, side)],
        )


def diagnose(f, o, plan, signal):
  for i in sorted(plan):
    vertices = o["probes"][i]
    a, b = (o["endpoints"][idx] for idx in vertices)
    yield (f"P{i:04d}", "监测点", 1, "处", a, b, f"probes[{i}]", [(None, a), (None, b)])
  for i, name in enumerate(o["endpoints"]):
    yield (f"E{i:03d}", "故障端点", 1, "处", name, "单一失效", f"endpoints[{i}]", [(None, name)])


PROJECT = {"fixture": fixture, "fabric": fabric, "transfer": transfer, "thermal": thermal, "diagnose": diagnose}


def schedule(recipe, plan, evidence, ledger):
  targets = defaultdict(list)
  for idx, (rule, who, case, *_) in enumerate(ledger):
    for k in ((rule, who, case), (rule, who), (None, who)):
      targets[k].append(idx)
  family = recipe["family"]
  table = []
  ids = set()
  used = set()
  for *fields, conditions in PROJECT[family](recipe["observed"], recipe["study"], plan, evidence):
    matches = sorted({x for k in conditions for x in targets[k]})
    require(matches and fields[0] not in ids, "Schedule without witness")
    require(all(isinstance(x, str) and x for x in fields[:2] + fields[3:]), "Unnamed object")
    ids.add(fields[0])
    used.update(matches)
    table.append(fields + [matches])
  if family == "transfer":
    # A zero-load train need not have a rack, but has its own capacity observation.
    f = recipe["observed"]
    for train in range(f["active"] + f["reserve"]):
      idx = targets["train_capacity", "train " + str(train)]
      require(idx, "Unmodelled train")
      used.update(idx)
      table.append([f"T{train}", "供电路径", 1, "路", str(f["ups_kw"]) + " kW", "整柜转供", "ups_kw", idx])
  require(used == set(range(len(ledger))), "Orphaned observation")
  return table


def rationale(recipe, plan, summary):
  f = recipe["observed"]
  o = recipe["study"]
  kind = recipe["family"]
  m = summary["metrics"]
  if kind == "fixture":
    degree = max(max(Counter(axis).values()) for axis in zip(*f["sites"], strict=True))
    return [
      f"对 {len(f['sites'])} 个接点按帧分组，每帧同一行、列各至多用一次。",
      f"最拥挤端点连接 {degree} 个接点，同一端点不能在一帧内重复测试，至少需要 {degree} 帧。",
      f"选用 {len(set(plan))} 帧。按清单的帧号依次执行并逐帧核对列端与行端占用。",
    ]
  if kind == "fabric":
    return [
      f"接入链路数按 {f['nodes']} 个节点 × {f['packages_per_node']} 个端点 × {o['links_per_package']} 条计算，合计 {f['aggregate_packages'] * o['links_per_package']} 条。",
      f"每台交换机有 {o['ports']} 个端口。对每个组型，最忙叶的接入数为组内接入链路总数除以叶数后向上取整。正常状态加上所有上行链路核对端口预算。",
      f"逐组退出 {o['spine_out']} 台脊交换机，剩余上行不得少于最忙叶接入数。最小余量 {m['min_spare_links']} 条。",
      f"指数按 {m['switches']} × {o['unit_switch']} 加 {m['cables']} × {o['unit_cable']} 计算，得到 {m['cost_index']}。",
    ]
  if kind == "transfer":
    return [
      f"按原始清单顺序展开 {len(plan)} 柜，合计 {f['it_kw']} kW。每柜有两条不同路径。",
      f"分别在正常状态和各路单独退出状态累计仍承载的整柜功率，校核 {m['states']} 种状态的守恒与单路上限。",
      f"额定 {f['ups_kw']} kW 减最重工况 {m['peak_kw']} kW，最小在役余量 {m['headroom_kw']} kW。",
    ]
  if kind == "thermal":
    result = []
    for title, side, counts in zip(["液冷", "风冷"], ["liquid", "air"], plan, strict=True):
      caps = list(chain.from_iterable([k] * n for k, n in zip(o[side + "_kw"], counts, strict=True)))
      result.append(
        f"{title}负荷 {f['it_kw']} kW × {f[side + '_pct']}% = {f['it_kw'] * f[side + '_pct'] / 100:g} kW。装机 {sum(caps)} kW，退出最大一台后剩余 {sum(caps) - max(caps)} kW。"
      )
    result.append(
      f"水侧流量以液冷热负荷的瓦数除以比热 {o['water_cp_J_kgK']} J/(kg·K) 和温升 {o['temperature_lift_K']} K，得到 {m['water_flow_kg_s']:.4f} kg/s。"
    )
    return result
  if kind == "diagnose":
    return [
      f"候选信号 {len(o['probes'])} 个，选用 {len(plan)} 个。每个信号在其任一端点失效时报警。",
      f"逐个注入 {len(o['endpoints'])} 个单端点故障，再计入健康态，共 {m['states']} 个状态。",
      "健康态报警集为空。每个故障的报警集都要非空并且彼此不同。用对象清单中的监测点编号可重建每个报警集。",
    ]
  raise ValueError("Unknown witness")
