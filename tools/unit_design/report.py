"""从同一计算结果和 IFC 身份投影材料、测点、技术复核和待取证项。"""

from csv import writer
from math import fsum, isclose


def schedules(root, data, cat, ids):
  lay, assembly = data["layout"], data["assembly"]
  mapped = {}
  rows = []

  def add(key, group, desc, q=1, unit="件", state="试配", parent="", modeled=True):
    guid = ""
    if modeled:
      guid = ids[key]
      if key in mapped:
        raise ValueError("重复 IFC 计量 " + key)
      mapped[key] = guid
    rows.append([key, group, desc, q, unit, state, parent, guid])

  rack = cat["rack"]
  for key, obj in lay["objects"].items():
    role = obj["role"]
    name = {"rack": "计算机柜", "cdu": "液冷分配", "ups": "不间断电源", "column": "结构柱", "base": "分载底座"}[role]
    add(key, name, obj["model"], state="既有障碍，排除采购" if role == "column" else "试配")
    if role == "rack":
      for item, label in (
        ("compute", "计算托盘"),
        ("nvlink", "交换托盘"),
        ("tor", "管理交换机"),
        ("shelves", "电源架"),
      ):
        add(
          key + "/" + item,
          label,
          rack["cto"].get(item, "110 kW"),
          rack["contents"][item],
          state="柜内构成，不重复采购",
          parent=key,
          modeled=False,
        )
      add(key + "/whips", "引线套件", rack["whips"]["code"], 1, "套", "一套八条，接线待核", key, False)
  for k, p in assembly["pieces"].items():
    section = p["hydraulic_section"]
    outside = section["outside_m"] * 1000
    wall = (outside - section["inside_m"] * 1000) / 2
    add(
      k,
      "净直管",
      f"{p['material']}  Φ{outside:g} × {wall:g} mm",
      round(p["length_m"], 6),
      "m",
      "未计管件扣量与余量",
      p["edge"],
    )
  for k, v in assembly["fittings"].items():
    add(k, "弯头" if v["type"] == "BEND" else "三通", "口径及异径形式待选", state="连接节点")
  for k, v in assembly["valves"].items():
    add(
      k,
      "调节阀" if v["type"] == "REGULATING" else "隔离阀",
      f"轴长占位 {1000 * v['face_to_face_m']:.0f} mm",
      parent=v["edge"],
    )
    if lay["pipes"][v["edge"]]["role"] == "rack":
      add(k + "/QD", "快接配对", cat["coupler"]["half"]["candidate"], 1, "对", "候选半体，配对未核", v["edge"], False)
  for k, v in assembly["hardware"].items():
    group = {"plate": "横担", "anchor": "锚固件", "rod": "吊杆"}[v["role"]]
    add(k, group, " × ".join(f"{s * 1000:.1f}" for s in v["size"]) + " mm", state="外包络，未定型", parent=v["support"])
  if mapped != ids or len(set(ids.values())) != len(ids):
    raise ValueError("材料行与 IFC 位号不同步")
  if not isclose(fsum(r[3] for r in rows if r[1] == "净直管"), assembly["net_m"], abs_tol=1e-5):
    raise ArithmeticError("材料表净管长不符")

  def save(name, header, records):
    with (root / name).open("w", encoding="utf-8-sig", newline="") as stream:
      out = writer(stream, lineterminator="\n")
      out.writerow(header)
      out.writerows(records)

  save("materials.csv", ["位号", "类别", "型号或占位", "数量", "单位", "计量范围", "父项", "IFC GlobalId"], rows)
  save(
    "points.csv",
    ["测点", "对象", "物理量", "供回", "邻接阀", "阀门 GlobalId", "状态"],
    [
      [k, v["asset"], v["quantity"], v["leg"], v["reference"], ids[v["reference"]], v["state"]]
      for k, v in assembly["points"].items()
    ],
  )
  save(
    "feeds.csv",
    ["回路", "列", "柜", "路径", "试算长度 m", "每相电阻 Ω", "单列电流 A", "接收线电压 V", "线损 kW"],
    [
      [
        key,
        c["rail"],
        c["rack"],
        " → ".join(c["path"]),
        round(c["length_m"], 4),
        round(c["phase_r_ohm"], 7),
        *[r.get(val) for val in ("current_a", "end_v", "copper_kw")],
      ]
      for key, c in data["electric"]["circuits"].items()
      for r in [data["trials"]["catalog"]["power"][c["rail"]]["circuits"].get(key, {})]
    ],
  )
  return {
    "materials": len(rows),
    "mapped": len(ids),
    "instruments": len(assembly["points"]),
    "feeders": len(data["electric"]["circuits"]),
  }


def number(value):
  return "待核" if value is None else f"{value:.3f}"


def calculation(data, prior, cfg, cat, docs, change, ifc, status, digest):
  lay, assembly = data["layout"], data["assembly"]
  w = cfg["water"]
  e = cfg["electric"]
  fluid = data["fluid"]
  out = [
    "# S2-Hall 双柜改造条件计算书",
    "",
    f"**设计态研究 · 综合判定 {status} · 禁止签发**　输入摘要 `{digest}`。",
    "",
    f"原案按 135 → 180 kW/柜复算仍失败。保留原 800 VDC 馈线的 {prior['allocation']['unallocated_kw']} kW 待分配余额，"
    "不拿它给新方案供电。两柜均以 180 kW 交流输入计热，原功率边界与新边界的换算待证。",
    "",
    f"下表按 {e['nominal_v']} V、{e['frequency_hz']} Hz 的两条假设电源列各自带全排。"
    "两台 CDU 轮流独立运行。单列和单机工况只检验容量约束。供电 2N、冷却 N+1 及共同故障域仍待确认。",
    "",
    "## 供电、显热与排热平衡",
    "",
    "三相恒功率负载按高电压根解末端线电压。逐支路以 3I²R 计损。UPS 效率按正常模式有功负载率线性插值。"
    f"另设 {w['air_chilled_supply_c']} °C 冷水机组，假设 COP 为 {w['air_chiller_cop']}。迭代至压缩机耗电差小于 10⁻⁹ kW。",
    "",
    "| 液侧 / 列 | 线损 kW | UPS 输出 kVA | 相电流 A | UPS 输入 kW | 房间 kW | 排热设备 kW | 最终向外 kW | 残差 kW |",
    "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
  ]
  for trial in data["trials"].values():
    rack = next(iter(trial["racks"].values()))
    ratio = rack["liquid_kw"] / rack["kw"]
    for key, p in trial["power"].items():
      q = trial["heat"][key]
      values = [p.get(n) for n in ("wire_loss_kw", "kva", "phase_a", "input_kw")] + [
        q.get(n) for n in ("room_kw", "plant_kw", "site_to_air_kw", "residual_kw")
      ]
      out.append(f"| {ratio:.0%} / {key} | " + " | ".join(map(number, values)) + " |")
  out += [
    "",
    f"室外干球试算 {w['ambient_dry_c']} °C。最终排热含室外风机 {w['fan_kw']} kW。"
    "备用列和停机设备耗电暂按零。室内计机柜风侧、控制、送风、线损和 UPS 损耗，CDU 和一次泵电耗计入水侧。"
    "室外极端工况、除湿与停机自耗仍缺证据。",
    "",
    "## 二次侧配流与失效边界",
    "",
    f"PG25 按 {fluid['density_kg_m3']} kg/m³、{fluid['cp_kj_kg_k']} kJ/(kg·K) 计算。"
    "逐柜体积流量为 60 000 Q/(ρ cₚ ΔT)，单位为 L/min。管阻按 Darcy–Weisbach 计算，湍流使用 Haaland 近似。"
    f"假设柜内每路在 {w['rack_reference_lpm']} L/min 时压降 {w['rack_reference_kpa']} kPa，按流量平方缩放。"
    f"定压 {w['trial_head_kpa']} kPa，留调节余量 {w['trim_kpa']} kPa。柜外快接按供回各一对，Cv 仅作比重修正。",
    "",
    "| 分热口径 | 活动 CDU | 柜流量 L/min | 总流量 L/min | 图读 kPa | 最小余量 kPa | 换热需求 kW | 逆流最低 UA kW/K |",
    "|---|---|---:|---:|---:|---:|---:|---:|",
  ]
  for name, trial in data["trials"].items():
    q = trial["heat"]["A"]
    for key, h in trial["hydraulic"].items():
      minimum = min((v.get("margin_kpa") for v in h["lanes"].values() if "margin_kpa" in v), default=None)
      values = [
        next(iter(trial["racks"].values()))["flow_lpm"],
        h["total_lpm"],
        h["filtered_curve_kpa"],
        minimum if h["status"] == "pass" else None,
        q.get("cdu_duty_kw"),
        q.get("minimum_ua_kw_k"),
      ]
      out.append(
        f"| {'厂家名义' if name == 'catalog' else '原案比例'} | {key} | " + " | ".join(map(number, values)) + " |"
      )
  t = data["trials"]["catalog"]
  item = next(iter(t["racks"].values()))
  out += [
    "",
    f"每柜 {item['gpu_count']} 个 GPU 以单封装 {item['package_w']} W 施加压力工况，合计 {item['gpu_stress_kw']:.1f} kW。"
    f"尚有 {item['unassigned_liquid_kw']:.1f} kW 液侧热量未分解到具体冷板。柜级守恒无法给出结温上限。",
    "",
    "### 独立挑战工况",
    "",
    f"快接样本以 {cat['coupler']['performance']['reference_lpm']} L/min 为筛选边界。超过时停止估算压降。"
    "下表采用厂家名义分热。隔离时只有受影响的机柜改单组供回，另一柜保持设计分配。",
    "",
    "| 工况 | 最大支路 L/min | 余量 kPa | 判定 | 首个限制 |",
    "|---|---:|---:|---|---|",
  ]
  for key, c in t["challenges"].items():
    reasons = c["failures"] + c["missing"]
    out.append(
      f"| {key} | {c['peak_lpm']:.3f} | {number(c['minimum_margin_kpa'])} | {c['status']} | {reasons[0] if reasons else '—'} |"
    )
  if t["pressure_brackets"]:
    lowest = min(v["last_pass"] for v in t["pressure_brackets"].values())
    out += [
      "",
      f"在两柜同向偏流的二分试算中，最不利重载占比约 {lowest:.2%}。这仅是给定阻力模型的压差边界，实际分配未知。",
    ]
  out += [
    "",
    "## 安装与材料复核",
    "",
    f"管道中心线 {assembly['gross_m']:.3f} m，净管 {assembly['net_m']:.3f} m，净管含液 {assembly['net_wet_kg']:.2f} kg。"
    f"{assembly['allowance']} IFC 回读 {ifc['status']}，核对 {ifc['geometry_checked']} 个实体和 {ifc['connections_checked']} 对端口。",
    "",
    "| 位号 | 已知质量小计 kg | 试算总质量 kg | 原底面 kPa | 计底座 kPa | 均布余量 kPa |",
    "|---|---:|---:|---:|---:|---:|",
  ]
  for key, f in lay["floor"].items():
    out.append(
      f"| {key} | "
      + " | ".join(
        number(f[k]) for k in ("known_subtotal_kg", "mass_kg", "unspread_kpa", "assumed_uniform_kpa", "margin_kpa")
      )
      + " |"
    )
  out += [
    "",
    f"主管 {len(lay['supports'])} 组支点，单杆最大估算反力 {max(v['reaction_per_rod_n'] for v in lay['supports'].values()):.1f} N。{lay['limits']}",
    "",
    f"移出路径按柜前直出、先拆落管试算。布置冲突和移出失败项为 {lay['failures'] + assembly['failures']}。",
    "",
    "## 重算与证据缺口",
    "",
    f"支管外径由 {change['from']:g} 改为 {change['to']:g} mm，指定工况由 {change['before']} 变为 {change['after']}。{change['scope']}",
    "",
  ]
  for key, v in data["interfaces"].items():
    out.append(f"- **{key} · {v['owner']}**　{v['required']}")
  out += [
    "",
    "## 资料索引",
    "",
    "下列状态只核对原件摘要。字段与页码见 [sources.json](sources.json)，无厂商确认签名。",
    "",
  ]
  for k, v in docs["documents"].items():
    out.append(f"- [{k} · {v['revision']}]({v['url']})　{v['status']}")
  return "\n".join(out) + "\n"
