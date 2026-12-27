"""Port-bearing components for open interfaces, partial plant studies and monitoring paths.

These are independent conventions. A material boundary is one-sided, a service port is not
a pipe, and a directed heat path never supplies mass continuity.
"""

from .catalog import INK, actuator, circle, line, port, rect, terminals, text


def populate(symbols, add):
  def symbol(key, name, pins, drawing, family="boundary", ref="project"):
    add(key, name, pins, drawing, family, ref)
    symbols[key]["interface_only"] = True

  def out(x, y, k="water", optional=False):
    return port(x, y, k, "out", optional)

  def inside(x, y, k="water", optional=False):
    return port(x, y, k, "in", optional)

  def source(name):
    return symbols[name]["primitives"]

  def stub(x, y):
    return circle(x, y, 0.72, w=0.3, fill="#ffffff")

  # Functional boundaries can receive a second utility from either face. No hydraulic port.
  symbol(
    "function",
    "功能单元",
    {
      "in": inside(-17, 0, "function", True),
      "out": out(17, 0, "function", True),
      "top": inside(0, -8, "function", True),
      "bottom": inside(0, 8, "function", True),
      "down": out(0, 8, "function", True),
      "up": out(0, -8, "function", True),
    },
    [rect(-17, -8, 34, 16, w=0.44)],
    ref="winkler/121",
  )
  # Keep the two chiller-side symbols distinct from an independent plate heat exchanger.
  symbol(
    "condenser",
    "冷机冷凝侧",
    terminals(14),
    [*source("evaporator")[:-1], *[line((-7, y), (7, y), w=0.26) for y in (-2, 0, 2)]],
    "water",
    "west/23",
  )
  symbol("heat-transfer", "换热功能", terminals(10, "function"), source("exchanger"))
  symbol(
    "paired-header",
    "供回水分界",
    {
      "s_in": inside(-12, 0),
      "s_out": out(12, 0),
      "r_in": inside(12, 12),
      "r_out": out(-12, 12),
    },
    [
      rect(-10, -2.5, 20, 17, w=0.23, dash="1,1"),
      line((-12, 0), (12, 0), w=0.6),
      line((12, 12), (-12, 12), w=0.48),
      line((-1, -1.5), (2, 0), (-1, 1.5)),
      line((1, 10.5), (-2, 12), (1, 13.5)),
      text(0, 7.2, "S  /  R", 3),
    ],
    "water",
  )

  def pair():
    return [
      line((12, 0), (9, -3), (-12, -3), (-12, 3), (9, 3), (12, 0)),
      line((-12, 12), (-9, 9), (12, 9), (12, 15), (-9, 15), (-12, 12)),
      text(0, 1.1, "S", 3),
      text(0, 13.1, "R", 3),
    ]

  symbol("supply-return", "供出与回入", {"supply": out(12, 0), "return": inside(12, 12)}, pair(), "water")
  symbol(
    "return-supply",
    "末端网接口",
    {"supply": inside(-12, 0), "return": out(-12, 12)},
    [
      line((-12, 0), (8, 0), (8, 12), (-12, 12), w=0.5),
      rect(-10, -3, 21, 18, dash="1,1", w=0.24),
      line((-3, -1.5), (0, 0), (-3, 1.5)),
      line((0, 10.5), (-3, 12), (0, 13.5)),
      text(-1, 7, "S / R", 3),
    ],
    "water",
  )
  symbol(
    "service-hub",
    "供冷范围边界",
    {"cold": out(12, -8), "service": out(12, 0, "function"), "facility": out(12, 8, "fws")},
    [rect(-13, -11, 23, 22, w=0.25, dash="1,1")]
    + [
      op
      for y, code in [(-8, "CHW"), (0, "Q"), (8, "FWS")]
      for op in [text(-5, y + 1, code, 2.75), line((1, y), (12, y)), line((5, y - 1.5), (8, y), (5, y + 1.5))]
    ],
  )
  symbol(
    "air-terminal",
    "水冷末端服务",
    {"in": inside(-12, 0), "zone": out(12, 0, "function")},
    [
      rect(-12, -7, 24, 14),
      line((-12, 0), (-8, 0), (-5, -4), (-2, 4), (1, -4), (3, 1)),
      line((5, 0), (12, 0)),
      line((7, -2), (10, 0), (7, 2)),
    ],
  )
  symbol(
    "plenum",
    "下送风静压箱",
    terminals(12, "function"),
    [
      line((-12, 0), (-9, 0), (-9, 6), (9, 6), (9, 0), (12, 0)),
      line((-10, -1), (10, -1), w=0.55),
      *[op for x in [-6, 0, 6] for op in [line((x, 3), (x, -6)), line((x - 1.4, -3), (x, -6), (x + 1.4, -3))]],
    ],
  )
  symbol(
    "plate-load",
    "冷板服务边界",
    {"in": inside(-12, 0, "tcs"), "zone": out(12, 0, "function")},
    [
      rect(-10, -7, 20, 14),
      line((-12, 0), (-8, 0), (-8, -4), (5, -4), (5, 0), (-4, 0), (-4, 4), (7, 4)),
      line((10, 0), (12, 0)),
      line((6, -7), (6, 7), w=0.2),
    ],
  )
  symbol(
    "air-source",
    "空气处理边界",
    {"air": out(14, 0, "air")},
    [
      rect(-13, -7, 25, 14),
      line((-11, -5), (-7, 5), (-3, -5)),
      circle(4, 0, 5),
      line((2, -3), (8, 0), (2, 3), (2, -3)),
      line((9, 0), (14, 0)),
    ],
  )
  for name, title, k in [("area", "服务区域", "function"), ("air-area", "送风边界", "air")]:
    symbol(
      name,
      title,
      {"in": inside(-13, 0, k)},
      [
        line((-13, 0), (-10, 0)),
        rect(-10, -7, 20, 14, dash="3,1.5", w=0.27),
        line((-9, 6), (-9, -6), (0, -6), w=0.45),
        text(0, 1.4, "Z", 3.5),
      ],
    )
  # Readout and command points are not motor power. A status output cannot start a pump.
  symbol(
    "speed-pump",
    "泵与调速接口",
    terminals(11) | {"out": out(11, -4), "cmd": inside(0, 10, "signal")},
    [*source("pump"), line((0, 7.5), (0, 10)), stub(0, 9)],
    "water",
    "utx/86",
  )
  symbol(
    "status-pump",
    "泵与运行反馈",
    terminals(11) | {"out": out(11, -4), "run": out(0, -10, "status")},
    [*source("pump"), line((0, -6), (0, -10)), stub(0, -9)],
    "water",
    "utx/86",
  )
  for name, y, title in [
    ("tap-high", 1, "高压侧取样点"),
    ("tap-low", -1, "低压侧取样点"),
    ("tap-water", -1, "水压取样点"),
  ]:
    symbol(
      name,
      title,
      terminals(5) | {"sense": out(0, 5 * y, "sense")},
      [
        line((-5, 0), (5, 0), w=0.5),
        circle(0, 0, 0.86, fill=INK),
        line((0, 0), (0, 5 * y), w=0.26),
        line((-1.1, 3 * y), (1.1, 3 * y), w=0.28),
      ],
      "water",
    )
  symbol(
    "fire-main",
    "消防干管测压",
    terminals(12) | {"sense": out(0, -6, "sense")},
    [
      line((-12, 0), (12, 0), w=0.8),
      circle(0, 0, 1, fill=INK),
      line((0, 0), (0, -6), w=0.3),
      line((-1.2, -4), (1.2, -4), w=0.27),
    ],
    "water",
    "state/60",
  )
  symbol(
    "differential",
    "双引压变送器",
    {"high": inside(0, -6, "sense"), "low": inside(0, 6, "sense"), "signal": out(-6, 0, "signal")},
    [circle(0, 0, 6, w=0.38)],
    "instrument",
    "utx/75",
  )
  symbols["differential"]["face"] = {"function": "PDT", "radius": 6}
  for kind, title in [("PIC", "压力指示控制"), ("TIC", "温度指示控制")]:
    symbol(
      kind,
      title,
      terminals(11, "signal"),
      [rect(-8, -8, 16, 16, w=0.23), circle(0, 0, 7), line((-11, 0), (-7, 0)), line((7, 0), (11, 0))],
      "control",
      "utx/75",
    )
    symbols[kind]["face"] = {"function": kind, "radius": 7}
  symbol(
    "speed-drive",
    "调速信号接口",
    {"in": inside(10, 0, "signal"), "out": out(0, -7, "signal")},
    [rect(-10, -7, 20, 14), text(0, 1.4, "VFD", 3.6)],
    "control",
    "west/23",
  )
  for key, title, kind, direction in [
    ("facility-supply", "设施供水边界", "fws", "out"),
    ("facility-return", "设施回水边界", "fws", "in"),
    ("water-supply", "水源边界", "water", "out"),
  ]:
    symbol(
      key,
      title,
      {direction: port(11 if direction == "out" else -11, 0, kind, direction)},
      [
        line((-11, -4), (7, -4), (11, 0), (7, 4), (-11, 4), (-11, -4)),
        text(-1, 1.1, "FWS" if kind == "fws" else "W", 3),
      ],
      "liquid" if kind == "fws" else "water",
    )
  symbol(
    "facility-valve",
    "设施调节阀",
    terminals(5, "fws") | {"cmd": inside(0, 9.8, "signal")},
    [source("control-valve")[0], *actuator(1)],
    "liquid",
    "sl-70618/41",
  )
  for key, title, kind, pin in [
    ("facility-hx", "换热器设施侧", "fws", inside(0, 7, "heat")),
    ("coolant-hx", "换热器设备侧", "tcs", out(0, -7, "heat")),
  ]:
    symbol(key, title, terminals(10, kind) | {"q": pin}, source("exchanger"), "liquid", "sl-70618/41")
  for key, title, base in [("coolant-pump", "冷却液泵", "inline-pump"), ("coolant-filter", "冷却液过滤器", "filter")]:
    symbol(key, title, terminals(7, "tcs"), source(base), "liquid", "sl-70618/41")
  for key, title, send in [("manifold-s", "供液歧管", True), ("manifold-r", "回液歧管", False)]:
    extra = {"sense": out(0, -7, "sense")} if send else {}
    symbol(
      key,
      title,
      terminals(10, "tcs") | extra,
      [
        rect(-8, -2, 16, 4, w=0.45),
        line((-10, 0), (-8, 0)),
        line((8, 0), (10, 0)),
        *[line((i, 2), (i, 4), (i - 1, 4), (i + 1, 4)) for i in (-5, 0, 5)],
        *([line((0, -2), (0, -7)), circle(0, -2, 0.7, fill=INK)] if send else []),
      ],
      "liquid",
    )
  symbol(
    "cold-plate",
    "冷板换热末端",
    terminals(10, "tcs"),
    [
      rect(-8, -7, 16, 14),
      line((-10, 0), (-6, 0), (-6, -4), (6, -4), (6, -1), (-3, -1), (-3, 3), (6, 3), (6, 0), (10, 0), w=0.39),
    ],
    "liquid",
  )
  symbol(
    "hydrant-end",
    "消火栓支路终点",
    {"in": inside(-9, 0)},
    [rect(-6, -6, 12, 12), line((-9, 0), (-6, 0)), circle(0, 0, 4), text(0, 1.4, "H", 3.8)],
    "water",
  )
  symbol(
    "status-contact",
    "状态触点",
    {"run": inside(0, 6, "status"), "state": out(9, 0, "status")},
    [line((0, 6), (0, 0)), line((5, 0), (9, 0)), line((0, 0), (4, -3), w=0.42), stub(0, 0), stub(5, 0)],
    "control",
  )
  symbol(
    "read-only",
    "只读监视接口",
    {"run": inside(-11, 0, "status"), "signal": inside(11, 0, "signal")},
    [rect(-11, -8, 22, 16), rect(-8, -5.5, 16, 9), line((-3, 6), (3, 6)), text(0, 0.25, "MON", 3)],
    "control",
  )
  for key, title, code, pins in [
    ("detector", "探测输入", "D", {"out": out(7, 0, "alarm")}),
    ("fire-panel", "报警控制器", "FACP", terminals(11, "alarm")),
    ("alarm-limit", "报警信号边界", "I/O", {"in": inside(-11, 0, "alarm")}),
  ]:
    drawing = [circle(0, 0, 7)] if key == "detector" else [rect(-11, -7, 22, 14)]
    symbol(key, title, pins, [*drawing, text(0, 1.2, code, 3.55)], "control")
  symbol(
    "mains",
    "电源进线",
    {"out": out(0, 6, "ac")},
    [line((0, -5), (0, 6)), line((-3, -1), (0, 3), (3, -1)), line((-5, 4), (5, 4), w=0.22)],
    "power",
  )
  symbol(
    "bus-section",
    "受电母线段",
    {"normal": inside(0, -2, "ac"), "out": out(0, 2, "ac"), "reserve": inside(15, 0, "reserve", True)},
    [line((-15, 0), (15, 0), w=1.0), line((0, -2), (0, 2), w=0.5), circle(0, 0, 0.94, fill=INK)],
    "power",
  )
  symbol(
    "reserve-out",
    "备用选择边界",
    {"in": inside(0, -7, "reserve"), "left": out(-12, 0, "reserve"), "right": out(12, 0, "reserve")},
    [
      rect(-12, -7, 24, 14, dash="1,1", w=0.26),
      line((0, -7), (0, -3)),
      stub(0, -3),
      line((-12, 0), (-6, 0)),
      stub(-6, 0),
      line((12, 0), (6, 0)),
      stub(6, 0),
      text(0, 4.9, "待核", 2.7),
    ],
    "power",
  )
  symbol("reserve-gen", "备用发电电源", {"out": out(0, 7, "reserve")}, source("gen"), "power")
