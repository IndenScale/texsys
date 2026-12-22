"""Deterministic orthographic information sheets. Geometry represents the study's named groups, not equipment scale."""

from __future__ import annotations
from html import escape
from math import ceil
import unicodedata
from mapping import FAMILY, METHOD, require

INK = "#152f3d"
MUTED = "#476370"
LINE = "#cfdbdc"
SOFT = "#f0f5f4"
TEAL = "#006b63"
RUST = "#ad480a"
LIGHT = "#daefea"
WHITE = "#ffffff"
NAVY = "#23495d"


def units(value):
  return sum(2 if unicodedata.east_asian_width(c) in "FWA" else 1 for c in value)


def lines(value, width):
  current = ""
  for c in value:
    if current and units(current + c) > width and c not in "、，。！？）】」”":
      yield current
      current = ""
    current += c
  if current:
    yield current


def shorten(label, width):
  return label if units(label) <= width else next(lines(label, width - 2)) + "…"


class Sheet:
  def __init__(self, title, description):
    self.shapes = [
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1100" width="1600" height="1100" role="img" aria-labelledby="title description">',
      '<title id="title">' + escape(title) + '</title><desc id="description">' + escape(description) + "</desc>",
      '<style>text{font-family:"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}</style>',
    ]
    self.box(0, 0, 1600, 1100, WHITE)

  def text(self, x, y, label, size=19, ink=INK, bold=400, anchor="start"):
    self.shapes.append(
      f'<text x="{x:g}" y="{y:g}" fill="{ink}" font-size="{size:g}" font-weight="{bold}" text-anchor="{anchor}">{escape(str(label), quote=False)}</text>'
    )

  def box(self, x, y, w, h, fill="none", stroke="none", sw=1, r=0):
    require(
      x >= 0 and y >= 0 and w >= 0 and h >= 0 and x + w <= 1600.001 and y + h <= 1100.001, "Artwork outside sheet"
    )
    self.shapes.append(
      f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" fill="{fill}" stroke="{stroke}" stroke-width="{sw:g}" rx="{r:g}"/>'
    )

  def line(self, x1, y1, x2, y2, ink=LINE, width=1, dashed="none"):
    self.shapes.append(
      f'<line x1="{x1:g}" x2="{x2:g}" y1="{y1:g}" y2="{y2:g}" stroke="{ink}" stroke-width="{width:g}" stroke-dasharray="{dashed}"/>'
    )

  def note(self, x, y, text, width, step=28, size=18, ink=MUTED):
    for row in lines(text, width):
      self.text(x, y, row, size, ink)
      y += step
    return y

  def obj(self, name, title):
    self.shapes.append(f'<g data-object="{escape(name)}"><title>{escape(title)}</title>')

  def end(self):
    self.shapes.append("</g>")

  def render(self):
    return "\n".join(self.shapes + ["</svg>", ""])


def fixture(g, r, plan, score):
  f = r["observed"]
  rows = f["rows"]
  cols = f["columns"]
  dx = min(110, 970 / cols)
  dy = min(99, 618 / rows)
  w, h = dx * cols, dy * rows
  x0 = 603 - w / 2
  y0 = 573 - h / 2
  g.text(69, 199, "接点与测试帧", 26, INK, 600)
  g.text(1098, 198, f"{rows} 行  ×  {cols} 列    /    {len(plan)} 个接点", 19, MUTED, 400, "end")
  for i in range(cols):
    g.text(x0 + dx * (i + 0.5), y0 - 15, "C" + str(i), 16, MUTED, 500, "middle")
  for i in range(rows):
    g.text(x0 - 17, y0 + dy * (i + 0.5) + 6, "R" + str(i), 16, MUTED, 500, "end")
    g.box(x0, y0 + i * dy, w, dy, SOFT if i % 2 == 0 else "#f9fafa")
  for i in range(cols + 1):
    g.line(x0 + dx * i, y0, x0 + dx * i, y0 + h, WHITE, 2)
  for i in range(rows + 1):
    g.line(x0, y0 + dy * i, x0 + w, y0 + dy * i, WHITE, 2)
  for i, ((a, b), step) in enumerate(zip(f["sites"], plan, strict=True)):
    x, y = x0 + dx * b, y0 + dy * a
    primary = step == min(plan)
    g.obj(f"K{i:03d}", f"接点 {i} · 行 {a} · 列 {b} · 帧 {step}")
    g.box(x + 2, y + 2, dx - 4, dy - 4, TEAL if primary else LIGHT, r=4)
    g.text(x + dx / 2, y + dy / 2 + min(7, dy / 6), step, min(25, dy * 0.56), WHITE if primary else TEAL, 600, "middle")
    g.end()
  g.box(70, 927, 18, 18, TEAL, r=3)
  g.text(100, 943, f"帧 {min(plan)} 同时测试", 18)
  g.box(343, 927, 18, 18, LIGHT, r=3)
  g.text(373, 943, "数字为帧号", 18)
  g.text(1097, 943, "空格没有选中接点  ·  行列均从 0 起", 18, MUTED, 400, "end")


def fabric(g, r, plan, score):
  o, f = r["study"], r["observed"]
  g.text(69, 199, "分组内的接入与上行", 26, INK, 600)
  g.text(1098, 198, f"{f['nodes']:,} 节点    /    {f['aggregate_packages']:,} 端点", 19, MUTED, 400, "end")
  require(len(plan) <= 3, "Additional sheet required")
  stride = min(328, 675 / len(plan))
  y0 = 557 - stride * len(plan) / 2
  for idx, (copies, n, leaves, spines) in enumerate(plan):
    mid = y0 + stride * (idx + 0.5)
    lo = mid - 94
    hi = mid + 93
    down = n * f["packages_per_node"] * o["links_per_package"]
    up = leaves * spines
    peak = ceil(down / leaves)
    spare = spines - o["spine_out"] - peak
    g.box(69, lo, 1029, hi - lo, SOFT, r=9)
    g.text(91, mid - 54, f"P{idx:02d}    组型 {idx}    ×    {copies} 组", 18, NAVY, 600)
    g.text(1076, mid - 54, f"退出一台脊交换机后，每叶最少余 {spare} 条上行", 18, TEAL, 600, "end")
    for x, code, title, value in (
      (93, "N", "计算节点", n),
      (480, "L", "叶交换机", leaves),
      (867, "S", "脊交换机", spines),
    ):
      g.obj(f"P{idx:02d}-{code}", f"{title} · 每组 {value}")
      g.box(x, mid - 28, 202, 74, WHITE, LINE, r=5)
      g.text(x + 101, mid + 17, f"{title}  {value}", 21, INK, 600, "middle")
      g.end()
    for x, code, count, label in [(295, "A", down, "接入"), (682, "U", up, "上行")]:
      g.obj(f"P{idx:02d}-{code}", f"{label} · 每组 {count} 条")
      g.line(x, mid + 6, x + 185, mid + 6, TEAL, 3)
      g.line(x, mid + 13, x + 185, mid + 13, TEAL, 2)
      g.text(x + 92, mid - 7, f"{label} {count}", 17, TEAL, 500, "middle")
      g.end()
    g.text(
      584,
      mid + 77,
      f"最忙叶使用 {peak} + {spines} = {peak + spines} 个端口    /    单台上限 {o['ports']}",
      17,
      MUTED,
      400,
      "middle",
    )
  g.text(69, 943, "图中数字为单组数量，汇总按各组型的重复数展开", 18, MUTED)
  g.text(1097, 943, f"合计 {score['switches']:,} 台交换机   ·   {score['cables']:,} 条链路", 18, INK, 600, "end")


def transfer(g, r, plan, score):
  f = r["observed"]
  n = f["active"] + f["reserve"]
  g.text(69, 199, "单路退出时的整柜转供", 26, INK, 600)
  g.text(1098, 198, f"{len(plan)} 柜    /    {f['it_kw']:,} kW", 19, MUTED, 400, "end")
  require(n <= 6, "Additional sheet required")
  x0, y0 = 215, 289
  w, h = 878 / n, 548 / (n + 1)
  capacities = [q["kw"] for q in f["distribution"] for _ in range(q["count"])]
  peak = score["peak_kw"]
  for train in range(n):
    g.text(x0 + (train + 0.5) * w, 264, f"T{train}", 20, INK, 600, "middle")
  for idx, loss in enumerate([None, *range(n)]):
    y = y0 + idx * h
    g.text(70, y + h / 2 + 5, "正常" if loss is None else f"T{loss} 退出", 19, MUTED)
    for i in range(n):
      x = x0 + i * w
      value = sum(
        q for q, (first, second) in zip(capacities, plan, strict=True) if (second if first == loss else first) == i
      )
      g.obj(f"T{i}", f"路径 T{i} · {value} kW")
      g.box(x + 4, y + 4, w - 8, h - 8, SOFT if i != loss else "#f6f4f1", r=5)
      if i != loss:
        g.text(x + 20, y + h / 2 - 2, f"{value:,} kW", 21, RUST if value == peak else INK, 600)
        g.box(x + 20, y + h / 2 + 14, w - 40, 9, "#d4e1e2", r=2)
        g.box(x + 20, y + h / 2 + 14, (w - 40) * value / f["ups_kw"], 9, RUST if value == peak else TEAL, r=2)
      else:
        g.text(x + w / 2, y + h / 2 + 6, "退出", 19, MUTED, 500, "middle")
      g.end()
  g.text(69, 902, f"每格以上限 {f['ups_kw']:,} kW 为满刻度。所有在役路径的功率合计须等于 IT 负荷。", 19, MUTED)
  g.box(70, 928, 17, 17, RUST, r=3)
  g.text(100, 943, f"最重路径 {peak:,} kW", 18)
  g.text(1097, 943, f"峰值时仍余 {score['headroom_kw']:,} kW", 18, TEAL, 600, "end")


def thermal(g, r, plan, score):
  f, o = r["observed"], r["study"]
  g.text(69, 199, "失去最大模块后的可用容量", 26, INK, 600)
  g.text(1098, 198, f"IT 负荷   {f['it_kw']:,} kW", 19, MUTED, 400, "end")
  for i, (counts, bank, name, code) in enumerate(
    zip(plan, ("liquid", "air"), ("液冷", "风冷"), ("L", "A"), strict=True)
  ):
    y = 269 + 320 * i
    available = [size for num, size in zip(counts, o[bank + "_kw"], strict=True) for _ in range(num)]
    q = f["it_kw"] * f[bank + "_pct"] / 100
    total = sum(available)
    lost = max(available)
    remain = total - lost
    g.text(70, y, name, 23, INK, 600)
    g.text(1096, y, f"退出 {lost} kW   ·   余量 {remain - q:,.2f} kW", 19, TEAL, 600, "end")
    for n, (key, v, ink) in enumerate((("装机", total, NAVY), ("退出后", remain, TEAL), ("需求", q, RUST))):
      yy = y + 42 + n * 54
      g.text(73, yy + 11, key, 18, MUTED)
      g.box(198, yy - 7, 695, 22, SOFT, r=3)
      g.box(198, yy - 7, 695 * v / total, 22, ink, r=3)
      g.text(1095, yy + 11, (f"{v:,.2f}" if n == 2 else f"{v:,}") + " kW", 19, INK, 600, "end")
    for j, (num, size) in enumerate(zip(counts, o[bank + "_kw"], strict=True)):
      if num:
        g.obj(f"{code}{size}", f"{size} kW × {num}")
        g.text(198 + j * 241, y + 228, f"{size} kW × {num} 台", 18, NAVY)
        g.end()
    if not i:
      g.line(70, y + 264, 1098, y + 264)
  g.text(69, 942, "两组按各自装机容量定标", 18, MUTED)
  g.text(1097, 942, f"水侧参考流量 {score['water_flow_kg_s']:.3f} kg/s", 18, TEAL, 600, "end")


def diagnose(g, r, plan, score):
  o = r["study"]
  ids = sorted(plan)
  points = o["endpoints"]
  g.text(69, 199, "单端点故障的报警组合", 26, INK, 600)
  g.text(1098, 198, f"{len(points)} 个端点    /    {len(ids)} 个测点", 19, MUTED, 400, "end")
  x0, y0 = 159, 283
  dx = min(77, 922 / len(ids))
  dy = min(64, 584 / len(points))
  x0 += (922 - dx * len(ids)) / 2
  y0 += (584 - dy * len(points)) / 2
  for idx in range(len(points)):
    if idx % max(1, ceil(26 / dy)) == 0:
      g.text(x0 - 13, y0 + dy * (idx + 0.5) + 5, f"E{idx:03d}", 15, MUTED, 500, "end")
    g.box(x0, y0 + idx * dy, len(ids) * dx, dy, SOFT if idx % 2 == 0 else "#f8faf9")
  for idx, probe in enumerate(ids):
    if idx % max(1, ceil(62 / dx)) == 0:
      g.text(x0 + dx * (idx + 0.5), y0 - 16, f"P{probe:04d}", 14, MUTED, 500, "middle")
    x = x0 + dx * idx
    g.line(x, y0, x, y0 + dy * len(points), WHITE, 1)
    a, b = o["probes"][probe]
    g.obj(f"P{probe:04d}", f"测点 {probe} 连接端点 {a} 与 {b}")
    for y in [a, b]:
      g.box(x + 1, y0 + y * dy + 0.5, dx - 2, dy - 1, TEAL, r=1)
    g.end()
  g.box(70, 927, 17, 17, TEAL, r=3)
  g.text(100, 943, "该行端点失效时，对应列的测点报警", 18)
  g.text(1097, 943, "横轴按测点编号升序，纵轴按端点序号", 18, MUTED, 400, "end")


CHARTS = {"fixture": fixture, "fabric": fabric, "transfer": transfer, "diagnose": diagnose, "thermal": thermal}


def render(packet):
  key = packet["key"]
  kind = packet["family"]
  title, quantity, unit, scope = FAMILY[kind]
  report = packet["assessments"]["best"]
  proof = packet["proof"]
  val = report["quality"]["value"]
  g = Sheet(title + " · " + key, packet["label"] + "。" + scope)
  g.box(0, 0, 1600, 9, TEAL)
  g.text(66, 57, "TEXSYS    /    工程复核    +    " + key, 18, TEAL, 600)
  g.text(65, 117, title, 42, INK, 600)
  g.text(1534, 61, shorten(packet["label"], 62), 22, INK, 500, "end")
  g.text(1534, 110, "逻辑方案图     ·     无比例     ·     研究工况", 18, MUTED, 400, "end")
  g.line(65, 147, 1535, 147, INK, 2)
  g.line(1142, 180, 1142, 965, LINE, 2)
  recipe = packet["contract"]["recipe"]
  CHARTS[kind](g, recipe, packet["simulations"]["best"]["plan"], report["metrics"])
  g.text(1180, 199, quantity, 22, MUTED, 500)
  g.text(1178, 270, f"{val:,} {unit}", 43, TEAL, 600)
  g.text(1180, 321, f"已证下界   {proof['lower']:,} {unit}", 20, INK, 500)
  g.note(1180, 357, METHOD[proof["method"]], 32, 27, 17)
  g.line(1180, 405, 1533, 405)
  g.text(1180, 451, "核对记录", 22, INK, 600)
  for i, (name, count) in enumerate(
    [
      ("关联对象", len(packet["schedule"])),
      ("校核记录", len(report["checks"])),
      ("初始违反项", sum(packet["conflicts"].values())),
      ("当前违反项", sum(c["status"] != "pass" for c in report["checks"])),
    ]
  ):
    y = 498 + i * 44
    g.text(1180, y, name, 18, MUTED)
    g.text(1530, y, f"{count:,}", 20, INK, 600, "end")
  g.line(1180, 678, 1533, 678)
  g.text(1180, 724, "适用条件", 22, INK, 600)
  yy = g.note(1180, 768, scope, 34, 29, 18)
  require(yy < 966, "Scope overflow")
  g.line(65, 991, 1535, 991, INK, 2)
  g.text(65, 1036, "源件   " + packet["source"]["lineage"]["seal"][7:23], 18, MUTED)
  g.text(540, 1036, "合约   " + packet["contract"]["digest"][7:23], 18, MUTED)
  g.text(1020, 1036, "方案   " + report["candidate"][7:23], 18, MUTED)
  g.text(1535, 1036, "01  /  01", 18, INK, 600, "end")
  return g.render()
