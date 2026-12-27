"""Independently drawn engineering glyphs. Coordinates in mm, y down, origin at insertion.
Do not encode evidence in the process pen. Ports and geometry share the same transform.
"""

from math import cos, sin, pi
import re
from texsys_diagram import resolve_symbol

VERSION = "1.2"
INK = "#182c3a"
FINE = "#526270"
ACCENT = "#006662"
DARK = "#0e2234"
RUST = "#99451c"

MEDIA = {
  "CHWS": ("冷冻供水", "#095580", 0.60, ""),
  "CHWR": ("冷冻回水", "#833e25", 0.48, ""),
  "FWS-S": ("设施供水", "#17486b", 0.58, ""),
  "FWS-R": ("设施回水", "#773c26", 0.45, ""),
  "TCS-S": ("技术供液", "#00635c", 0.58, ""),
  "TCS-R": ("技术回液", "#66406d", 0.45, ""),
  "CW": ("冷却水", "#165a56", 0.55, ""),
  "W": ("工艺用水", "#11486e", 0.50, ""),
  "FH": ("消防水", "#8c3431", 0.62, ""),
  "BP": ("解耦", "#313e4d", 0.40, ""),
  "AC": ("交流馈线", INK, 0.45, ""),
  "DC": ("直流馈线", "#31566a", 0.4, ""),
  "SENSE": ("取样", "#343c4b", 0.25, "1,1"),
  "AI": ("模拟输入", ACCENT, 0.35, "3,1.5"),
  "AO": ("模拟输出", ACCENT, 0.35, "3,1.5"),
  "DI": ("开关输入", "#304877", 0.35, "4,1,1,1"),
  "DO": ("开关输出", "#304877", 0.35, "4,1,1,1"),
  "NET": ("通信", "#4e3c6e", 0.35, "5,1,1,1"),
  "ENERGY": ("能量流", "#174467", 0.6, ""),
  "HEAT": ("热流", RUST, 0.55, ""),
  "FLOW": ("功能流", ACCENT, 0.5, ""),
  "CWR": ("冷却回水", "#864528", 0.45, ""),
  "AIR": ("送风", "#17637c", 0.48, ""),
  "SIG": ("控制信号", ACCENT, 0.35, "3,1.5"),
  "STATE": ("状态反馈", "#304877", 0.35, "4,1,1,1"),
  "ALM": ("报警信号", "#9b4535", 0.35, "5,1,1,1"),
  "RES": ("备用路径", "#694224", 0.45, "3,1.5"),
}
WATER = {"W", "CHWS", "CHWR", "CW", "BP", "FH"}
SIGNALS = {"AI", "AO", "DI", "DO", "NET"}


def draw(kind, points=(), **kw):
  return {"op": kind, "points": [list(p) for p in points], **kw}


def line(*points, w=0.36, c=INK, dash="", fill=""):
  return draw("line", points, w=w, c=c, dash=dash, fill=fill)


def rect(x, y, width, h, **style):
  return line((x, y), (x + width, y), (x + width, y + h), (x, y + h), (x, y), **style)


def circle(x, y, r, w=0.36, c=INK, fill=""):
  return draw("circle", [(x, y)], r=r, w=w, c=c, fill=fill)


def text(x, y, label, h=3, align="middle", c=INK):
  return draw("text", [(x, y)], text=str(label), h=h, align=align, c=c)


def arc(x, y, r, a, b):
  return line(
    *[(x + r * cos(i * pi / 180), y + r * sin(i * pi / 180)) for i in [a + (b - a) * k / 18 for k in range(19)]], w=0.32
  )


def port(x, y, kind="water", direction="in", optional=False):
  return dict(x=x, y=y, kind=kind, direction=direction, optional=optional)


def terminals(r, k="water"):
  return {"in": port(-r, 0, k), "out": port(r, 0, k, "out")}


def vertical(r):
  return {"in": port(0, -r, "ac"), "out": port(0, r, "ac", "out")}


def transform(op, x, y, flip=1):
  # Reflection around the insertion point never mirrors lettering.
  return {**op, "points": [[round(x + flip * a, 4), round(y + b, 4)] for a, b in op["points"]]}


def sine(x, y, length, cycles):
  return line(*[(x + length * (i / 28 - 0.5), y - sin(2 * pi * cycles * i / 28)) for i in range(29)], w=0.32)


def make():
  catalog = {}

  def add(key, title, ports, prims, family, ref):
    catalog[key] = dict(
      id=key, title=title, version=VERSION, ports=ports, primitives=prims, family=family, reference=ref
    )

  def wet(key, title, r, shapes, ref="CHW06/1", extra=None):
    add(key, title, terminals(r) | (extra or {}), shapes, "water", ref)

  def power(key, title, r, shapes, ref="gx/80"):
    add(key, title, vertical(r), shapes, "power", ref)

  # The two necks and discharge elbow distinguish a centrifugal pump from a flow arrow.
  pump = [
    # Axial suction, tangential discharge and a separate foundation. No implicit check valve.
    line((-11, 0), (0, 0), w=0.43),
    circle(0, 0, 6, w=0.43),
    arc(0, 0, 1.7, -145, 145),
    line((0, -6), (9, -6), (9, -2), (5.66, -2), w=0.43),
    line((9, -4), (10, -4), (10, 0), (11, 0), w=0.43),
    line((-3.4, 4.9), (-5, 7.5), (5, 7.5), (3.4, 4.9)),
    line((-6.5, 7.5), (6.5, 7.5), w=0.50),
  ]
  wet("pump", "离心泵", 11, pump, "utx/86", {"power": port(0, 7.5, "ac", "in", True)})
  wet(
    "inline-pump",
    "管道泵",
    7,
    [circle(0, 0, 7), line((-3.5, -6), (6, 0), (-3.5, 6)), line((-3.5, -6), (-3.5, 6), w=0.22)],
    "sl-70618/41",
  )
  bow = [line((-5, -3.2), (5, 3.2), (5, -3.2), (-5, 3.2), (-5, -3.2))]
  wet("gate", "闸阀", 5, bow, "utx/76")
  wet("butterfly", "蝶阀", 5, [line((-5, 0), (5, 0)), line((-3, 4), (3, -4)), circle(0, 0, 0.95, fill=INK)], "west/23")
  wet("ball", "球阀", 5, [*bow, circle(0, 0, 2.05, fill="#ffffff")], "water/27")
  wet("globe", "截止阀", 5, [*bow, circle(0, 0, 1.4, fill=INK)], "water/27")
  wet(
    "check",
    "止回阀",
    5,
    [line((-5, -3.2), (3.5, 0), (-5, 3.2), (-5, -3.2)), line((3.5, -4), (3.5, 4), w=0.56), line((3.5, 0), (5, 0))],
    "sl-70618/41",
  )
  wet(
    "control-valve",
    "调节阀",
    5,
    [*bow, line((0, 0), (0, -6)), arc(0, -6, 3.8, 180, 360), line((-3.8, -6), (3.8, -6))],
    "west/23",
    {"cmd": port(0, -9.8, "signal", "in", True)},
  )
  wet(
    "motor-valve",
    "电动阀",
    5,
    [*bow, line((0, 0), (0, -5)), rect(-3, -11, 6, 6), text(0, -6.9, "M", 3.2)],
    "west/23",
    {"cmd": port(0, -11, "signal", "in", True)},
  )
  wet(
    "balance",
    "平衡阀",
    5,
    [
      *bow,
      line((0, 0), (0, -5.7)),
      line((-2.6, -5.7), (2.6, -5.7)),
      line((-3, -2), (-3, -4.5)),
      line((3, -2), (3, -4.5)),
    ],
  )
  wet(
    "strainer",
    "Y 型过滤器",
    7,
    [
      line((-7, 0), (-2, 0), (3, 5)),
      line((2, 0), (7, 0)),
      line((2, 0), (5, 3)),
      line((-2, 0), (2, 0), w=0.21),
      line((2.5, 5.5), (5.5, 2.5)),
      line((0, 0), (4, 4), w=0.23, dash="1,0.7"),
    ],
    "sl-70618/41",
  )
  wet(
    "filter",
    "过滤器",
    7,
    [line((-7, 0), (0, -4), (7, 0), (0, 4), (-7, 0)), line((0, -4), (0, 4), dash="1,1")],
    "sl-70618/41",
  )
  wet(
    "meter",
    "流量计",
    6,
    [circle(0, 0, 6), text(0, 1.4, "F", 4)],
    "sl-70618/41",
    {"read": port(0, -6, "signal", "out", True)},
  )
  wet(
    "joint",
    "软接头",
    5,
    [
      line((-5, 0), (-4, 0), (-3, -2), (-1, 2), (1, -2), (3, 2), (4, 0), (5, 0)),
      line((-5, -3), (-5, 3)),
      line((5, -3), (5, 3)),
    ],
  )
  wet(
    "coil",
    "空调盘管",
    12,
    [
      rect(-12, -7, 24, 14),
      line((-12, 0), (-9, 0), (-6, -4), (-2, 4), (2, -4), (6, 4), (9, 0), (12, 0)),
      line((-12, -9), (12, -9), w=0.22),
      line((9, -10.3), (12, -9), (9, -7.7), w=0.22),
    ],
    "west/23",
  )
  wet(
    "evaporator",
    "冷机蒸发器",
    14,
    [
      line((-14, 0), (-12, 0)),
      line((12, 0), (14, 0)),
      arc(-7, 0, 5, 90, 270),
      arc(7, 0, 5, -90, 90),
      line((-7, -5), (7, -5)),
      line((-7, 5), (7, 5)),
      line((-8, -5), (-8, 5)),
      line((8, -5), (8, 5)),
      line((-6, 2.5), (6, 2.5), (-6, -2.5), (6, -2.5), w=0.25),
    ],
    "west/23",
  )
  wet(
    "exchanger",
    "板式换热器单侧",
    10,
    [rect(-10, -7, 20, 14), *[line((i - 1, 6), (i + 1, -6), w=0.24) for i in range(-7, 8, 3)]],
    "sl-70618/41",
  )
  wet(
    "tank",
    "储罐",
    10,
    [
      arc(0, -4, 8, 180, 360),
      arc(0, 4, 8, 0, 180),
      line((-8, -4), (-8, 4)),
      line((8, -4), (8, 4)),
      line((-10, 0), (-8, 0)),
      line((8, 0), (10, 0)),
      line((-8, 2), (8, 2), w=0.22),
    ],
    "ta/69",
  )
  wet(
    "tower",
    "冷却塔",
    13,
    [
      line((-13, 0), (-10, 0), (-7, -8), (7, -8), (10, 0), (13, 0)),
      line((-10, 0), (-10, 7), (10, 7), (10, 0)),
      line((-9, 4), (9, 4)),
      line((-8, -2), (8, -2)),
      *[line((x, 0), (x - 1, 2), w=0.25) for x in (-6, -3, 0, 3, 6)],
      circle(0, -8, 1.4),
      line((-5, -9), (5, -7)),
    ],
    "west/23",
  )
  wet("bypass", "解耦管段", 7, [line((-7, 0), (7, 0), w=0.5), line((-2, -2), (-2, 2)), line((2, -2), (2, 2))])
  wet(
    "hydrant",
    "消火栓支路接口",
    9,
    [
      line((-9, 0), (9, 0)),
      circle(0, 0, 0.7, fill=INK),
      line((0, 0), (0, -6)),
      line((-2, -1.6), (2, -5.2), (-2, -5.2), (2, -1.6), (-2, -1.6)),
      line((0, -6), (4, -6)),
      line((4, -7.4), (4, -4.6)),
      line((5, -7.4), (5, -4.6)),
    ],
    "project",
  )
  # Electrical single line. Direction is downward along the local y axis.
  power(
    "breaker",
    "断路器",
    8,
    [
      line((0, -8), (0, -4)),
      line((-1.6, -5.6), (1.6, -2.4)),
      line((-1.6, -2.4), (1.6, -5.6)),
      line((0, 4), (-3.5, -3.5), w=0.48),
      circle(0, 4, 0.55),
      line((0, 4), (0, 8)),
    ],
  )
  power(
    "isolator",
    "隔离开关",
    7,
    [line((0, -7), (0, -3)), circle(0, -3, 0.7), line((0, 3), (-4, -3)), circle(0, 3, 0.7), line((0, 3), (0, 7))],
  )
  power("fuse", "熔断器", 6, [rect(-1.7, -4, 3.4, 8), line((0, -6), (0, 6))])
  power(
    "transformer",
    "变压器",
    10,
    [circle(0, -3, 5.5), circle(0, 3, 5.5), line((0, -10), (0, -8.5)), line((0, 8.5), (0, 10))],
    "hn/48",
  )
  power("ct", "电流互感器", 5, [circle(0, 0, 3.7), line((0, -5), (0, 5)), line((3.7, 0), (6, 0))])
  power(
    "vfd",
    "变频器",
    7,
    [
      rect(-8, -7, 16, 14),
      line((-8, 7), (8, -7)),
      sine(-3.8, -3.5, 5.2, 1),
      sine(3.6, 3.2, 5.4, 1.6),
      line((1.5, 5.7), (5.7, 0.7), (4.3, 1.35), w=0.30),
      line((5.7, 0.7), (5.3, 2.2), w=0.30),
    ],
    "west/22",
  )
  catalog["vfd"]["ports"]["cmd"] = port(-8, 0, "signal", "in", True)
  power(
    "ups",
    "不间断电源",
    8,
    [
      rect(-10, -8, 20, 16),
      line((-10, 8), (10, -8)),
      sine(-4.8, -3.8, 6, 1),
      sine(4.8, 3.8, 6, 1),
      # Both storage leads end at the converter, with no external bypass or battery count implied.
      line((-10, -4.5), (-14, -4.5), (-14, -0.9)),
      line((-16.6, -0.9), (-11.4, -0.9), w=0.42),
      line((-15.5, 0.9), (-12.5, 0.9), w=0.50),
      line((-14, 0.9), (-14, 4.5), (-10, 4.5)),
    ],
    "990-91399/12",
  )
  add(
    "ats",
    "双电源转换开关",
    {"in_a": port(-7, -7, "ac"), "in_b": port(7, -7, "ac"), "out": port(0, 8, "ac", "out")},
    [
      rect(-11, -5.8, 22, 12.2, w=0.21),
      line((-7, -7), (-7, -3)),
      line((7, -7), (7, -3)),
      circle(-7, -3, 0.7),
      circle(7, -3, 0.7),
      circle(0, 3, 0.7),
      line((0, 3), (0, 8)),
      line((0, 3), (-5.7, -2.4), w=0.47),
      line((0, 3), (5.7, -2.4), w=0.23, dash="1,1"),
      text(0, -1.6, "AT", 2.8),
    ],
    "power",
    "project",
  )
  add(
    "motor",
    "三相电机",
    {"in": port(0, -7, "ac")},
    [circle(0, 0, 7), text(0, 0.3, "M", 5), text(0, 4.2, "3~", 3)],
    "power",
    "west/22",
  )
  add("load", "负载", {"in": port(0, -5, "ac")}, [line((-5, -5), (5, -5), (0, 4), (-5, -5))], "power", "hn/48")
  add("gen", "发电机", {"out": port(0, 7, "ac", "out")}, [circle(0, 0, 7), text(0, 1.5, "G", 5)], "power", "project")
  add(
    "earth",
    "接地",
    {"in": port(0, -4, "earth")},
    [line((0, -4), (0, 0)), line((-5, 0), (5, 0)), line((-3, 2), (3, 2)), line((-1, 4), (1, 4))],
    "power",
    "gx/80",
  )
  for code, title in [
    ("PI", "压力指示"),
    ("PT", "压力变送"),
    ("PDT", "压差变送"),
    ("TT", "温度变送"),
    ("TI", "温度指示"),
    ("FT", "流量变送"),
    ("LT", "液位变送"),
    ("PS", "压力开关"),
    ("FS", "流量开关"),
  ]:
    ports = {"tap": port(0, 6, "sense")}
    if code == "PDT":
      ports["low"] = port(-6, 0, "sense", "in", True)
    if not code.endswith("I"):
      ports["signal"] = port(6, 0, "signal", "out", True)
    add(code, title, ports, [circle(0, 0, 6, w=0.38)], "instrument", "utx/75")
    catalog[code]["face"] = {"function": code, "radius": 6}
  for code, title, abbr in [
    ("sensor", "现场测量", "PV"),
    ("controller", "控制器", "C"),
    ("drive", "执行机构", "VFD"),
    ("feedback", "状态反馈", "FB"),
    ("io", "点位接口", "I/O"),
    ("plc", "可编程控制器", "PLC"),
    ("alarm", "报警", "ALM"),
  ]:
    prims = [rect(-10, -7, 20, 14), text(0, 1.3, abbr, 3.5)]
    if code == "sensor":
      prims = [circle(0, 0, 7), line((-10, 0), (-7, 0)), line((7, 0), (10, 0)), text(0, 1.3, abbr, 3.5)]
    pins = terminals(10, "signal")
    if code in ("controller", "plc"):
      pins = {
        f"{direction}{i}": port(x, y, "signal", direction, True)
        for direction, x in (("in", -16), ("out", 16))
        for i, y in enumerate([-7, 0, 7], 1)
      }
      prims = [
        rect(-14, -11, 28, 22),
        circle(0, 0, 8),
        *([text(0, 1.3, abbr, 3.7)] if code == "plc" else []),
      ]
      for sign in (-1, 1):
        for y in (-7, 0, 7):
          prims.extend([line((14 * sign, y), (16 * sign, y)), circle(15 * sign, y, 0.52, w=0.22, fill="#ffffff")])
    if code == "alarm":
      prims = [
        line((-10, 0), (-5, 0)),
        line((-6, 3), (-4, 1), (-4, -2), (4, -2), (4, 1), (6, 3), (-6, 3)),
        arc(0, -2, 4, 180, 360),
        circle(0, 4.5, 1),
        line((6, 0), (10, 0)),
      ]
    add(code, title, pins, prims, "control", "west/22")
    if code == "controller":
      catalog[code]["face"] = {"function": abbr, "radius": 8}
  # Both water domains terminate at separate plates. No implied mixed-water junction.
  add(
    "cdu",
    "液冷分配单元",
    {
      "facility_in": port(-16, -6, "fws"),
      "facility_out": port(-16, 6, "fws", "out"),
      "tcs_supply": port(16, -6, "tcs", "out"),
      "tcs_return": port(16, 6, "tcs"),
      "power": port(0, 11, "ac", "in", True),
    },
    [
      rect(-14, -11, 28, 22, w=0.24),
      line((-16, -6), (-5, -6), (-5, 6), (-16, 6), w=0.45),
      line((16, -6), (5, -6), (5, 6), (16, 6), w=0.45),
      rect(-5, -8, 10, 16, w=0.3),
      *[line((i - 1, 7), (i + 1, -7), w=0.24) for i in (-3, 0, 3)],
      circle(9.5, -6, 2.8, fill="#ffffff"),
      line((8, -8), (11, -6), (8, -4)),
      line((-13, -6), (-11, -6)),
      line((-12, -7), (-10, -6), (-12, -5)),
      line((11, 5), (9, 6), (11, 7)),
    ],
    "liquid",
    "sl-70618/41",
  )
  add(
    "fws",
    "设施侧接口",
    {"supply": port(14, -6, "fws", "out"), "return": port(14, 6, "fws")},
    [
      line((-12, -9), (8, -9), (12, -6), (8, -3), (-12, -3), (-12, -9)),
      line((-12, 6), (-8, 3), (12, 3), (12, 9), (-8, 9), (-12, 6)),
      line((12, -6), (14, -6)),
      line((12, 6), (14, 6)),
      text(0, -5, "FWS-S", 2.85),
      text(0, 7, "FWS-R", 2.85),
    ],
    "liquid",
    "project",
  )
  pins = {}
  rack = [rect(-12, -13, 24, 26), line((-12, 0), (12, 0), w=0.28)]
  for suffix, y, x in [("a", -6.5, -5), ("b", 6.5, 5)]:
    pins["tcs_in_" + suffix] = port(-15, y - 3, "tcs")
    pins["tcs_out_" + suffix] = port(-15, y + 3, "tcs", "out")
    pins["power_" + suffix] = port(x, 13, "ac", "in", True)
    rack.extend(
      [
        line((-15, y - 3), (-5, y - 3), (-5, y + 3), (-15, y + 3)),
        rect(-5, y - 4, 14, 8),
        line((0, y - 4), (0, y + 4)),
        text(-2.5, y + 1, suffix.upper(), 3.2),
      ]
    )
    for dy in (-2, 0, 2):
      rack.append(line((1.5, y + dy), (7.5, y + dy), w=0.2))
  add("liquid-rack", "双路液冷机柜", pins, rack, "liquid", "project")
  from .interface_symbols import populate

  populate(catalog, add)
  return catalog


CATALOG = make()


def glyph(kind):
  requested = {"ports": CATALOG[kind]["ports"], "explicit": kind}
  return resolve_symbol(requested, {kind: CATALOG[kind]}, VERSION)["actual"]


def inscription(kind, tag, node=None, target=None):
  """Functional letters and loop identity, never an assumed algorithm or mounting class."""
  if kind == "function" and node:
    mark = tag + "  [" + node["basis"] + "]" + ("  > " + target if target else "")
    return {"USE_NAME": (node["name"], -0.6, 3.75, 31), "TAG_REF": (mark, 4.85, 2.85, 31)}
  face = CATALOG[kind].get("face")
  if not face:
    return {}
  code = face["function"]
  match = re.fullmatch(r"([A-Z]{1,4})-([A-Z]?[0-9]{1,4}[A-Z]?)", tag)
  number = "×××"
  if match and len(match[2]) <= 5 and (kind == "controller" or match[1] == code):
    code, number = match.groups()
  r = face["radius"]
  return {
    "FUNCTION": (code, -0.10 * r, 0.5 * r, 1.45 * r),
    "LOOP": (number, 0.51 * r, 0.47 * r, 1.48 * r),
  }
