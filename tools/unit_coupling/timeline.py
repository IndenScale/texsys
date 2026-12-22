"""按审查窗口投影供液、反馈和可用冷量。曲线点均取自同一次联算。"""

from html import escape
from .simulation import point, protected


def chart(ctx, run, check):
  e = ctx["e10"]
  m = ctx["model"]
  cap = ctx["cfg"]["water"]["stage_heat_rejection_kw"]
  rows = [r for r in run["trace"] if 0 <= r["t"] <= e["end_s"]]
  pts = protected(ctx, run["active"])
  cdu = point(run["active"])
  ink = "#162f44"
  muted = "#466479"
  red = "#bf3b27"
  teal = "#006f66"
  blue = "#2067b0"
  gold = "#a15e06"
  grid = "#dce5ea"
  out = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 1680 1188">',
    '<style>text{font-family:"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}</style>',
  ]

  def txt(a, b, value, size=18, color=ink, anchor="start", weight=500):
    out.append(
      f'<text x="{a:.2f}" y="{b:.2f}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>'
    )

  def line(x, y, u, v, color=grid, w=1, dash="none"):
    out.append(
      f'<path d="M{x:.2f} {y:.2f} L{u:.2f} {v:.2f}" stroke="{color}" stroke-width="{w}" stroke-dasharray="{dash}"/>'
    )

  def rect(x, y, w, h, fill):
    out.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}"/>')

  left = 126
  right = 1574

  def x(t):
    return left + (right - left) * t / e["end_s"]

  def panel(top, base, lo, hi, marks):
    def y(v):
      return base - (v - lo) * (base - top) / (hi - lo)

    for tick in marks:
      line(left, y(tick), right, y(tick))
      txt(left - 18, y(tick) + 6, f"{tick:g}", 17, muted, "end")
    for t in range(0, e["end_s"] + 1, 60):
      line(x(t), top, x(t), base, grid)
    return y

  def curve(y, values, color, w=4, dash="none"):
    points = []
    for r, v in zip(rows, values, strict=True):
      if v is not None:
        points.append(f"{x(r['t']):.2f},{y(v):.2f}")
    out.append(
      f'<polyline fill="none" stroke="{color}" stroke-width="{w}" stroke-linejoin="round" stroke-dasharray="{dash}" points="{" ".join(points)}"/>'
    )

  rect(0, 0, 1680, 1188, "white")
  rect(0, 0, 1680, 116, ink)
  txt(68, 52, "S2-Hall    /    柜侧供液与测温偏差", 34, "white", weight=650)
  txt(68, 89, "DC06    D16    /    双柜虚拟联动    ·    设计态研究", 19, "#c6d9e9")
  txt(1604, 68, f"{run['active']}   ·   {run['rail']} 列   /   {run['id']}", 26, "white", "end", 600)
  txt(65, 166, "01   供液温度   /   °C", 24, weight=650)
  for pos, label, color, dash in [
    (592, "CDU 物理模型", red, "none"),
    (854, "CDU 读数", gold, "9,4"),
    (1070, "柜侧最高值", blue, "none"),
    (1325, "研究限值", muted, "6,6"),
  ]:
    line(pos, 160, pos + 44, 160, color, 4, dash)
    txt(pos + 55, 167, label, 18)
  truth = [r["physical"][cdu] for r in rows]
  seen = [r["readings"][cdu] for r in rows]
  racks = [max(r["physical"][k] for k in pts[1:]) for r in rows]
  upper = max(41, int(max(truth + racks)) + 2)
  lower = min(28, int(min(v for v in seen if v is not None)) - 1)
  y = panel(214, 587, lower, upper, range(lower, upper + 1, 2))
  line(left, y(e["maximum_supply_c"]), right, y(e["maximum_supply_c"]), muted, 2, "6,6")
  curve(y, racks, blue)
  curve(y, truth, red)
  curve(y, seen, gold, 4, "9,4")
  marker = check["first_temperature"]
  if marker is not None:
    t = marker["at_s"]
    line(x(t), 204, x(t), 587, red, 1.7, "5,5")
    txt(x(t) - 10, 233, f"{t:g} s   首个供液点越限", 18, red, "end", 650)
  txt(65, 647, "02   可用蓄冷量   /   kWh", 23, weight=650)
  y = panel(684, 800, 0, m["store"]["useful_kwh"], [0, m["store"]["useful_kwh"] / 2, m["store"]["useful_kwh"]])
  curve(y, [r["cold_kwh"] for r in rows], teal)
  if "storage_empty_s" in run["events"]:
    t = run["events"]["storage_empty_s"]
    txt(x(t) + 12, 783, f"{t:.1f} s   蓄冷耗尽", 18, teal, weight=650)
  txt(65, 859, "03   排热能力与实际排热   /   kW", 23, weight=650)
  for pos, label, color, dash in [
    (887, "蓄冷吸热功率", teal, "none"),
    (1150, "冷源能力", muted, "6,5"),
    (1362, "冷源排热", blue, "none"),
  ]:
    line(pos, 853, pos + 44, 853, color, 4, dash)
    txt(pos + 55, 860, label, 18)
  ceiling = max(cap, m["store"]["kw"])
  y = panel(897, 1026, 0, ceiling, [0, ceiling / 2, ceiling])
  curve(y, [r["available_plant_kw"] for r in rows], muted, 3, "6,5")
  for k, color in (("storage", teal), ("plant", blue)):
    curve(y, [r.get("interval_kj", {}).get(k) for r in rows], color)
  for t in range(0, e["end_s"] + 1, 60):
    txt(x(t), 1059, t, 18, muted, "middle")
  txt(right, 1097, "失电后时间   /   s", 17, muted, "end")
  line(65, 1116, 1610, 1116, ink)
  txt(65, 1156, "按 1 s 采样，功率取随后一秒的区间平均值。模拟测点与假设蓄冷均待现场取证。", 17, muted)
  txt(1608, 1156, ctx["digest"][:28] + "…", 17, muted, "end")
  return "\n".join([*out, "</svg>", ""])
