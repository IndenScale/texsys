"""投影机柜服务区的设备包络、引线与管束、替代路径和失电恢复。"""

from texsys.engineering_sheet import BLUE, GOLD, INK, MUTED, PAPER, RED, SOFT, TEAL, Sheet, number, tabulate
from texsys.project import ProjectError

COLORS = {"rack": BLUE, "cdu": TEAL, "ups": GOLD, "tank": "#584f80", "supply": BLUE, "return": RED, "power": GOLD}
KINDS = {"rack": "计算柜", "cdu": "冷量分配", "ups": "供电列", "tank": "混合水箱"}


def provider():
  return project


def n(value, digits=2):
  return number(value, digits) if value is not None else "待判定"


def _plan(spec, report):
  sheet = Sheet("机柜服务区  /  设备定位与管束轴线", "A–01", report,
                "坐标单位 m，尺寸单位 mm    ·    俯视左上为原点    ·    共线段为管束投影，单管净距与施工避让待校")
  items = [v for v in report["geometry"] if v["layer"] in KINDS]
  max_x = max(v["center_mm"][0]+v["size_mm"][0]/2 for v in items)/1000
  max_y = max(v["center_mm"][1]+v["size_mm"][1]/2 for v in items)/1000
  scale = min(1200/max_x, 310/max_y)

  def px(x):
    return 118+x*scale

  def py(y):
    return 159+y*scale

  for x in range(0, int(max_x)+1, 2):
    sheet.rule(px(x), py(0), px(x), py(max_y), SOFT, 0.9)
    sheet.text(px(x), py(0)-16, str(x), 15, MUTED, align="middle")
  for y in range(0, int(max_y)+1):
    sheet.rule(px(0), py(y), px(max_x), py(y), SOFT, 0.9)
    sheet.text(px(0)-18, py(y)+5, str(y), 15, MUTED, align="end")
  rows = []
  for index, item in enumerate(items, start=1):
    target, kind = item["target"], item["layer"]
    x, y, _ = [c/1000 for c in item["center_mm"]]
    w, d, h = item["size_mm"]
    sheet.rect(px(x-w/2000), py(y-d/2000), w*scale/1000, d*scale/1000,
               "#eef3f5", COLORS[kind], 1.8, target=target)
    rows.append((target, (f"{index:02d}", target, KINDS[kind], n(x, 3), n(y, 3), n(w), n(d), n(h),
                          n(spec["racks"][target]["kw"]) if kind == "rack" else "—")))
  for name, route in report["facts"]["routes"].items():
    tag = name.split("/")[0]
    for j, path in enumerate(route["paths"]):
      kind = "power" if "/" in name else ("supply" if j == 0 else "return")
      sheet.poly([(px(x), py(y)) for x, y, _ in path], COLORS[kind], 2.4, target=tag, dashed=kind == "power")
  for i, item in enumerate(items, start=1):
    x, y = [c/1000 for c in item["center_mm"][:2]]
    sheet.circle(px(x), py(y), 13, PAPER, COLORS[item["layer"]], target=item["target"])
    sheet.text(px(x), py(y)+5, f"{i:02d}", 13, INK, align="middle", target=item["target"])
  mx, my = spec["manifold_xy_m"]
  sheet.circle(px(mx), py(my), 5, TEAL, TEAL, target="PLANT")
  sheet.text(px(mx)+10, py(my)+30, "分集水节点", 16, TEAL, target="PLANT")
  for i, (kind, label, z) in enumerate((("supply", "供液", spec["header_z_m"]),
                                      ("return", "回液", spec["header_z_m"]+spec["tap_offset_m"]),
                                      ("power", "引线", spec["riser_z_m"]))):
    x = 835+i*180
    sheet.rule(x, 445, x+43, 445, COLORS[kind], 3, dashed=kind == "power")
    sheet.text(x+53, 451, f"{label} +{n(z)} m", 15, MUTED)
  sheet.table(95, 520, [80, 210, 174, 120, 120, 128, 128, 128, 155],
              ["编号", "设备位号", "类型", "X", "Y", "宽", "深", "高", "IT / kW"], rows, step=40)
  return sheet.output()


def _electric(spec, design, report):
  sheet = Sheet("双列供电  /  低压馈线单线图", "E–01", report,
                "备选供电路径分别列示，同一时刻仅一列承担全负载    ·    线缆为每相等长并联数，保护选型和短路配合待核")
  scenarios = report["facts"]["scenarios"]
  for idx, rail in enumerate(spec["rails"]):
    left = 56 + 685*idx
    chosen = [s for s in scenarios.values() if s["condition"]["rail"] == rail]
    sheet.rect(left, 133, 638, 421, PAPER, SOFT)
    sheet.text(left+27, 177, rail, 23, GOLD, target=rail, weight=650)
    sheet.text(left+610, 175, f"{spec['voltage_v']} V    ·    {spec['ups_kva']} kVA", align="end", target=rail)
    sheet.rect(left+31, 211, 143, 56, "#f7f2e9", GOLD, target="PLANT")
    sheet.text(left+102, 246, f"{design['battery']} 储能", 17, GOLD, align="middle", target="PLANT")
    sheet.rule(left+174, 239, left+253, 239, INK, 2, arrow=True)
    sheet.rect(left+255, 211, 129, 56, "#f7f2e9", GOLD, target=rail)
    sheet.text(left+319, 246, "UPS", 18, INK, align="middle", target=rail)
    sheet.rule(left+319, 267, left+319, 310, INK, 2, target=rail)
    sheet.rule(left+64, 310, left+582, 310, GOLD, 5, target=rail)
    for j, tag in enumerate([*spec["racks"], "PLANT"]):
      x = left+111+j*208
      if tag == "PLANT":
        line = "泵、控制与风机"
        value = n(spec["cdu_kw"]+spec["control_kw"]+spec["fans_kw"]) + " kW"
        caption = "辅机"
      else:
        feed = design["racks"][tag]["feeds"].get(rail)
        line = "路径缺失" if feed is None else f"{feed['section']} × {feed['parallel']}"
        length = report["facts"]["routes"].get(f"{tag}/{rail}", {}).get("length_m")
        value = n(length, 3) + " m" if length else "待接线"
        caption = tag
      sheet.circle(x, 310, 4.5, GOLD, GOLD, target=tag)
      if line != "路径缺失":
        sheet.rule(x, 311, x, 371, INK, 2, arrow=True, target=tag)
      sheet.rect(x-83, 374, 166, 48, "#eff4f7", BLUE, target=tag)
      sheet.text(x, 405, caption, 16, BLUE, align="middle", weight=600, target=tag)
      sheet.text(x, 459, line, 16, RED if line == "路径缺失" else INK, align="middle", target=tag)
      sheet.text(x, 487, value, 16, MUTED, align="middle", target=tag)
    sheet.text(left+26, 530, "校验工况   " + "  /  ".join(s["condition"]["id"] for s in chosen), 16, MUTED)
  rows = []
  for tag, state in scenarios.items():
    rail = state["condition"]["rail"]
    power = list(state["power"].values())
    rows.append((rail, (tag, rail, n(state.get("rail_kva")), n(state.get("battery_kwh"), 4),
                        *(n(p["amperes"]) if p else "未供电" for p in power), n(state.get("losses_kw"), 5))))
  sheet.table(56, 600, [125, 155, 184, 214, 213, 213, 221],
              ["工况", "运行列", "容量 / kVA", "储能 / kWh", "柜 01 单路 / A", "柜 02 单路 / A", "馈线损耗 / kW"], rows, step=43)
  sheet.text(56, 852, "各柜电流对应单根相导体。可用储能按运行列计，充电及上级电源未展开。", 16, MUTED)
  return sheet.output()


def _hydraulic(spec, design, report):
  sheet = Sheet("二次供液  /  配流与最不利环路", "M–01", report,
                "PG25 固定流量筛查    ·    双线分别为供液与回液    ·    单台 CDU 运行，另一台隔离，实际介质扬程曲线待核")
  routes = report["facts"]["routes"]
  for center, tags, source in ((222, spec["cdus"], True), (1218, list(spec["racks"]), False)):
    for idx, tag in enumerate(tags):
      yy = 238+idx*192
      sheet.rect(center-144, yy-66, 288, 132, "#f3f7f8", TEAL if source else INK, 2, target=tag)
      sheet.text(center, yy-24, tag, 21, TEAL if source else INK, align="middle", weight=650, target=tag)
      pipe = design["header"] if source else design["racks"][tag]["pipe"]
      sheet.text(center, yy+9, f"{pipe}    /    {routes[tag]['pairs']} 对", 17, INK, align="middle", target=tag)
      sheet.text(center, yy+42, f"单对往返 {n(routes[tag]['length_m'], 3)} m", 16, MUTED, align="middle", target=tag)
      if source:
        sheet.rule(366, yy-21, 637, yy-21, BLUE, 3, arrow=True, target=tag)
        sheet.poly([(800, yy+21), (366, yy+21)], RED, 3, arrow=True, target=tag)
      else:
        sheet.rule(637, yy-21, 1074, yy-21, BLUE, 3, arrow=True, target=tag)
        sheet.rule(1074, yy+21, 800, yy+21, RED, 3, arrow=True, target=tag)
      for x, y, color in ((637, yy-21, BLUE), (800, yy+21, RED)):
        sheet.circle(x, y, 5, color, color, target="PLANT")
  for x, color, label in ((637, BLUE, "供液"), (800, RED, "回液")):
    sheet.rule(x, 180, x, 484, color, 4, target="PLANT")
    sheet.text(x, 154, label, 19, color, align="middle", weight=600, target="PLANT")
  rows = []
  for case, state in report["facts"]["scenarios"].items():
    for tag, details in state["water"].items():
      data = details or {}
      rows.append((tag, [case, state["condition"]["cdu"], tag, n(state["flow_lpm"][tag]),
                         n(data.get("branch", {}).get("lpm")), n(data.get("total_kpa")), n(state.get("curve_kpa"))]))
  sheet.table(55, 530, [128, 180, 202, 220, 184, 194, 212],
              ["工况", "运行 CDU", "负载", "总流量 / L/min", "偏流支路 / L/min", "需求 / kPa", "图读 / kPa"], rows, step=36)
  return sheet.output()


def _thermal(spec, report):
  scenarios = report["facts"]["scenarios"]
  sheet = Sheet("冷源重启  /  混合出口温度", "T–01", report,
                "曲线来自理想混合储热模型    ·    运行条件不成立时留空    ·    预测容差由任务给定，现场传感器与控制回路待校")
  rows, lines = [], []
  for idx, (tag, state) in enumerate(scenarios.items()):
    case = state["condition"]
    curve = state.get("transient", {})
    color = [BLUE, GOLD, TEAL, RED][idx]
    if curve:
      lines.append((curve["series"], color))
    rows.append(("PLANT", (tag, case["bridge_s"], case["restart_s"], case["ramp_s"],
                           n(curve.get("peak_c"), 4), n(curve.get("peak_s")), n(curve.get("final_c"), 4))))
    x = 240 + 255*idx
    sheet.rule(x, 151, x+46, 151, color, 3)
    sheet.text(x+57, 157, tag + ("" if curve else "  待判定"), 17)
  high, low = spec["max_supply_c"], min(s["condition"]["start_c"] for s in scenarios.values()) - 0.5
  high = max([high, *(v[1] for line, _ in lines for v in line)])+0.5
  def tx(x):
    return 131+1180*x/spec["window_s"]
  def ty(y):
    return 547-333*(y-low)/(high-low)
  for t in range(0, int(spec["window_s"])+1, 60):
    sheet.rule(tx(t), 214, tx(t), 547, SOFT)
    sheet.text(tx(t), 576, str(t), 15, MUTED, align="middle")
  for c in range(int(low)+1, int(high)+1, max(1, round((high-low)/7))):
    sheet.rule(131, ty(c), 1311, ty(c), SOFT)
    sheet.text(106, ty(c)+5, c, 16, MUTED, align="end")
  sheet.text(68, 204, "°C", 17, MUTED)
  sheet.text(1349, 576, "s", 17, MUTED)
  for line, color in lines:
    sheet.poly([(tx(r[0]),ty(r[1])) for r in line], color, 2.7, target="PLANT")
  limit = spec["max_supply_c"]
  sheet.rule(131, ty(limit), 1311, ty(limit), RED, 1.5, dashed=True, target="PLANT")
  sheet.text(1325, ty(limit)+6, f"{limit}°C", 16, RED)
  if not lines:
    sheet.rect(320, 333, 810, 63, PAPER, "none")
    sheet.text(725, 372, "运行前提未通过，温度曲线待算。", 21, GOLD, align="middle")
  sheet.table(65, 624, [130, 176, 187, 183, 214, 194, 217],
              ["工况", "跨越 / s", "重启延时 / s", "爬坡 / s", "峰值 / °C", "峰时 / s", "末温 / °C"], rows, step=41)
  return sheet.output()


def project(contract, design, report):
  spec = contract["requirements"]
  if len(spec["racks"]) != 2 or len(spec["rails"]) != 2 or len(spec["cdus"]) != 2 or len(spec["cases"]) != 4:
    raise ProjectError("Drawing profile requires the two-rack four-case service unit.")
  segments, temperatures = [], []
  for target, data in report["facts"]["routes"].items():
    for index, path in enumerate(data["paths"]):
      role = "feed" if "feeds" in data else "supply" if index == 0 else "return"
      count = data.get("feeds", data.get("pairs"))
      for segment, (a, b) in enumerate(zip(path, path[1:])):
        segments.append((target, role, segment, *a, *b, count))
  for tag, state in report["facts"]["scenarios"].items():
    temperatures.extend((tag, *point) for point in state.get("transient", {}).get("series", []))
  return {
    "A-01.svg": _plan(spec, report), "E-01.svg": _electric(spec, design, report),
    "M-01.svg": _hydraulic(spec, design, report), "T-01.svg": _thermal(spec, report),
    "routes.csv": tabulate(("path", "service", "leg", "x1_m", "y1_m", "z1_m", "x2_m", "y2_m", "z2_m", "circuits"),
                           segments),
    "thermal.csv": tabulate(("case", "time_s", "supply_c", "incoming_kj", "removed_kj"), temperatures),
    "commissioning.md": f"""# 机柜服务区核算与调试记录要求

## 设备与安装

1. 按 [定位图](A-01.svg) 对照位号、标高与水箱落位，复测地面承载、支座、吊点、运输和检修净距。冻结后的 [引线与管束轴线](routes.csv) 以米计，按平行回路数展开工程量。
2. 在施工详图中拆开共线管束，补齐支吊架、异径转换、阀件、排气排液、测点和防漏联锁，回填实际长度与局部阻力。现场检验应遵循经审批的专项方案。
3. 依据 [低压单线图](E-01.svg) 按柜、列、回路复核端点。记录敷设、并联均流、保护整定、接地、母线互锁与储能带载试验的专业签核。
4. 依据 [配流图](M-01.svg) 记录各柜总流量、偏流支路、介质浓度、滤网状态、压差及运行泵组合。逐次试验保留仪表量程、校准信息与原始时间戳。
5. 在获准的隔离试验条件下，逐一核查 {", ".join(report["facts"]["scenarios"])} 的掉电、备用路径和冷源升载记录。同步比对 [温度图](T-01.svg) 和 [能量积分](thermal.csv) 中的最大值、发生时间及窗口末温。失去循环、房间冷却或辅助供电时，本组温度预测失效。

## 复核计算链

- 由轴线各直段总长、单位长度电阻与端接电阻计算热态等效电阻。按平衡三相、恒功率、高压支路根解受端线电压。并联单路电流为视在功率除以并联数、受端线电压和根号三。各列分别承担全部机柜和辅机。
- 体积流量由液侧热量除以密度、比热和 {spec['delta_k']} K 温差得到。两支路时按给定较大份额验算，达西沿程和局部损失加往返快接、末端及配平阻力后，与机外压差图读值比较。过渡流和图外流量保留待判定。
- 整体电输入与房间显热、液侧热量守恒。跨越能量按保护母线输入功率乘失电时长换算为 kWh。冷源在跨越和重启延时后线性爬坡，积分净热量除以有效热容得到混合出口温升。
- 不确定度分别为图读 ±{spec['chart_uncertainty_kpa']} kPa、温度 ±{spec['temperature_tolerance_k']} K。区间跨限则待判定。需用供应商保证曲线、换热端差和现场数据重新标定。
""",
  }
