"""从可重放挑战提取候选失效模式。只消费既有判定，不能改变规则、状态和发放资格。"""

from texsys.evidence import canonical_digest

DESCRIPTIONS = {
  "pressure": ("主管流量满足目标，末端重载支路缺压", "复核支路实测压降、快接样本、调阀余量和泵最小稳定区。"),
  "above-catalog-flow": (
    "偏流或单组退出使剩余快接超出样本筛选流量",
    "核对两侧订货号、液体与温度适用性、回路配对和可隔离性。",
  ),
}


def extract(data, ids):
  modes = {}
  points = data["assembly"]["points"]
  for name, t in data["trials"].items():
    for scenario, r in t["challenges"].items():
      for reason in r["failures"]:
        kind, _, lane = reason.partition(":")
        if kind not in DESCRIPTIONS:
          continue
        title, demand = DESCRIPTIONS[kind]
        record = modes.setdefault(
          kind,
          {
            "title": title,
            "evidence_required": demand,
            "observations": [],
            "owner": "液冷与自控",
            "level": "L4",
            "published": False,
            "field_confirmation": None,
            "waiver": None,
            "source": "设计态合成反例",
          },
        )
        hit = r["lanes"][lane]
        affected = [prefix + lane + "/drop" for prefix in ("supply/", "return/")]
        taps = {tag: ids[v["reference"]] for tag, v in points.items() if v["reference"] in {a + "/V" for a in affected}}
        pointer = "/trials/" + name + "/challenges/" + scenario.replace("/", "~1")
        record["observations"].append(
          {
            "counterexample": "trial.json#" + pointer,
            "evidence_digest": canonical_digest(r),
            "lane": lane,
            "active": r["active"],
            "minimum_margin_kpa": hit.get("margin_kpa"),
            "flow_lpm": hit["lpm"],
            "reference_margin_lpm": hit["reference_margin_lpm"],
            "total_lpm": r["total_lpm"],
            "path": hit["path"],
            "point_to_valve_guid": taps,
          }
        )
  return {
    "input_digest": data["input_digest"],
    "candidates": modes,
    "limits": "一条场景可能影响多组接头，观察条数不能当作事件概率。候选不参与判定。升级前需独立复核、误报测试及责任人批准。",
  }
