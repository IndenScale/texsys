"""从同一键位、板件、网络和观测表生成装配投影、机加工坐标、导通网络及固件片段。"""

from texsys.engineering_sheet import BLUE, GOLD, INK, MUTED, PAPER, RED, SOFT, TEAL, Sheet, as_json, number, tabulate
from texsys.project import ProjectError


def provider():
  return project


def _plate(spec, report):
  data = report["facts"]["keys"]
  plate = report["facts"]["plate"]
  t = spec["tolerance"]
  w, h = plate["size_mm"]
  cx, cy = plate["center_mm"]
  scale = min(670/w, 535/h)
  sheet = Sheet("定位板  /  轮廓、开孔与基准", "K–01", report,
                "尺寸单位 mm    ·    坐标原点为壳体左上角，X 向右，Y 向下    ·    尺寸以标注和坐标表为准")
  left, top = 492 - w*scale/2, 442-h*scale/2
  right, bottom = left + w*scale, top + h*scale
  sheet.rect(left, top, w*scale, h*scale, "#edf3f5", INK, 2, target="PLATE")
  sheet.dimension(left, right, top-30, number(w), target="PLATE")
  sheet.dimension(top, bottom, left-26, number(h), vertical=True, target="PLATE")
  rows = []
  for x, y, r in plate["mounts"]:
    px, py = 492 + (x-cx)*scale, 442 + (y-cy)*scale
    sheet.circle(px, py, r*scale, target="PLATE")
    sheet.rule(px-18, py, px+18, py, MUTED, 0.9)
    sheet.rule(px, py-18, px, py+18, MUTED, 0.9)
  for key, item in data.items():
    x, y, cut = item["x"], item["y"], item["cut"]
    px, py, d = 492 + (x-cx)*scale, 442 + (y-cy)*scale, cut*scale
    sheet.rect(px-d/2, py-d/2, d, d, PAPER, TEAL, 2, target=key)
    sheet.rule(px-d/2-7, py, px+d/2+7, py, SOFT, dashed=True)
    sheet.rule(px, py-d/2-7, px, py+d/2+7, SOFT, dashed=True)
    sheet.text(px, py-8, key, 20, TEAL, weight=600, align="middle", target=key)
    sheet.text(px, py+22, "□ " + number(cut), 16, INK, align="middle", target=key)
    rows.append((key, (key, number(x), number(y), number(cut))))
  sheet.text(904, 150, "开口坐标", 22, weight=600)
  sheet.table(904, 180, [92, 115, 115, 138], ["键位", "X", "Y", "开口边长"], rows, step=35)
  table_y = 180+(len(rows)+1)*35+47
  sheet.text(904, table_y, f"{plate['material']}  /  板厚 {number(plate['thickness_mm'])} ± {t['sheet_mm']} mm", 20,
             target="PLATE", weight=600)
  for i, line in enumerate((
    f"开口边长 ± {t['cut_mm']}，中心各方向 ± {t['center_mm']}",
    f"相邻开口、孔边与外缘最小余料 {t['web_mm']}",
    f"净面积 {number(plate['area_mm2'])} mm²，板重 {number(report['metrics']['plate_mass_g'])} g",
  )):
    sheet.text(904, table_y+40+i*33, line, 17, MUTED)
  sheet.text(112, 784, "安装孔中心", 19, weight=600, target="PLATE")
  sheet.text(112, 821, "     ".join(f"({number(x)}, {number(y)})  Ø{number(2*r)}" for x, y, r in plate["mounts"]), 16)
  worst = min(report["facts"]["assembly"]["holes"], key=lambda p: p["pcb_mm"])
  sheet.text(904, 781, f"贯穿孔 {worst['id']} 至 PCB 最小净边 {number(worst['pcb_mm'])} mm", 16,
             RED if worst["pcb_mm"] < spec["assembly"]["pcb_min_web_mm"] else INK, target="PCB")
  sheet.text(904, 819, "内角须经实切通规与卡扣试配确认。", 16, GOLD)
  return sheet.output()


def _matrix(report):
  scan = report["facts"]["scan"]
  rows, cols = scan["rows"], scan["cols"]
  if len(rows) > 4 or len(cols) > 5:
    raise ProjectError("Matrix exceeds the supported sheet size.")
  sheet = Sheet("矩阵扫描  /  接点、二极管与逻辑映射", "K–02", report,
                "闭合接点按电流方向导通    ·    横线为行，竖线为列，实心点为连接    ·    只表示信号网络")
  step_x, step_y = 791 / len(cols), 450 / len(rows)
  xs = {tag: 157 + idx*step_x for idx, tag in enumerate(cols)}
  ys = {tag: 231 + (idx+0.5)*step_y for idx, tag in enumerate(rows)}
  for j, (pin, x) in enumerate(xs.items()):
    sheet.text(x, 157, f"C{j}   {pin}", 18, BLUE, align="middle", weight=600, target="MCU")
    sheet.rule(x, 182, x, 677, BLUE, 2, target="MCU")
  for i, (pin, y) in enumerate(ys.items()):
    sheet.text(55, y+6, pin, 17, TEAL, weight=600, target="MCU")
    sheet.text(55, y-18, f"R{i}", 14, MUTED)
    sheet.rule(107, y, 927, y, TEAL, 2, target="MCU")
  paths = []
  failed = {r["target"] for r in report["checks"] if r["rule"] in ("K-READ", "K-GHOST") and r["status"] == "fail"}
  for net in scan["nets"]:
    tag, pair = net["target"], net["address"]
    x, y = xs[net["col"]], ys[net["row"]]
    p, q = x+94, y-89
    color = RED if tag in failed else INK
    sheet.circle(x, q, 4, BLUE, BLUE, target=tag)
    sheet.rule(x, q, x+23, q, color, 2, target=tag)
    sheet.rule(x+23, q, x+65, q-15, color, 2.3, target=tag)
    for dx in (23, 69):
      sheet.circle(x+dx, q, 3, PAPER, color, target=tag)
    sheet.poly([(x+69, q), (p, q), (p, y-53)], color, 2, target=tag)
    sheet.rule(p, y-29, p, y, color, 2, target=tag)
    side = net["diode"]
    if side == "wire":
      sheet.rule(p, y-53, p, y-29, color, 2, target=tag)
    elif side != "open":
      a, b = (y-53, y-29) if side == "col-row" else (y-29, y-53)
      sheet.poly([(p-12, a), (p+12, a), (p, b), (p-12, a)], color, 2, target=tag)
      sheet.rule(p-13, b, p+13, b, color, 2.5, target=tag)
    sheet.circle(p, y, 4, TEAL, TEAL, target=tag)
    sheet.text(x+24, y-38, tag, 18, color, weight=600, target=tag)
    paths.append((tag, (tag, f"{pair[0]}, {pair[1]}", net["code"], side)))
  sheet.text(965, 150, "逻辑映射", 21, weight=600)
  sheet.table(965, 176, [66, 70, 149, 125], ["键位", "行列", "动作", "接线"], paths, step=36, size=16)
  sheet.text(965, 620, "驱动顺序", 18, weight=600, target="MCU")
  output = rows if scan["direction"] == "col-row" else cols
  sheet.text(965, 655, "  →  ".join(output), 17, TEAL, target="MCU")
  sheet.rule(55, 716, 1380, 716, SOFT)
  sheet.text(55, 758, f"逐键延后消抖 {scan['debounce_ms']} ms    ·    稳定等待 {scan['settle_us']} µs"
             f"    ·    帧周期 {scan['period_us']} µs    ·    稳定接点至轮询机会 ≤ {number(scan['delay_ms'])} ms", 19,
             target="MCU")
  if scan["ghosts"]:
    text = "    ".join(" + ".join(v) + "  →  " + k for k, v in list(scan["ghosts"].items())[:3])
    sheet.text(55, 816, "旁路见证    " + text, 18, RED)
  else:
    sheet.text(55, 816, "在已声明的理想接点与高阻未选输出下，未检出旁路。", 18, TEAL)
  return sheet.output()


def _assembly(spec, report):
  sheet = Sheet("装配剖面  /  结构分层与力程", "K–03", report,
                "左图为分层包络，竖向间隔已拉开    ·    右图按轴体采样插值    ·    单键刚性安装响应来自离线计算")
  rows = report["geometry"]
  sample = min((c for c in report["checks"] if c["rule"] == "K-STRIKE"), key=lambda c: c["value"])
  key = sample["target"]
  part = report["facts"]["keys"][key]
  sheet.text(65, 149, "01    键位 " + key, 21, weight=600, target=key)
  for i, (layer, color, label) in enumerate([
    ("cap", "#d6e9ee", "键帽"), ("switch", "#d5e8df", "轴体"),
    ("plate", "#e1e3ec", "定位板"), ("pcb", "#c9e1d9", "PCB"), ("base", "#dfe5ea", "底壳"),
  ]):
    item = next(s for s in rows if s["layer"] == layer and (s["target"] == key or layer not in ("cap", "switch")))
    y = 220+i*130
    target = item["target"]
    w, _, h = item["size_mm"]
    scale = min(12, 410/w)
    half_w = w * scale / 2
    half_h = min(40, h*scale/2)
    sheet.rect(292-half_w, y-half_h, 2*half_w, 2*half_h, color, INK, 1.5, target=target, radius=2)
    if layer == "plate":
      cut = part["cut"] * scale
      sheet.rect(292-cut/2, y-half_h-2, cut, 2*half_h+4, PAPER, "none", target=target)
    sheet.rule(292+half_w, y, 530, y, MUTED, 1, target=target)
    sheet.text(545, y-4, label, 18, weight=600, target=target)
    sheet.text(545, y+21, f"高 {number(h)} mm", 15, MUTED, target=target)
  sheet.rule(292, 167, 292, 790, MUTED, 1, dashed=True)
  sheet.text(750, 149, "02    轴体力程   /   N", 21, weight=600, target=key)
  spring = part["spring"]
  max_f = max(r["down_N"] for r in spring)*1.2
  def px(z):
    return 800 + z * 515 / part["travel_mm"]
  def py(force):
    return 485 - force * 255 / max_f
  for v in (0, 0.2, 0.4, 0.6):
    sheet.rule(800, py(v), 1318, py(v), SOFT)
    sheet.text(783, py(v)+5, number(v), 16, MUTED, align="end")
  for name, label, color, x in (("down_N", "下压", TEAL, 800), ("up_N", "回程", BLUE, 940)):
    sheet.poly([(px(s["z_mm"]), py(s[name])) for s in spring], color, 3, target=key)
    sheet.rule(x, 201, x+36, 201, color, 3)
    sheet.text(x+48, 207, label, 16)
  for z in [0, part["make_mm"], part["travel_mm"]]:
    sheet.rule(px(z), 240, px(z), 485, MUTED, 1, dashed=True)
    sheet.text(px(z), 515, number(z) + " mm", 16, MUTED, align="middle")
  sheet.text(750, 584, "03    角点复核", 21, weight=600)
  status_color = TEAL if sample["status"] == "pass" else RED
  sheet.text(750, 647, f"{number(sample['value'], 5)} mm", 34, status_color, weight=650, target=key)
  sheet.text(750, 685, f"2.5 N 脉冲下最小角点净距，限值 ≥ {sample['limit']} mm", 17)
  witness = sample["detail"]["witness"]
  sheet.text(750, 730, f"样本 {witness['condition']}    ·    局部落点 {witness['target'].split('/')[-1]}", 17, MUTED)
  sheet.text(750, 778, f"触发前弹簧功 {number(part['work_mj'], 4)} mJ    ·    偏按余量 {number(part['bottom_mm'])} mm", 17)
  space = report["facts"]["assembly"]["base_clearance_mm"]
  sheet.text(750, 824, f"壳底最坏净距 {number(space)} mm    ·    含热插拔座",
             17, RED if space < spec["assembly"]["min_floor_clearance_mm"] else TEAL, target="CASE")
  return sheet.output()


def project(contract, design, report):
  spec = contract["requirements"]
  scan = report["facts"]["scan"]
  frame = scan["direction"]
  transitions, layout, mapping = [], [], []
  for net in scan["nets"]:
    key = net["target"]
    row, col = net["row"], net["col"]
    side = net["diode"]
    inside = "SW_" + key
    anode, cathode = {"col-row": (inside, row), "row-col": (row, inside)}.get(side, (None, None))
    transitions.append([key, col, inside, side, anode, cathode, row, net["code"]])
    x, y = design["keys"][key]["xy_mm"]
    layout.append({"matrix": net["address"], "x": x, "y": y, "key": key, "keycode": net["code"]})
    mapping.append([key, x, y, design["keys"][key]["cut_mm"], spec["tolerance"]["cut_mm"]])
  records = {
    "K-01.svg": _plate(spec, report), "K-02.svg": _matrix(report), "K-03.svg": _assembly(spec, report),
    "cutouts.csv": tabulate(["key", "center_x_mm", "center_y_mm", "square_mm", "allowance_mm"], mapping),
    "contacts.csv": tabulate(["key", "column", "switch_net", "element", "anode", "cathode", "row", "action"], transitions),
    "firmware-map.json": as_json({
      "format": "texsys.keyboard-map/1", "input": report["input_digest"], "controller": spec["controller"],
      "qmk_fragment": {"matrix_pins": {"rows": scan["rows"], "cols": scan["cols"]},
                       "diode_direction": "COL2ROW" if frame == "col-row" else "ROW2COL",
                       "debounce": scan["debounce_ms"], "debounce_type": "sym_defer_pk"},
      "settling_requirement_us": scan["settle_us"], "centers_mm": layout,
    }),
  }
  records["assembly.md"] = f"""# 键盘试装与检验

1. 对照 [定位板图](K-01.svg) 和 [坐标表](cutouts.csv)，从同一基准检验板厚、孔距、开口尺寸和最窄余料。记录加工内角，实切样片做卡扣通止与试装。
2. 先在断电板上比对 [逐键网络](contacts.csv)、[扫描映射](K-02.svg) 与 KiCad 原理图及实际布线。从列端经接点到中间网，二极管阳极和阴极按表接到中间网或行端。记录开短路、极性及焊点缺陷。
3. 核对 PCB 支撑、绝缘及控制器固定后再试装定位板、{len(scan['nets'])} 个轴体和对应键帽。按 [装配分层](K-03.svg) 检查导向、键帽边缘与壳体。记录逐键触发与回程曲线。
4. [固件参数片段](firmware-map.json) 采用 QMK 方向名和逐键延后消抖。完成板级端口配置、编译后，在逻辑分析仪上核对行列时序和 USB 报文。对比闭合组合和实际事件，记录错误键、漏键和重复事件。
5. 更换键帽或轴体后，按件号、质量、行程和刚度重新匹配响应表。复测中心、两个偏心落点、弹跳及释放，保留波形和环境条件。缺少实测时保持产品待判定。

## 计算链

- 开口边长分别减、加加工偏差，对照轴体最小嵌入和最大卡合尺寸。净体积由外轮廓扣除开口及安装孔再乘板厚得到。
- 横向间隙扣除两侧加工偏移、晃动与键帽外廓公差。静态偏心按力矩除以角刚度求偏转。触发前功按下压力程梯形积分。
- 动态响应表按开关、键帽、导向和壳体角度的联合摘要查询。角点高度与中心行程分开判断。波形、实切孔与样机测试需要分别存档。
- 帧周期为固定开销加逐输出稳定及读取时长。最终接触至轮询机会包括最多一帧等待、按整帧向上取整的消抖、USB 周期及抖动，当前为 {number(scan['delay_ms'])} ms。

查询 [QMK 矩阵参数](https://docs.qmk.fm/reference_info_json) 和 [消抖策略](https://docs.qmk.fm/feature_debounce_type) 可复核固件名词。控制器原理图、布线、固件镜像与批量工艺仍需板级开发。
"""
  return records
