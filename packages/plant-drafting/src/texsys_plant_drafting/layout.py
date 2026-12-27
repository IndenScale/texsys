"""Orthogonal sheet projections. Only identity, media, branch connectivity and presentation
preferences enter placement. Renderers never choose a path, device, orientation or table value.
"""

from collections import defaultdict
from itertools import pairwise

from .catalog import INK, FINE, DARK, ACCENT, MEDIA, CATALOG, line, rect
from .scene import Page, MID, advance, bounds, overlaps, spanbox
from .pagination import _ordered_runs
from .graph import check_book, Network, require, PROCESS, related_tags, tag_of


def distribute(lo, hi, count):
  return [lo + (hi - lo) * (i + 0.5) / count for i in range(count)]


def elbow(a, b, horizontal):
  x, y = a
  u, v = b
  if abs(x - u) < 0.0001 or abs(y - v) < 0.0001:
    return [a, b]
  if horizontal:
    return [a, ((x + u) / 2, y), ((x + u) / 2, v), b]
  return [a, (x, (y + v) / 2), (u, (y + v) / 2), b]


def property_text(p, tag):
  return p.net.objects[tag].get("detail", "")


def process(p):
  n = p.net
  s = p.s
  runs = _ordered_runs(p.net, p.edits)
  detail = n.profile in {"PID", "WATER", "FIRE"}
  k = len(runs)
  require(k <= 5, "PAPER.CLASH", p.sid, "split at the headers, maximum five rows per A3 sheet")
  ticks = distribute(45, 200, k)
  left, right = 34, 390
  top, base = ticks[0], ticks[-1]
  p.layer = "HEADER"
  headers = dict(zip(n.headers, (left, right), strict=True))
  for h, x in headers.items():
    obj = n.objects[h]
    p.group = h
    p.label(x, 39, h + "   " + obj["name"], 3.35, c=ACCENT, owner=h, limit=36, field="name")
    p.segment(x, top - 5, x, base + 5, 0.8, DARK)
    for y in (top - 5, base + 5):
      p.segment(x - 2, y, x + 2, y, 0.45, DARK)
  p.group = ""
  streams = s["streams"]
  table = [["流股", "介质", "正向起点", "正向终点", "支路及边界", "流量  m3/h", "扬程  m", "温度  °C", "依据与状态"]]
  if n.profile == "PID":
    table[0][7] = "仪表位号"
  for r, y in zip(runs, ticks, strict=True):
    a, b = r[0], r[-1]
    direction = 1 if headers[a] < headers[b] else -1
    m = n.links[a, r[1]]
    st = streams[r[1]]
    pieces = r[1:-1]
    widths = []
    for t in pieces:
      g = CATALOG[n.kinds[t]]
      widths.append(max(16 + 2 * g["ports"]["out"]["x"], 23, advance(t) * 3.2 + 5))
    # Share free space, never compress symbols or silently drop a label.
    gap = (right - left - 22 - sum(widths)) / len(pieces)
    require(gap >= -4, "PAPER.CLASH", p.sid, "too many devices for one run")
    x = headers[a] + 11 * direction
    for tag, width in zip(pieces, widths, strict=True):
      cx = x + direction * (width + gap) / 2
      x += direction * (width + gap)
      cx, cy = p.pin(tag, cx, y)
      item = p.add(tag, cx, cy, direction)
      label_y = max(cy + 10.4, item["box"][3] + 4.1)
      p.label_at(tag, cx, label_y, tag, 3.25, DARK, limit=width + gap - 1)
      title = n.objects[tag]["name"]
      p.label_at(tag, cx, label_y + 4.8, title, 2.75, FINE, limit=width + gap - 2, field="name")
      if not detail and property_text(p, tag):
        value = n.objects[tag].get("process", property_text(p, tag))
        p.label_at(
          tag,
          cx,
          item["box"][1] - 4,
          value,
          3.1,
          MEDIA[m][1],
          limit=width + gap - 3,
          field="process" if "process" in n.objects[tag] else "detail",
        )
      if tag in s.get("cross", {}):
        p.reference(
          p.label_at(tag, cx, item["box"][1] - 2.8, "→ " + s["cross"][tag], 2.7, ACCENT), s["cross"][tag], tag
        )
    end_medium = n.links[r[-2], b]
    p.junction(headers[a], y, m)
    p.junction(headers[b], y, end_medium)
    for u, v in pairwise(r):
      start = (headers[u], y) if u == a else p.endpoint(u, "out")
      end = (headers[v], y) if v == b else p.endpoint(v, "in")
      require(
        direction * (end[0] - start[0]) > 2, "LAYOUT.PIN", u + ">" + v, "pin inverts flow or leaves no inlet clearance"
      )
      tap = [t for lhs, rhs, t in s.get("taps", []) if (u, v) == (lhs, rhs)]
      pts = elbow(start, end, True)
      medium = n.links[u, v]
      p.connect(
        u,
        v,
        medium,
        pts,
        arrow=not tap and (u == a or v == b or abs(start[0] - end[0]) >= 22),
        reverse=(st.get("flow") or 0) < 0,
      )
      if not detail and s.get("line_marks") and not tap:
        spans = [(i, j) for i, j in pairwise(p.connections[-1]["points"]) if i[1] == j[1]]
        l0, l1 = max(spans, key=lambda pair: abs(pair[0][0] - pair[1][0]))
        if abs(l1[0] - l0[0]) > 42:
          label = st["id"] + "   /   " + medium
          p.label((l0[0] + l1[0]) / 2, l0[1] + 6, label, 2.85, c=MEDIA[medium][1], layer="TAG")
      if tap:
        require(len(tap) == 1, "PID.TAP", p.sid, "one takeoff per segment")
        pts = p.connections[-1]["points"]
        spans = [(lhs, h) for lhs, h in pairwise(pts) if lhs[1] == h[1]]
        lhs, h = max(spans, key=lambda pair: abs(pair[0][0] - pair[1][0]))
        tx = (lhs[0] + h[0]) / 2
        t = tap[0]
        cy = lhs[1] - 15
        p.add(t, tx, cy)
        p.junction(tx, lhs[1], medium)
        p.connect(u + ":" + v, t, "SENSE", [(tx, lhs[1]), p.endpoint(t, "tap")], False, "tap", ("tap", "tap"))
        p.label_at(t, tx + 7.8, cy + 1, t, 2.65, FINE, align="start")
        if t in s.get("cross", {}):
          ref = s["cross"][t]
          p.reference(p.label_at(t, tx + 7.8, cy - 3.4, "→ " + ref, 2.55, ACCENT, align="start"), ref, t)
    p.label(23.8, y + 1, st["id"], 2.9, c=MEDIA[m][1], limit=14)
    end_label = end_medium if direction == 1 else m
    p.label(399.5, y + 1, end_label, 2.8, c=MEDIA[end_label][1], limit=16)
    flow = st.get("flow")
    media_text = MEDIA[m][0] if m == end_medium else m + " / " + end_medium
    reading = st.get("temperature", "待核")
    if n.profile == "PID":
      reading = "  ".join(t for x, z, t in s["taps"] if (x, z) in set(pairwise(r))) or "—"
    table.append(
      [
        st["id"],
        media_text,
        a,
        b,
        st.get("title", n.objects[r[1]]["name"]),
        "待核" if flow is None else f"{flow:.2f}",
        fmt(st["head"]) if "head" in st else "—",
        reading,
        st.get("note", "假设"),
      ]
    )
  # Optional separators are lower priority than a takeoff, value or symbol.
  occupied = [n["box"] for n in p.nodes] + [bounds(t) for t in p.items if t["op"] == "text"]
  occupied.extend(spanbox(a, b) for r in p.connections for a, b in pairwise(r["points"]))
  for lhs, r in pairwise(ticks):
    y = (lhs + r) / 2
    if not any(overlaps((44, y - 1.2, 380, y + 1.2), box) for box in occupied):
      p.put(line((44, y), (380, y), w=0.13, c=MID, dash="1,1.5"), "ZONE")
  p.layer = "DEVICE"
  p.note(210, s["caption"])
  widths = [25, 37, 27, 27, 58, 40, 32, 74, 75] if n.profile == "PID" else [25, 37, 29, 29, 75, 42, 38, 39, 81]
  p.table(214, [38 / len(table)] * len(table), widths, table)


def switched_inlet(p, row):
  net = p.net
  tag = net.incoming[0]
  x = 68
  p.add(tag, x, 82)
  p.label_at(tag, x + 14, 83, tag + "   " + net.objects[tag]["name"], 2.95, INK, 58, "start", field="name")
  p.label_at(
    tag, x + 14, 88, p.s["transfer"].get("interlock") or "切换条件待核", 2.65, FINE, 58, "start", field="interlock"
  )
  for path, cx, port in zip(net.transfer, [30, 106], ["in_a", "in_b"], strict=True):
    src = path[0]
    p.label(cx - 9, 38, src + "   " + net.objects[src]["name"], 3.1, "start", INK, owner=src, limit=50, field="name")
    if net.kinds[src] == "gen":
      p.add(src, cx, 48)
      start = p.endpoint(src, "out")
      cy = 65
    else:
      start = (cx, 42)
      cy = 56
    if len(path) == 3:
      q = path[1]
      p.add(q, cx, cy)
      p.label_at(q, cx + 8, cy + 1, q + "   " + net.objects[q]["name"], 2.8, INK, 33, "start", field="name")
      p.connect(src, q, "AC", [start, p.endpoint(q, "in")], False)
      start = p.endpoint(q, "out")
    end = p.endpoint(tag, port)
    require(end[1] - start[1] > 1, "SLD.TRANSFER", src, "split incomer details upstream")
    p.connect(path[-2], tag, "AC", elbow(start, end, False), False, ports=("out", port))
  p.connect(tag, net.bus, "AC", [p.endpoint(tag, "out"), (x, row)], False)
  p.junction(x, row, "AC")


def electrical(p):
  n = p.net
  s = p.s
  objs = n.objects
  bus = n.bus
  runs = _ordered_runs(p.net, p.edits)
  k = len(runs)
  require(1 <= k <= 7, "PAPER.CLASH", p.sid, "one to seven feeders per bus section")
  p.layer = "HEADER"
  row = 94 if n.transfer else 86
  left = 81
  right = 409
  xs = distribute(left, right, k)
  pitch = (right - left) / k
  p.group = bus
  p.segment(31, row, xs[-1] + 15, row, 1.22, DARK)
  p.group = ""
  if not n.transfer:
    p.label(
      21,
      39,
      n.incoming[0] + "   " + objs[n.incoming[0]]["name"],
      3.25,
      "start",
      INK,
      owner=n.incoming[0],
      limit=75,
      field="name",
    )
  p.label(403, 42, objs[bus]["name"] + "    /    " + bus, 4.1, "end", DARK, owner=bus, limit=138, field="name")
  p.label(403, 51, property_text(p, bus), 3.6, "end", FINE, owner=bus, limit=143, field="detail")
  p.label(403, 64, s["caption"], 3.05, "end", FINE, limit=253)
  p.label(403, 74, s.get("subnote", "母线分支按回路号排列，电流为本工况值。"), 2.8, "end", ACCENT, limit=254)
  if n.transfer:
    switched_inlet(p, row)
  else:
    x = 43
    inc = n.incoming
    if n.kinds[inc[0]] == "gen":
      p.add(inc[0], x, 48)
      start = p.endpoint(inc[0], "out")
    else:
      start = (x, 42)
    for i, tag in enumerate(inc[1:-1]):
      # Recompute along the original riser, independent of iteration order.
      cy = distribute(55 if n.kinds[inc[0]] == "gen" else 42, row, len(inc) - 2)[i]
      p.add(tag, x, cy)
      p.label_at(tag, x + 11, cy + 1.1, tag + "   " + objs[tag]["name"], 3.1, align="start", limit=76, field="name")
      p.connect(inc[i], tag, "AC", [start, p.endpoint(tag, "in")], False)
      start = p.endpoint(tag, "out")
    p.connect(inc[-2], bus, "AC", [start, (x, row)], False)
    p.junction(x, row, "AC")
  p.layer = "DEVICE"
  # Keep the table and every outgoing circuit in the same column.
  table = [
    ["回路编号"],
    ["用途 / 末端"],
    ["有功  kW"],
    ["电流  A"],
    ["线路限值  A"],
    ["载流率  %"],
    ["线损  W"],
    ["保护整定"],
    ["导线规格"],
  ]
  for run, cx in zip(runs, xs, strict=True):
    branch = s["feeders"][run[1]]
    here = (cx, row)
    p.junction(*here, "AC")
    p.label(cx + 3.8, row + 6, branch["id"], 3, "start", ACCENT)
    devices = run[1:]
    require(len(devices) <= 4, "PAPER.CLASH", run[1], "split long feeder detail onto another drawing")
    ys = [171] if len(devices) == 1 else [row + 17 + i * (154 - row) / (len(devices) - 1) for i in range(len(devices))]
    for j, (tag, y) in enumerate(zip(devices, ys, strict=True)):
      u, v = p.pin(tag, cx, y)
      p.add(tag, u, v)
      dest = p.endpoint(tag, "in")
      require(dest[1] - here[1] > 1, "LAYOUT.PIN", tag, "feeder order reversed")
      p.connect(run[j], tag, "AC", elbow(here, dest, False), False)
      if tag != devices[-1]:
        here = p.endpoint(tag, "out")
        offset = max(11, p.nodes[-1]["box"][2] - u + 3)
        p.label_at(tag, u + offset, v - 0.7, tag, 3.05, DARK, pitch / 2 - offset - 1, "start")
        p.label_at(
          tag, u + offset, v + 4.1, objs[tag]["name"], 2.7, FINE, pitch / 2 - offset - 1, "start", field="name"
        )
        if tag in s.get("cross", {}):
          ref = s["cross"][tag]
          p.reference(
            p.label_at(tag, u + offset, v + 9, "→ " + ref, 2.7, ACCENT, pitch / 2 - offset - 1, "start"), ref, tag
          )
      else:
        p.label_at(tag, u, v + 13, tag + "  " + objs[tag]["name"], 3.0, DARK, pitch - 2, field="name")
        ref = s.get("cross", {}).get(tag)
        if ref:
          p.reference(p.label_at(tag, u, v + 18, "→ " + ref, 2.7, ACCENT), ref, tag)
    vals = [
      branch["id"],
      branch["name"],
      fmt(branch.get("kw")),
      fmt(branch.get("current")),
      fmt(branch.get("limit")),
      fmt(branch.get("loading_pct")),
      fmt(branch.get("loss_w")),
      branch.get("trip") or "待核",
      branch.get("cable") or "待核",
    ]
    for r, val in zip(table, vals, strict=True):
      r.append(val)
  p.layer = "NOTE"
  if s.get("notes"):
    p.label(21, 103, "接线说明", 3.65, "start", DARK)
  for i, t in enumerate(s.get("notes", [])):
    p.label(21, 114 + i * 8, t, 2.85, "start", FINE, limit=56)
  p.table(196, [56 / len(table)] * len(table), [left - 15] + [(410 - left) / k] * k, table)


def fmt(v):
  return "待核" if v is None else f"{v:.2f}"


def functional(p):
  n = p.net
  s = p.s
  levels = defaultdict(list)
  # Median neighbour order keeps diamonds readable and terminals close to their controller.
  for tag, level in n.rank.items():
    levels[level].append(tag)
  count = len(levels)
  require(
    count <= 5 and max(map(len, levels.values())) <= 4, "PAPER.CLASH", p.sid, "split functional diagram by subsystem"
  )
  xy = {}
  widths = min(65, 320 / count)
  w = widths
  h = 25
  centers = distribute(15, 410, count)
  order = p.edits.get("order", [])
  require(len(order) == len(set(order)) and set(order) <= n.nodes, "LAYOUT.PIN", p.sid, "unknown function")
  for col in range(count):
    names = levels[col]

    def rank(t):
      return (order.index(t) if t in order else len(order), sum(xy[a][1] for a in n.ins[t]) / max(1, len(n.ins[t])), t)

    names.sort(key=rank)
    for tag, cy in zip(names, distribute(49, 193, len(names)), strict=True):
      xy[tag] = p.pin(tag, centers[col], cy)
    p.label(
      centers[col],
      41,
      s.get("headings", [])[col] if col < len(s.get("headings", [])) else f"{col + 1:02}",
      3.25,
      c=ACCENT,
    )
  for t, (x, y) in xy.items():
    obj = n.objects[t]
    p.group = t
    p.put(rect(x - w / 2, y - h / 2, w, h, w=0.39, c=INK))
    p.segment(x - w / 2, y - 4, x + w / 2, y - 4, 0.19, MID)
    p.label_at(t, x, y - 7, t, 3.45, ACCENT, w - 3)
    p.label_at(t, x, y + 2.2, obj["name"], 3.45, INK, w - 4, field="name")
    p.label_at(t, x, y + 8.8, property_text(p, t) or "参数待核", 2.9, FINE, w - 4, field="detail")
    if t in s.get("members", {}):
      ref, device = s["members"][t]
      p.reference(p.label_at(t, x, y + 18, device + "   →   " + ref, 2.85, ACCENT, w - 3), ref, device)
  p.group = ""
  for (a, b), m in n.links.items():

    def offset(neighbors, t):
      lis = sorted(neighbors, key=lambda k: xy[k][1])
      return (lis.index(t) - (len(lis) - 1) / 2) * min(6, 20 / len(lis))

    x, y = xy[a]
    u, v = xy[b]
    aa = (x + w / 2, y + offset(n.outs[a], b))
    bb = (u - w / 2, v + offset(n.ins[b], a))
    require(bb[0] - aa[0] >= 6, "LAYOUT.PIN", a, "insufficient clearance between stages")
    # Fan-outs and fan-ins use separate risers, no shared invisible junction.
    frac = 0.5
    if len(n.outs[a]) > 1 or len(n.ins[b]) > 1:
      frac = 0.5 + (0.23 if len(n.ins[b]) > 1 else -0.23) * abs(aa[1] - bb[1]) / 100
    mid = aa[0] + frac * (bb[0] - aa[0])
    path = [aa, bb] if aa[1] == bb[1] else [aa, (mid, aa[1]), (mid, bb[1]), bb]
    p.connect(a, b, m, path)
  p.note(201, s["caption"])
  data = [["类别", "对象或边界", "量值及单位", "计算口径"]] + s["summary"]
  require(2 <= len(data) <= 6, "PAPER.CLASH", p.sid, "use 1–5 summary rows")
  p.table(206, [46 / len(data)] * len(data), [54, 82, 76, 183], data)


def control(p):
  """I/O rows prefer the level of the associated control loop, with dedicated command terminals."""
  n = p.net
  s = p.s
  stages = defaultdict(list)
  for tag, rank in n.rank.items():
    stages[rank].append(tag)
  require(
    2 <= len(stages) <= 4 and max(map(len, stages.values())) <= 4,
    "PAPER.CLASH",
    p.sid,
    "split control loops at an I/O boundary",
  )
  pref = p.edits.get("order", [])
  require(set(pref) <= n.nodes and len(set(pref)) == len(pref), "LAYOUT.PIN", p.sid, "unknown point")

  def priority(tag):
    peers = n.ins[tag] + n.outs[tag]
    key = tag if n.kinds[tag] in {"controller", "plc"} else min(peers)
    return (pref.index(tag) if tag in pref else len(pref), key, tag)

  xs = distribute(15, 410, len(stages))
  centers = {}
  for i, x in enumerate(xs):
    row = sorted(stages[i], key=priority)
    if i < len(xs) - 1:
      col = (xs[i] + xs[i + 1]) / 2
      p.put(line((col, 43), (col, 193), w=0.15, c=MID, dash="1,1.5"), "ZONE")
    p.label(x, 40, s["headings"][i] if i < len(s.get("headings", [])) else str(i + 1), 3.5, c=ACCENT)
    for tag, y in zip(row, distribute(46, 191, len(row)), strict=True):
      cx, cy = p.pin(tag, x, y)
      centers[tag] = (cx, cy)
      item = p.add(tag, cx, cy)
      k = item["kind"]
      obj = n.objects[tag]
      ref = s.get("cross", {}).get(tag)
      if k in {"control-valve", "motor-valve"}:
        p.label_at(tag, cx + 7, cy - 4, tag + "  ·  " + obj["name"], 3.15, INK, 52, "start", field="name")
      else:
        p.label_at(tag, cx, cy - 13.6, tag + "  ·  " + obj["name"], 3.25, INK, 62, field="name")
      info = p.label_at(
        tag,
        cx,
        cy + 15.7,
        (obj.get("detail") or "待核") + ("    → " + ref if ref else ""),
        2.8,
        FINE,
        65,
        field="detail",
      )
      if ref:
        p.reference(info, ref, tag)
      if k in {"PT", "FT", "TT", "PDT", "LT", "PS", "FS"}:
        p.segment(cx, cy + 6, cx, cy + 10, 0.25, INK, dash="1,1")
        p.segment(cx - 7, cy + 10, cx + 7, cy + 10, 0.52, INK)

  def pin(tag, peer, output):
    kind = n.kinds[tag]
    if kind in {"controller", "plc"}:
      group = sorted(n.outs[tag] if output else n.ins[tag], key=lambda name: centers[name][1])
      portnum = {1: [2], 2: [1, 3], 3: [1, 2, 3]}[len(group)][group.index(peer)]
      return ("out" if output else "in") + str(portnum)
    avail = CATALOG[kind]["ports"]
    return next(
      name
      for name, port in avail.items()
      if port["kind"] == "signal" and port["direction"] == ("out" if output else "in")
    )

  data = [["点号", "类型", "上游", "下游", "功能", "信号 / 单位", "状态"]]
  for (a, b), m in sorted(n.links.items(), key=lambda kv: s["points"][">".join(kv[0])]["id"]):
    pa, pb = pin(a, b, True), pin(b, a, False)
    start = p.endpoint(a, pa)
    end = p.endpoint(b, pb)
    x, y = start
    u, v = end
    require(u - x >= 32, "LAYOUT.PIN", p.sid, "signal columns too close")
    mid = x + (u - x) * 0.56
    if pb == "cmd" and n.kinds[b] in {"control-valve", "motor-valve"}:
      route = [start, (mid, y), (mid, v - 12), (u, v - 12), end]
    else:
      route = [start, (mid, y), (mid, v), end] if v != y else [start, end]
    p.connect(a, b, m, route, ports=(pa, pb))
    pt = s["points"][a + ">" + b]
    longest = max(pairwise(p.connections[-1]["points"]), key=lambda pair: abs(pair[1][0] - pair[0][0]))
    lhs, r = longest
    mark = pt["id"] + "  /  " + pt.get("unit", "待核") if pt.get("unit") else pt["id"]
    p.label((lhs[0] + r[0]) / 2, lhs[1] - 2.5, mark, 2.85, c=MEDIA[m][1], limit=abs(r[0] - lhs[0]) - 1)
    data.append(
      [
        pt["id"],
        m,
        a,
        b,
        pt["name"],
        "  ".join(v for v in [pt.get("range"), pt.get("unit", "待核")] if v),
        pt.get("state", "候选"),
      ]
    )
  p.note(201, s["caption"])
  require(len(data) <= 7, "PAPER.CLASH", p.sid, "use another control page")
  p.table(206, [46 / len(data)] * len(data), [48, 32, 53, 53, 103, 62, 44], data)


def liquid(p):
  n = p.net
  require(1 <= len(n.runs) <= 2, "PAPER.CLASH", p.sid, "one or two dual-loop racks per sheet")
  require(not p.edits.get("order"), "LAYOUT.PIN", p.sid, "rack circuits have fixed A and B ports")
  for x, title in [(55, "设施侧接口"), (191, "液冷分配与换热"), (373, "机柜侧端口")]:
    p.label(x, 40, title, 3.4, c=ACCENT)
  rows = [["机柜", "回路", "设施接口", "换热单元", "设施供回端", "技术供回端", "机柜端口"]]
  for (rack, group), y in zip(n.runs, distribute(43, 194, len(n.runs)), strict=True):
    x0, y0 = p.pin(rack, 375, y)
    p.add(rack, x0, y0)
    p.label_at(rack, x0, y0 - 16, rack, 3.2, INK, 50)
    p.label_at(rack, x0, y0 + 19, n.objects[rack]["name"], 2.95, FINE, 50, field="name")
    for i, (f, c) in enumerate(group):
      cy = y + (-1 if i == 0 else 1) * (31 if len(n.runs) == 1 else 18.5)
      for tag, cx in [(f, 55), (c, 191)]:
        u, v = p.pin(tag, cx, cy)
        p.add(tag, u, v)
        p.label_at(tag, u, v - 13, tag + "    " + n.objects[tag]["name"], 2.85, INK, 86, field="name")
      for j, (a, b) in enumerate([(f, c), (c, f), (c, rack), (rack, c)]):
        pa, pb = n.ports[a, b]
        start, end = p.endpoint(a, pa), p.endpoint(b, pb)
        left, right = sorted((start, end))
        require(right[0] - left[0] > 55, "LAYOUT.PIN", a, "insufficient interstage space")
        if j <= 1:
          pts = elbow(start, end, True)
        else:
          offset = 0.76 if (i, j) in [(0, 2), (1, 3)] else 0.60
          x = left[0] + (right[0] - left[0]) * offset
          pts = [start, (x, start[1]), (x, end[1]), end]
        code = n.links[a, b]
        p.connect(a, b, code, pts, ports=(pa, pb))
        pt, next_pt = max(pairwise(p.connections[-1]["points"]), key=lambda span: abs(span[0][0] - span[1][0]))
        baseline = pt[1] - 2.5 if j in (0, 2) else pt[1] + 4.6
        p.label(
          (pt[0] + next_pt[0]) / 2,
          baseline,
          code + "    " + MEDIA[code][0],
          2.8,
          c=MEDIA[code][1],
          limit=abs(pt[0] - next_pt[0]) - 2,
        )
      side = "ab"[i]
      rows.append(
        [
          rack,
          side.upper(),
          f,
          c,
          "facility_in / facility_out",
          "tcs_supply / tcs_return",
          f"tcs_in_{side} / tcs_out_{side}",
        ]
      )
  p.note(201, p.s["caption"])
  p.table(206, [46 / len(rows)] * len(rows), [42, 30, 50, 45, 79, 77, 72], rows)


def matrix(p):
  s = p.s
  rows = s["causes"]
  cols = s["effects"]
  require(1 <= len(rows) <= 13 and 1 <= len(cols) <= 6, "PAPER.CLASH", p.sid, "split matrix by control area")
  p.label(21, 42, "输入条件与输出动作    /    " + s["control"], 4.5, "start", DARK)
  p.label(403, 42, "空项表示本矩阵无映射，待核项不得作无延时处理。", 3.0, "end", FINE)
  head = ["输入点", "测量或状态", "触发条件", *cols, "延时  s", "复位"]
  data = [head]
  for r in rows:
    key = r["input"]
    data.append(
      [
        key,
        p.net.points[key][1],
        r["condition"],
        *(r["actions"].get(k, "—") for k in cols),
        fmt(r.get("delay_s")),
        r.get("reset") or "待核",
      ]
    )
  p.table(50, [min(18, 124 / len(data))] * len(data), [30, 50, 61] + [180 / len(cols)] * len(cols) + [33, 41], data)
  p.label(21, 183, "输出索引    /    自控点表", 3.55, "start", DARK)
  keys = [["输出点", "类别", "功能", "控制器", "来源"]]
  for tag in cols:
    role, title, controller = p.net.points[tag]
    keys.append([tag, role, title, controller, s["control"]])
  p.table(187, [min(12, 53 / len(keys))] * len(keys), [55, 47, 145, 84, 64], keys)
  p.note(248, s["caption"])


def listing(p):
  data = [["位号", "名称", "类型", "规格或工况", "功能依据", "参数依据", "关联图号"]]
  for tag in p.s["tags"]:
    obj = p.book["objects"][tag]
    refs = [s["id"] for s in p.book["sheets"] if tag in related_tags(s)]
    title = CATALOG.get(obj["kind"], {}).get("title", obj["kind"])
    data.append(
      [
        tag,
        obj["name"],
        title,
        obj.get("detail") or "待核",
        obj["basis"],
        obj.get("detail_basis", "?"),
        "   ".join(refs),
      ]
    )
  require(2 <= len(data) <= 30, "LIST.COVER", p.sid, "one to 29 items per schedule")
  cells = p.table(39, [202 / len(data)] * len(data), [40, 65, 43, 91, 29, 29, 98], data)
  for row, tag in zip(cells[1:], p.s["tags"], strict=True):
    refs = [s["id"] for s in p.book["sheets"] if tag in tag_of(s) and s["id"] in p.s.get("refs", [])]
    if refs:
      p.reference(row[0], refs[0], tag)
  p.note(248, p.s["caption"])


def legend(p):
  keys = p.s["symbols"]
  require(1 <= len(keys) <= 30, "LEGEND.COVER", p.sid, "one to 30 symbols")
  for i, kind in enumerate(keys):
    x = 15 + 395 / 5 * (i % 5)
    y = 35 + (i // 5) * 32
    p.layer = "LEGEND"
    p.put(rect(x, y, 79, 32, w=0.16, c=MID))
    p.add("K" + str(i + 1), x + 18, y + 16, 1, kind)
    p.label(x + 36, y + 10, CATALOG[kind]["title"], 3.25, "start", DARK, limit=40)
    p.label(x + 36, y + 16.8, kind, 2.9, "start", ACCENT, limit=40)
    names = {
      "cdu": "设施 2 / 技术 2 / 电 1",
      "liquid-rack": "液 4 / 电 2",
      "controller": "3 in / 3 out",
      "plc": "3 in / 3 out",
    }
    p.label(x + 36, y + 23.4, names.get(kind, " / ".join(CATALOG[kind]["ports"])), 2.45, "start", FINE, limit=41)
  for i, m in enumerate(["CHWS", "CHWR", "SENSE", "AI", "DI", "AC"]):
    x = 21 + i * 64
    name, c, w, dash = MEDIA[m]
    p.segment(x, 236, x + 19, 236, w, c, dash=dash)
    p.label(x + 22, 237, name, 2.85, "start", c)
  p.note(248, p.s["caption"])


def project(book, overlay=None):
  """Validate and lay out an entire book before publication."""
  index = check_book(book)
  overlay = overlay or {}
  require(isinstance(overlay, dict) and set(overlay) <= set(index), "LAYOUT.PIN", "book", "unknown sheet")
  pages = []
  for ix, s in enumerate(index.values(), 1):
    edits = overlay.get(s["id"], {})
    require(
      isinstance(edits, dict) and set(edits) <= {"pins", "labels", "routes", "order"},
      "LAYOUT.PIN",
      s["id"],
      "not a placement field",
    )
    n = Network(book, s)
    p = Page(book, n, edits, ix, len(index))
    render = (
      process
      if n.profile in PROCESS
      else {
        "SLD": electrical,
        "CTRL": control,
        "BFD": functional,
        "LIST": listing,
        "LEGEND": legend,
        "CEM": matrix,
        "LIQUID": liquid,
      }[n.profile]
    )
    render(p)
    pages.append(p.finish())
  return pages
