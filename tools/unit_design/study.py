"""组合独立供电列和活动 CDU。把指定工况、挑战反例与交付资格分开。"""

from copy import deepcopy
from math import fsum

from texsys.evidence import canonical_digest
from texsys.status import combine_statuses

from .assembly import fabricate
from .energy import rail_budget, rejection, wiring
from .hydraulic import requests, assess
from .layout import route

GAPS = {
  "UTILITY": ("电气", "市电与备用路径、母线转换、相序接地、短路保护和选择性，原馈线分账及改造批准。"),
  "SUPPLY": ("电气及厂商", "整柜连续输入和瞬态功率、引线到电源架及直流母排分组，单列切换曲线和备用时长。"),
  "CHIP": ("服务器厂商", "单芯片及托盘冷板能力、结温、并联支路分配和压降，不可用整柜 TDP 代替。"),
  "PAIR": ("液冷及厂商", "柜顶配对和可隔离性、接头双方订货号、液体相容性及实测 PG25 曲线。"),
  "CDU": ("暖通及厂商", "一次侧能力、柜外泵曲线、最小转速、滤网终阻、机组电压容差和辅机随工况功率。"),
  "SITE": ("暖通", "站点极端工况、冷凝散热、风量、露点和除湿，主机、一次管路及空气侧冗余选型。"),
  "LOAD": ("结构及施工", "实际充液质量及集中力、支座传力、锚固基材、抗震、开孔与运输更换路径。"),
  "CONTROL": ("自控及调试", "共因故障域、控制电源、执行器失效位、联锁时序及现场联调证据。"),
  "SITE-SIGN": ("责任工程师", "仅设计态条件筛查，仍需项目审批、到货实测与责任签核。"),
}


def _challenge(parent, cfg, cat, layout, loads, cdus):
  """逐柜隔离单组供回，另一柜保持原配流。诊断不等同于业主已确认的必保事件。"""
  results = {}

  def probe(name, cdu, split):
    r = assess(parent, layout, cfg, cat, loads, cdu, split=split)
    margins = [v["margin_kpa"] for v in r["lanes"].values() if "margin_kpa" in v]
    results[cdu + "/" + name] = {
      "status": r["status"],
      "active": cdu,
      "split": split,
      "failures": r["failures"],
      "missing": r["missing"],
      "lanes": r["lanes"],
      "peak_lpm": r["maximum_pair_lpm"],
      "total_lpm": r["total_lpm"],
      "minimum_margin_kpa": min(margins)
      if margins and len(margins) == sum(not v["isolated"] for v in r["lanes"].values())
      else None,
    }
    return r

  for cdu in cdus:
    if cfg["water"]["pairs"] != 2:
      continue
    for fraction in (0.65, 0.70, 0.90):
      probe("heavy-" + str(round(100 * fraction)), cdu, [fraction, 1 - fraction])
    for rack in loads:
      for i in range(2):
        ratios = {key: cfg["water"]["rack_split"] for key in loads}
        ratios[rack] = [int(i != j) for j in range(2)]
        probe(f"loss-{rack}-L{i + 1}", cdu, ratios)
  return results


def _bounds(parent, cfg, cat, layout, loads, cdus):
  """只在已知通过和明确压差不足的两点之间二分，不外推到额定流量之外。"""
  limits = {}
  if cfg["water"]["pairs"] != 2:
    return limits
  for cdu in cdus:
    for index in (0, 1):

      def trial(ratio, cdu=cdu, index=index):
        split = [ratio, 1 - ratio]
        if index:
          split.reverse()
        r = assess(parent, layout, cfg, cat, loads, cdu, split=split)
        if r["status"] == "pass":
          return 1
        if r["failures"] and all(k.startswith("pressure:") for k in r["failures"]) and not r["missing"]:
          return -1
        return None

      lo, hi = 0.5, 0.8
      if trial(lo) != 1 or trial(hi) != -1:
        continue
      for _ in range(20):
        mid = (lo + hi) / 2
        observed = trial(mid)
        if observed is None:
          break
        if observed == 1:
          lo = mid
        else:
          hi = mid
      else:
        limits[f"{cdu}/L{index + 1}"] = {"last_pass": lo, "first_pressure_failure": hi}
  return limits


def evaluate(parent, cfg, cat, reference):
  layout = route(parent, cfg, cat)
  assembly = fabricate(layout, cfg)
  board = wiring(layout, cfg, cat)
  cdus = sorted([key for key, v in layout["objects"].items() if v["role"] == "cdu"])
  trials = {}
  for mode, original in (("catalog", False), ("inherited", True)):
    loads = requests(parent, cat, original_fraction=original)
    hydraulics = {key: assess(parent, layout, cfg, cat, loads, key) for key in cdus}
    power = {key: rail_budget(parent, cfg, cat, board, loads, key) for key in ("A", "B")}
    heat = {key: rejection(parent, cfg, loads, r, reference["cooler"]) for key, r in power.items()}
    cases = {
      rail + "/" + cdu: combine_statuses(
        (
          h["status"],
          power[rail]["status"],
          heat[rail]["status"],
          "fail" if layout["failures"] or assembly["failures"] else "pass",
        )
      )
      for cdu, h in hydraulics.items()
      for rail in power
    }
    trials[mode] = {
      "cases": cases,
      "status": combine_statuses(cases.values()),
      "racks": loads,
      "hydraulic": hydraulics,
      "power": power,
      "heat": heat,
      "challenges": _challenge(parent, cfg, cat, layout, loads, cdus),
      "pressure_brackets": _bounds(parent, cfg, cat, layout, loads, cdus),
    }
  return {
    "layout": layout,
    "assembly": assembly,
    "electric": board,
    "trials": trials,
    "screen": combine_statuses(t["status"] for t in trials.values()),
    "interfaces": {
      key: {"owner": item[0], "required": item[1], "status": "indeterminate"} for key, item in GAPS.items()
    },
    "verified_service_kw": None,
    "engineering_release": False,
    "signed": False,
  }


def perturb(parent, cfg, cat, reference, before):
  """实际重算单一管径变更。比较输出内容，避免把上游变化伪装成下游失效证据。"""
  changed = deepcopy(cfg)
  pipe = changed["water"]["pipe"]["rack"]
  prior = pipe["od_mm"]
  pipe["od_mm"] = prior * 0.65
  after = evaluate(parent, changed, cat, reference)

  def select(data):
    layout = data["layout"]
    trial = data["trials"]["catalog"]
    return {
      "material": data["assembly"]["pieces"],
      "floor": layout["floor"],
      "supports": layout["supports"],
      "rack-demand": trial["racks"],
      "water": trial["hydraulic"],
      "energy": trial["power"],
      "heat": trial["heat"],
      "cases": trial["cases"],
      "wiring": data["electric"],
    }

  a, b = select(before), select(after)
  delta = {key: {"before": canonical_digest(value), "after": canonical_digest(b[key])} for key, value in a.items()}
  return (
    changed,
    after,
    {
      "field": "water.pipe.rack.od_mm",
      "from": prior,
      "to": pipe["od_mm"],
      "before": before["screen"],
      "after": after["screen"],
      "changed": [k for k, v in delta.items() if v["before"] != v["after"]],
      "digests": delta,
      "failures": {k: p["failures"] for k, p in b["water"].items()},
      "delta_wet_kg": fsum(p["wet_kg"] for p in b["material"].values())
      - fsum(p["wet_kg"] for p in a["material"].values()),
      "scope": "仅改外径进行扰动，不指定替代标准件。定流量定功率边界，电气和热量无变化不能推断实机仍能供冷。",
    },
  )
