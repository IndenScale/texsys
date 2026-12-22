"""A3 机位与管线试配图。平面和纵向投影均由实际构件按米制换算。"""

from html import escape
from math import fsum

INK = "#162f44"
MUTED = "#456378"
BLUE = "#0769be"
RED = "#c0472b"
TEAL = "#007c6d"
GOLD = "#956009"


def plan(cfg, data, digest):
  layout, assembly = data["layout"], data["assembly"]
  width, depth = cfg["placement"]["room_xy_m"]
  ratio = max(75, 1000 * width / 374, 1000 * depth / 134, 1000 * cfg["water"]["support"]["soffit_m"] / 66)
  scale = 4000 / ratio
  left = 94

  def x(value):
    return left + value * scale

  def y(value):
    return 682 - value * scale

  def z(value):
    return 1009 - value * scale

  out = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 1680 1188">',
    '<style>text{font-family:"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}</style>',
  ]

  def label(a, b, t, size=15, c=INK, align="start", weight=500):
    out.append(
      f'<text x="{a:.2f}" y="{b:.2f}" font-size="{size}" text-anchor="{align}" fill="{c}" font-weight="{weight}">{escape(str(t))}</text>'
    )

  def line(a, b, c, d, color=INK, w=1, dash="none"):
    out.append(
      f'<path d="M{a:.2f},{b:.2f} L{c:.2f},{d:.2f}" stroke="{color}" stroke-width="{w:.2f}" stroke-dasharray="{dash}"/>'
    )

  def rect(a, b, w, h, color=INK, fill="none", sw=1):
    out.append(
      f'<rect x="{a:.2f}" y="{b:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" stroke="{color}" stroke-width="{sw}"/>'
    )

  def tag(a, b, title, direction=0):
    line(a, b, a + direction, b - 24, MUTED)
    line(a + direction, b - 24, a + direction, b - 42, MUTED)
    label(a + direction, b - 48, title, 14, INK, "middle", 650)

  rect(0, 0, 1680, 1188, "none", "#ffffff")
  rect(29, 26, 1622, 1136, INK, "none", 2)
  rect(29, 26, 1622, 82, "none", INK)
  label(61, 78, "S2-Hall   /   高密度双柜试配", 32, "white", weight=650)
  label(668, 76, "01    机位、进出通道与二次侧管线", 22, "#cbdde9")
  label(1618, 76, "DC05   ·   M-01   /   研究图", 22, "white", "end", 600)
  label(48, 136, "平面", 17, INK, weight=650)
  for i in range(0, int(width) + 1, 2):
    line(x(i), y(0), x(i), y(depth), "#e0e8ed")
    label(x(i), y(0) + 21, str(i), 13, MUTED, "middle")
  for i in range(0, int(depth) + 1, 2):
    line(x(0), y(i), x(width), y(i), "#e0e8ed")
    label(left - 13, y(i) + 5, str(i), 13, MUTED, "end")
  rect(left, y(depth), width * scale, depth * scale, INK, "none", 1.8)
  door = cfg["placement"]["rack_exit"]
  start, end = door["opening_x_m"]
  line(x(start), y(0), x(end), y(0), "white", 5)
  line(x(start), y(0), x(end), y(0), TEAL, 2, "5,5")
  for item in assembly["removal"].values():
    (xx, _, _), (ww, _, _) = item["sweep"]["at"], item["sweep"]["size"]
    rect(x(xx), y(2), scale * ww, 2 * scale, "none", "#e2f6f1")
    a = x(xx + ww / 2)
    line(a, y(1.65), a, y(0.32), TEAL, 2)
    for dx in (-6, 6):
      line(a, y(0.32), a + dx, y(0.32) - 9, TEAL, 2)
  label(
    x(end) + 16, y(0.40), f"假设门洞  {(end - start) * 1000:.0f} × {door['clear_height_m'] * 1000:.0f} mm", 15, TEAL
  )
  colors = {"column": "#aebcca", "base": "#e9edf1", "rack": "#c5e4e0", "ups": "#ffe9be", "cdu": "#d7e9fc"}
  mech = cfg["placement"]
  units = [(k, v) for k, v in layout["objects"].items() if v["role"] in ("cdu", "ups", "rack")]
  for key, obj in units:
    (a, b, _), (w, d, _) = obj["at"], obj["size"]
    rect(
      x(a), y(b + d + mech["rear_m"]), w * scale, (d + mech["front_m"] + mech["rear_m"]) * scale, "#b2c9ce", "#f4f9fa"
    )
  objects = sorted(layout["objects"].items(), key=lambda it: it[1]["role"] != "base")
  for key, obj in objects:
    (a, b, c), (w, d, h) = obj["at"], obj["size"]
    role = obj["role"]
    rect(x(a), y(b + d), w * scale, d * scale, INK, colors[role], 1.5)
    if role == "column":
      label(x(a + w / 2), y(b + d) - 12, key, 14, MUTED, "middle")
      line(x(a), y(b), x(a + w), y(b + d))
    else:
      rect(x(a), z(c + h), w * scale, h * scale, INK, colors[role], 1.4)
  for i, (key, obj) in enumerate(sorted(units, key=lambda it: it[1]["at"][0])):
    a, b, _ = obj["at"]
    w, d, h = obj["size"]
    tag(x(a + w / 2), y(b + d + mech["rear_m"]), key, -14 if i % 2 == 0 else 14)
    line(x(a), y(b), x(a + w), y(b), TEAL, 3)
    label(x(a + w / 2), z(0) + 23, key.split("-")[-1] if obj["role"] == "rack" else key, 13, INK, "middle")
  line(x(0), z(0), x(width), z(0), INK, 2)
  soffit = cfg["water"]["support"]["soffit_m"]
  line(x(0), z(soffit), x(width), z(soffit), MUTED, 1, "9,6")
  for item in assembly["pieces"].values():
    (a, b, c), (e, f, g) = item["points_m"]
    color = BLUE if item["leg"] == "supply" else RED
    sw = max(1.65, scale * item["hydraulic_section"]["outside_m"])
    if item["role"] == "header":
      line(x(a), y(b), x(e), y(f), color, sw)
    if color == BLUE:
      line(x(a), z(c), x(e), z(g), color, sw)
  for k, item in assembly["valves"].items():
    (a, b, c), (w, d, h) = item["at"], item["size"]
    if k.startswith("supply/"):
      rect(x(a), z(c + h), w * scale, h * scale, INK, BLUE)
    rect(x(a + w / 2) - 3, y(b + d / 2) - 3, 6, 6, INK, "white")
  for key, s in layout["supports"].items():
    if not key.startswith("supply/"):
      continue
    a, b, c = s["position_m"]
    line(x(a), z(soffit), x(a), z(c) - 3, MUTED, 1.4)
    line(x(a) - 4, z(c) + 4, x(a) + 4, z(c) + 4, INK, 2)
    rect(x(a) - 2, z(soffit) - 2, 4, 4, INK, MUTED)
  for a, txt, color in ((130, "二次供液", BLUE), (292, "二次回液", RED), (454, "移出方向", TEAL)):
    line(a, 196, a + 39, 196, color, 4)
    label(a + 49, 202, txt, 17)
  label(1518, 193, "+Y", 15, MUTED, "middle")
  line(1518, 261, 1518, 207, MUTED, 2)
  for i in (-7, 7):
    line(1518, 207, 1518 + i, 222, MUTED, 2)
  length = fsum(v["length_m"] for v in assembly["pieces"].values())
  label(130, 283, "试配条件", 18, TEAL, weight=650)
  label(130, 318, f"柜前 / 后净空    {mech['front_m']:.2f} / {mech['rear_m']:.2f} m", 16)
  label(130, 350, "浅色为检修空间，门外及吊装路径待核", 15, MUTED)
  label(765, 286, "管段与连接", 18, TEAL, weight=650)
  label(
    765,
    322,
    f"轴线  {assembly['gross_m']:.3f} m     /     净管  {length:.3f} m     /     阀件  {len(assembly['valves'])} 个",
    16,
  )
  label(
    765,
    353,
    f"总管支点  {len(layout['supports'])} 组     /     功能测点  {len(assembly['points'])} 个     /     配对待厂商确认",
    15,
    MUTED,
  )
  label(45, 729, "纵向投影    /    供液侧", 17, INK, weight=650)
  for value in (0, cfg["water"]["header_z_m"], soffit):
    label(87, z(value) + 5, f"{value:+.2f}", 13, MUTED, "end")
    line(left, z(value), x(2.6), z(value), MUTED, 1, "4,5")
  label(x(14), z(2.35), "支吊架按直管充液重试配，未校核基材与抗震", 17, INK, "middle")
  label(x(14), z(1.7), "投影省略同标高回液管。两路阀件与接口见 IFC。", 15, MUTED, "middle")
  line(29, 1054, 1651, 1054, INK, 2)
  label(61, 1094, "设计态   /   假设布置   /   不得用于施工、采购或签发", 20, RED, weight=650)
  label(61, 1134, "本图未表达一次水系统、桥架和施工预留。设备仅示外包络。三通与弯头为连接节点。", 16, MUTED)
  line(1010, 1054, 1010, 1162)
  label(1042, 1095, f"A3    /    1∶{ratio:g}    /    坐标与标高均为 m", 19, INK, weight=650)
  label(1042, 1133, f"输入摘要   {digest[:31]}…", 16, MUTED)
  out.append("</svg>")
  return "\n".join(out) + "\n"
