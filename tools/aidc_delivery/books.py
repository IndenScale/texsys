"""按专业生成可查回原始记录的计算底稿及矢量图册索引。"""

from html import escape
from math import isclose


def chapters(m, s, programme, selection, cae):
  pages = []
  review = m["review"]["disciplines"]

  def page(subject, title, sheet, sources, comments, rows):
    pending = review[subject]["open_items"]
    if sheet == "generator-yard-containment":
      pending = [m["generator-yard"]["professional_hold_points"][-1], *pending]
    elif sheet == "generator-yard-adequacy":
      pending = [*m["generator-yard"]["professional_hold_points"], *pending]
    elif sheet in ("fws-network", "fws-transient-curves"):
      pending = ["核实在役罐混合效率、断电期间泵组与风侧的供能、冷源切换实测和逐柜入口温度。", *pending]
    elif sheet == "power-one-line-a":
      pending = ["核实母线温升、谐波修正、保护配合与单列供电时的末端实测电压。", *pending]
    pages.append(dict(title=title, discipline=review[subject]["name"], sheet=sheet, references=sources.split(),
                      boundary=comments, calculations=rows, pending=pending))

  site = m["site"]
  x, y, u, v = site["boundary_m"]
  ground = m["site-grading"]["earthwork"]
  storm = m["site-storm-study"]["cases"]["design"]
  det = storm["detention"]
  page("site", "竖向设计与调蓄", "site-storm", "site site-grading site-storm-study",
       "采用合成地形和设计雨型，未计下游倒灌。土方为几何方，未折算松实系数。", [
    ("宗地投影面积", f"({u:g} − {x:g}) × ({v:g} − {y:g})", (u-x)*(v-y), "m²"),
    ("土方差额", f"填方 {ground['fill_m3']:.2f} − 挖方 {ground['cut_m3']:.2f}", ground["fill_m3"]-ground["cut_m3"], "m³"),
    ("调蓄余量", f"池容 {det['capacity_m3']:.2f} − 峰值 {det['peak_volume_m3']:.2f}", det["capacity_m3"]-det["peak_volume_m3"], "m³"),
    ("质量平衡残差", "初蓄量 + 入流量 − 出流量 − 末蓄量", abs(det["mass_balance_residual_m3"]), "m³")])
  arch = m["architecture"]
  lo, hi = arch["hall"]["minimum_m"], arch["hall"]["maximum_m"]
  exits = m["exit-access-study"]
  door, hardware = min(exits["hardware"].items(), key=lambda t: t[1]["open_width_m"])
  access = [p for paths in exits["paths"].values() for p in paths.values()]
  page("architecture", "空间、出口与场外衔接", "architecture-l01", "architecture exit-access-study",
       "主机房面积按定位包络计算。标高差未扣除支吊架和管线，不能据此认定净高达标。", [
    ("主机房包络面积", f"方向跨度 {hi[0]-lo[0]:g} × {hi[1]-lo[1]:g}", (hi[0]-lo[0])*(hi[1]-lo[1]), "m²"),
    ("竖向包络", f"上边界 {hi[2]:g} − 下边界 {lo[2]:g}", hi[2]-lo[2], "m"),
    ("最小开启净宽", f"逐门扣门扇与五金，控制门 {door}", hardware["open_width_m"], "m"),
    ("最长已建模路径", "取室内、坡道与室外路径全长最大值", max(p["total_distance_m"] for p in access), "m")])
  eq = m["structure-gravity"]["equilibrium"]["service"]
  roof = m["roof-actions"]
  page("structure", "竖向传力与基础", "structure-section-b", "structure-gravity roof-actions equipment-foundations lateral-study",
       "重力平衡按正常使用组合。侧向支撑另见工况表，未将设备基础混入主楼反力。", [
    ("屋面恒载强度", f"{roof['dead_weight_kn']:.2f} kN ÷ {roof['gross_area_m2']:.2f} m²", roof["dead_weight_kn"]/roof["gross_area_m2"], "kPa"),
    ("柱反力合计", "逐柱求和，与屋盖、钢构和桅杆重力核对", eq["column_reactions_kn"], "kN"),
    ("平衡残差", "ΣR − 屋盖 − 钢构 − 桅杆", eq["column_reactions_kn"]-eq["roof_kn"]-eq["steel_kn"]-eq["lightning_masts_kn"], "kN"),
    ("设备基础混凝土", "各设备基座毛体积求和，垫层另计", selection["foundation_concrete_m3"], "m³")])
  pods = m["pod-layout"]["pods"]
  rack_count = sum(r["family"] == "liquid-cooled-rack" for r in selection["assets"].values())
  it = sum(r["design_it_kw"] for k, r in m["layout"]["objects"].items() if k in pods)
  temps = [r["inlet_c"] for pod in m["air-study"]["cases"]["normal"]["pods"].values() for r in pod["racks"].values()]
  aisles = [r["aisle"]["maximum_m"][1]-r["aisle"]["minimum_m"][1] for r in pods.values()]
  excluded = sum(r["upright"] == "excluded" and r["family"] == "liquid-cooled-rack"
                 for r in selection["replacement"].values())
  scale = s["design-basis"]["scale"]
  if (rack_count != len(temps) or rack_count != scale["rack_count"] or len(pods) != scale["container_count"]
      or not isclose(it, scale["it_load_kw"]) or not isclose(it, rack_count * scale["rack_load_kw"])):
    raise ValueError("机柜数量、热工模型及设计任务书失配")
  page("it", "机柜装配与负荷分解", "pod-plan", "layout pod-layout air-study bom fws-network-study",
       "按实际机柜与方舱核对台数，风侧仅列 IT 剩余热量。活动地板以样板件定位，不按满铺计量。", [
    ("IT 设计负荷", f"{len(pods)} 舱，{rack_count} 柜 × {scale['rack_load_kw']:g} kW", it, "kW"),
    ("风侧 IT 余热", "IT 负荷 − 液侧冷量", it-cae["parameters"]["load_kw"], "kW"),
    ("最高柜前进风", f"正常工况遍历 {len(temps)} 台机柜", max(temps), "°C"),
    ("最窄舱内通道", "逐舱计算两侧设备包络之间的净距", min(aisles), "m"),
    ("更换受限机柜", "整柜直立时，全部登记舱门均有尺寸不足", excluded, "台")])
  fire = m["fire-egress"]
  protection = m["fire-systems-study"]
  page("fire", "疏散与消防联动", "fire-egress", "fire-egress fire-systems-study exit-access-study",
       "按可用路线复算，人数和行走条件为方案假设。火灾烟气、灭火剂输送及实际动作时间另行验证。", [
    ("路径检查", "逐舱到可用建筑出口", fire["checked_routes"], "条"),
    ("最近出口最不利距离", "各舱选最近出口，再取最大值", fire["nearest_exit_max_m"], "m"),
    ("设计距离余量", "项目行走限值 − 最不利距离", arch["egress"]["design_travel_limit_m"]-fire["nearest_exit_max_m"], "m"),
    ("联动工况", f"报警环路 {len(protection['loops'])} 条，联动逻辑工况合计", len(protection["cause_effect"]["cases"]), "项")])
  power = m["power-study"]["trains"]
  a = max(power.values(), key=lambda t: t["input_kw"])
  drops = [v["critical_path_drop_pct"] for case in m["power-installation"]["cases"].values()
           for run in case["busways"].values() for v in run["terminals"].values()]
  page("electrical", "单路供电与母线压降", "power-one-line-a", "power-study power-installation facility-power-study",
       "取单列供电。电池为等效额定能量，未计老化和放电截止。瞬态另用可用比例。功率比不可直接作为年度 PUE。", [
    ("关键负荷", "IT + 存活侧 CDU 与空调", a["critical_kw"], "kW"),
    ("UPS 有功余量", f"{a['rated_ups_kva']:g} kVA × {s['electrical-study']['power_factor']:g} − 关键负荷", a["duty"]["ups"]["available"]-a["critical_kw"], "kW"),
    ("理想电池续航", f"{a['battery_kwh']:g} kWh × 60 ÷ {a['critical_kw']:g} kW", a["battery_kwh"]*60/a["critical_kw"], "min"),
    ("路径最大压降", f"遍历 {len(drops)} 条单路供电末端路径", max(drops), "%"),
    ("设施功率比", "单路设施输入 ÷ IT 设计负荷", a["input_kw"]/it, "倍")])
  yard = m["generator-yard"]
  worst = min(yard["power_and_fuel_cases"].values(), key=lambda t: t["active_margin_kw"])
  p = cae["parameters"]
  page("electrical", "备用机组与现场降额", "generator-yard-adequacy", "generator-yard fuel-study",
       yard["reference"]["model"]+" 为备选场坪机组。原 SDL 方舱和本候选分开审查，机型、油耗、转换额定电流与外形不可混用。", [
    ("全场需求", "设施工况与燃油设计预算取大", worst["demand_kw"], "kW"),
    ("参考净出力", f"毛功率 {p['nameplate_kw']:g} × (1 − {p['engine_derate']:.2%}) − 风机 {p['radiator_kw']:g}", p["nameplate_kw"]*(1-p["engine_derate"])-p["radiator_kw"], "kW"),
    ("候选有功余量", f"在役 {worst['running']}，净出力减需求", worst["active_margin_kw"], "kW"),
    ("降额后余量", f"现场折减 {p['stress_derate']:.2%} 后重算", worst["sensitivity_margin_kw"], "kW"),
    ("现场储油续航", "净可用量 ÷ 额定耗油量", worst["endurance_h"], "h")])
  options = {t["id"]: t for t in cae["options"]["trials"]}
  alt, joint = options["standby"], options["joint"]
  page("electrical", "机组定额、储油与蓄冷比选", "generator-yard-adequacy", "transient generator-yard",
       f"图示原场坪。{alt['model']} 仅适用于变化负荷。双机按单列三台、一台退出试算。"
       "增设设备尚未布置，现场并机、供油、循环与增容条件待核。", [
    ("替代机组负载率", "恒定需求含风机 ÷ 未降额毛功率", 100*alt["steady_fraction"], "%"),
    ("平均出力余量", f"毛功率 × {alt['max_average_fraction']:.0%} − 恒定需求含风机", alt["average_margin_kw"], "kW"),
    ("双机额定备油", f"单台额定燃耗 × 2 × {joint['required_h']:g} h", joint["required_fuel_l"], "L"),
    ("增罐名义水量", f"{joint['buffer']} × {joint['extra_online_buffers']}，不计盘管", joint["extra_nominal_m3"], "m³"),
    ("联合试算峰温", f"失电 {joint['blackout_s']:g} s，降额 {joint['derate']:.1%}，条件试算", joint["peak_c"], "°C")])
  event = yard["rain_cases"][joint["storm"]]
  minutes = m["site-storm-study"]["cases"][joint["storm"]]["duration_min"]
  threshold = m["fuel-system"]["family_assumptions"]["containment"]["minimum_remaining_storage_m3"]
  basin = options["joint_basin"]
  page("fire", "增储与降雨联合收容能力", "generator-yard-containment", "generator-yard fuel-system transient",
       "按原汇水面积、最大单列事故液和同规格日用箱计算。未加新管存液、不可抽油量或扩场所增雨水。"
       "负余量足以否决原池沿用，正余量仍需重做收容设计。", [
    ("原池有效容积", "池内净长 × 净宽 × 工作深度", event["capacity_m3"], "m³"),
    ("原池剩余", f"扣除原事故液、留存液及 {minutes:g} 分钟降雨", event["remaining_m3"], "m³"),
    ("新增事故液下限", f"新增净油 {joint['added_usable_l']:g} L 加一只日用箱毛容量", joint["min_extra_spill_m3"], "m³"),
    ("沿用余量上限", f"原池剩余 − 新增事故液下限 − 项目保留量 {threshold:g}", joint["upper_containment_margin_m3"], "m³"),
    ("扩容余量上限", f"沿用余量上限 + {basin['added_containment_m3']:g} m³ 假定净增量", basin["upper_containment_margin_m3"], "m³")])
  tel = m["telecom-study"]
  key, path = min(tel["cables"].items(), key=lambda t: t[1]["remaining_db"])
  switch = min(tel["switching"].values(), key=lambda r: r["usable_uplinks_gbps"]-r["uplink_demand_gbps"])
  page("telecom", "双路光纤与汇聚容量", "telecom-a", "telecom-study telecom",
       "最不利链路按原选型预算计算，替换光模块另见候选比较。实际端接、相邻路由与主机兼容性待现场验证。", [
    ("控制链路长度", f"{key}，含舱内预算", path["basis_length_m"], "m"),
    ("所需光预算", "光纤 + 连接器 + 熔接 + 储备", path["required_db"], "dB"),
    ("最小余量", f"{path['available_db']:g} − 所需光预算", path["remaining_db"], "dB"),
    ("单平面容量余量", f"{switch['usable_uplinks_gbps']:g} − {switch['uplink_demand_gbps']:g}", switch["usable_uplinks_gbps"]-switch["uplink_demand_gbps"], "Gb/s")])
  state = m["fws-network-study"]["cases"]["normal"]
  thermal = m["fws-transient"]["scenarios"]
  peaks = [(row["peak_c"], name, k) for name, scene in thermal.items() for k, row in scene["terminals"].items()]
  peak, scenario, pod = max(peaks)
  page("mechanical", "设施水与舱内热平衡", "fws-network", "fws-network-study fws-transient tcs-study air-study cw-study",
       "沿已布置管段求稳态分配和定流量切换。以下末端峰温为单冷源退出管网解，与全站停电的集总水温区分。", [
    ("液侧冷负荷", f"Σ 端口热流，温差 {state['fluid']['delta_t_k']:g} K", p["load_kw"], "kW"),
    ("设施水总流量", "Q ÷ (ρ × cp × ΔT) × 1000", p["flow_l_s"], "L/s"),
    ("压缩机输入", f"液侧冷量 ÷ COP {p['cop']:g}", p["load_kw"]/p["cop"], "kW"),
    ("末端最高供水温度", f"{scenario} · {pod}", peak, "°C"),
    ("余热与附加显热", "逐舱求和，含室内附加热源", sum(v["sensible_load_kw"] for v in m["air-study"]["cases"]["normal"]["pods"].values()), "kW")])
  wet = m["wet-utility-study"]
  water = wet["cases"]["normal"]
  evaporated = sum(u["evaporation_m3_h"] for u in water["towers"].values())
  drift = sum(u["drift_m3_h"] for u in water["towers"].values())
  page("plumbing", "冷却补水与排污", "wet-plan", "wet-utility-study wet-utilities cw-study",
       "按正常湿工况。补水储备只覆盖已计入的冷却塔，未含生活、消防、冲洗和水质波动。", [
    ("补水", f"蒸发 {evaporated:.3f} + 飘水 {drift:.3f} + 排污 {water['blowdown_m3_h']:.3f}", water["makeup_m3_h"], "m³/h"),
    ("水量残差", "补水 − 蒸发 − 飘水 − 排污", abs(water["makeup_m3_h"]-evaporated-drift-water["blowdown_m3_h"]), "m³/h"),
    ("水箱保障", f"{wet['tank_usable_volume_m3']:.3f} m³ ÷ 正常补水量", wet["tank_usable_volume_m3"]/water["makeup_m3_h"], "h"),
    ("恢复补满", "供水恢复后按可用入口余量补水", water["refill_hours"], "h")])
  case = cae["cases"]["transfer"]
  page("mechanical", "全站切换与蓄热边界", "fws-transient-curves", "transient fws-thermal-parameters generator-yard",
       cae["settings"]["assumed_flow_basis"]+" 配图为单冷源切换参照，停电计算曲线见交互页。", [
    ("有效热容", f"管道与在线罐热容 × {cae['settings']['effective_water_fraction']:.0%}", case["effective_kj_k"], "kJ/K"),
    ("无冷量温升速率", "60 × 液侧发热 ÷ 有效热容", 60*p["load_kw"]/case["effective_kj_k"], "K/min"),
    ("切换混合水峰温", "C dT/dt = Q负荷 − Q可用", case["peak_c"], "°C"),
    ("长延迟混合水峰温", f"失电 {cae['cases']['delay']['blackout_s']:g} s，限值 {p['limit_c']:g} °C", cae["cases"]["delay"]["peak_c"], "°C"),
    ("峰温误差", "粗细步长差与解析参照差取大", case["error_k"], "K")])
  lift = max(programme["lifts"].values(), key=lambda r: r["hook_kg"])
  page("ifc-exchange", "施工组织与模型交接", "coordination", "construction installation ifc-validation",
       programme["limits"], [
    ("计划工期", "按依赖及同班组可用日期顺排", programme["duration_days"], "天"),
    ("工期余量", "目标工期 − 计划工期", programme["deadline_margin_days"], "天"),
    ("最大吊重", f"{lift['object']}，名义质量 + 索具", lift["hook_kg"], "kg"),
    ("假设吊重余量", "假定站位限值 − 最大吊重", lift["margin_kg"], "kg"),
    ("施工时序图元", "综合 USD 逐图元检查工序和安装日期", programme["installation"]["primitives"], "个"),
    ("回读实体", "IFC 形体、包络及管道容积复查", m["ifc-validation"]["geometry_checked"], "个")])
  return pages


def render_book(pages, sheets, files, stamp):
  out = ["""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>智算中心设计复核 · 专业计算书</title>
<style>
@page{size:A4 landscape;margin:0}
*{box-sizing:border-box}body{margin:0;background:#cfd7db;color:#112f42;font:10pt/1.6 "PingFang SC","Microsoft Yahei",sans-serif}
article{margin:6mm auto;width:297mm;min-height:210mm;padding:12mm 15mm;background:white;display:flex;flex-direction:column;
break-after:page}article:last-of-type{break-after:auto}
header,footer{display:flex;justify-content:space-between;align-items:center;font-size:9pt;font-weight:600}
header{border-top:3px solid #184056;padding-top:3mm}footer{border-top:1px solid #bacbd1;padding-top:3mm;margin-top:auto}
main{display:grid;grid-template-columns:1.2fr 1fr;gap:7mm;margin:4mm 0}
h1{font-size:23pt;line-height:1.25;letter-spacing:.02em;margin:7mm 0 1.5mm}
h2{font-size:11pt;color:#036d71;margin:0 0 1.6mm}
table{border-collapse:collapse;width:100%;font-size:9pt}
th,td{text-align:left;padding:2.5mm 1.4mm;border-bottom:1px solid #cad9de}th{background:#e9f3f2}
td:nth-child(3){font-weight:700;text-align:right;font-variant-numeric:tabular-nums;color:#036d71;white-space:nowrap}
td:last-child{white-space:nowrap}td:first-child{min-width:27mm}
p{margin:1.7mm 0;max-width:155mm}img{width:100%;height:81mm;display:block;object-fit:contain}
a{color:#046d71;text-decoration:none}aside,small{color:#4b6777;font-size:8.5pt}
section{background:#f3f6f7;padding:3mm 4mm;margin-bottom:4mm}
@media print{body{background:white;print-color-adjust:exact}article{margin:0}}
</style>"""]
  for i, page in enumerate(pages, 1):
    sheet = sheets[page["sheet"]]
    titles = ("校核量", "取值与算法", "计算值", "单位")
    head = "".join(f"<th>{h}</th>" for h in titles)
    rows = []
    for key, method, value, unit in page["calculations"]:
      formatted = f"{value:.3g}" if 0 < abs(value) < .001 else f"{value:,.3f}".rstrip("0").rstrip(".")
      rows.append(f"<tr><td>{escape(key)}</td><td>{escape(method)}</td><td>{formatted}</td><td>{unit}</td></tr>")
    refs = "　".join(f'<a href="{escape(files[k])}">{escape(k)}</a>' for k in page["references"])
    out.append(f"""<article>
<header><span>TEXSYS　 /　 AIDC　　跨专业工程复核</span><span>{escape(page['discipline'])}　 ·　 方案阶段</span></header>
<h1>{escape(page['title'])}</h1>
<aside>合成场地　 /　 项目条件与设备额定值待复核　 /　 计算按原精度执行，表中数值取舍仅供阅读</aside>
<main><div><table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>
<p>{escape(page["boundary"])}</p></div>
<div><a href="{sheet['file']}"><img src="{sheet['file']}" alt="{escape(sheet['title'])}"></a>
<small>{escape(sheet['drawing_number'])}　{escape(sheet['title'])}　·　缩略图不可量取</small></div></main>
<section><h2>专业复核事项</h2><div>{escape(page['pending'][0])}</div>
<small>计算来源　{refs}　<a href="build/review/aidc-discipline-review.json">完整待核清单</a></small></section>
<footer><span>{escape(stamp)}　·　复核与签字待办</span><span>{i:02d}　 /　 {len(pages):02d}</span></footer>
</article>""")
  # Chrome resolves relative links against a temporary staging folder when it prints.
  # Keep the evidence labels on paper and the working relative links in the offline HTML.
  return "".join(out) + """<script>
const anchors=[...document.querySelectorAll("a[href]")].map(a=>[a,a.getAttribute("href")]);
window.addEventListener("beforeprint",()=>anchors.forEach(([a])=>a.removeAttribute("href")));
window.addEventListener("afterprint",()=>anchors.forEach(([a,href])=>a.setAttribute("href",href)));
</script></html>"""


def render_atlas(sheets):
  figures = "".join(f'<figure><img loading="eager" src="{escape(s["file"])}" alt="{escape(s["title"])}"></figure>'
                    for s in sheets.values())
  return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>智算中心 · A3 方案图册</title>
<style>@page{size:A3 landscape;margin:0}*{margin:0;padding:0}body{background:#d2dbdf}
figure{background:white;width:min(100%,420mm);aspect-ratio:420/297;margin:6mm auto;break-after:page}
figure:last-child{break-after:auto}img{display:block;width:100%;height:100%;object-fit:contain}
@media print{figure{width:420mm;height:297mm;margin:0}body{background:white}}</style>""" + figures + "</html>"

