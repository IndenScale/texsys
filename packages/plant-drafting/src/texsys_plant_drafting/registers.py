"""Published registers. Use typed stream / feeder relationships, never parse a description to obtain a rating."""

from collections import defaultdict

from .catalog import ACTUATED, NON_RETURN, ACCENT, CATALOG, DARK, FINE, MEDIA, rect, line
from .graph import finite, require, related_tags, tag_of, Network
from .scene import MID, advance
from .symbol_basis import SCOPE

DUTY_COLUMNS = ["流股", "回路", "流量 m³/h", "扬程 m", "输入 kW", "电流 A", "线损 W"]


def duty(book, tag, query):
  index = {s["id"]: s for s in book["sheets"]}
  water = index.get(query.get("process"), {})
  power = index.get(query.get("supply"), {})
  fid = query.get("feeder")
  require(
    water.get("profile") == "PFD"
    and power.get("profile") == "SLD"
    and book["objects"][tag]["kind"] in {"pump", "inline-pump"},
    "LIST.DUTY",
    tag,
    "pair a pump with a process and an electrical sheet",
  )

  runs = [r for r in Network(book, water).runs if tag in r]
  outgoing = [r for r in Network(book, power).runs if power["feeders"][r[1]]["id"] == fid]
  require(len(runs) == len(outgoing) == 1, "LIST.DUTY", tag, "missing or ambiguous stream / feeder")
  feed = outgoing[0]
  trace = [r for r in power.get("trace", []) if tag in r["endpoints"] and feed[1] in r["path"]]
  require(
    len(trace) == 1 and trace[0]["endpoints"][-1] == tag and trace[0]["source"],
    "LIST.DUTY",
    tag,
    "the electrical branch must feed that SDL pump",
  )
  stream = water["streams"][runs[0][1]]
  branch = power["feeders"][feed[1]]
  return [
    stream["id"],
    fid,
    *[
      f"{v:.2f}" if finite(v) else "待核"
      for v in (stream.get("flow"), stream.get("head"), branch.get("kw"), branch.get("current"), branch.get("loss_w"))
    ],
  ]


def row_links(p, tag, cell, width):
  """Each printed target is a separate PDF destination, including the electrical alias of a pump."""
  targets = []
  for s in p.book["sheets"]:
    if tag not in related_tags(s):
      continue
    ref = s["id"]
    actual = s.get("origin", {}).get("alias", {}).get(tag, tag)
    label = p.address(ref, actual)
    targets.append((ref, actual, label))
  require(targets and cell, "BOOK.ZONE", p.sid, "unplotted row " + tag)
  x, y = cell["points"][0]
  room = width - 5
  pitch = room / len(targets)
  h = min(3, (pitch - 3) / max(advance(t) for _, _, t in targets))
  require(h >= 2.45, "PAPER.TYPE", p.sid, tag + " requires a wider index column")
  p.items.remove(cell)
  for i, (ref, actual, label) in enumerate(targets):
    op = p.label(x - room / 2 + (i + 0.5) * pitch, y, label, h, "middle", ACCENT, "TABLE", tag)
    op["row_tag"] = tag
    if p.can_link(ref):
      p.reference(op, ref, actual)


def legend_uses(p, k, tags, x, center, dx):
  actual = []
  for tag in sorted(tags):
    sid = next((s["id"] for s in p.book["sheets"] if tag in tag_of(s) and p.can_link(s["id"])), None)
    if sid:
      actual.append((sid, tag))
  for i, (sid, t) in enumerate(actual[:2]):
    op = p.label(
      x + 37, center + 1.3 + 6.1 * i, t + "    " + p.address(sid, t), 2.85, "start", ACCENT, "LEGEND", t, limit=dx - 40
    )
    op["example_kind"] = k
    p.reference(op, sid, t)
  return bool(actual)


def listing(p):
  queries = p.s.get("duties", {})
  tags = p.s["tags"]
  require(set(queries) <= set(tags), "LIST.DUTY", p.sid, "unlisted equipment")
  pumps = [["位号", "名称 / 试算型号", *DUTY_COLUMNS, "功能依据", "参数依据", "关联图号"]]
  other = [["位号", "名称", "类型", "规格或工况", "功能依据", "参数依据", "关联图号"]]
  if p.directory is not None:
    pumps[0][-1] = other[0][-1] = "图号及分区"
  for tag in tags:
    obj = p.book["objects"][tag]
    refs = [s["id"] for s in p.book["sheets"] if tag in related_tags(s)]
    title = CATALOG.get(obj["kind"], {}).get("title", obj["kind"])
    extra = [obj["basis"], obj.get("detail_basis", "?"), "   ".join(refs)]
    if tag in queries:
      pumps.append([tag, obj["name"], *duty(p.book, tag, queries[tag]), *extra])
    else:
      other.append([tag, obj["name"], title, obj.get("detail") or "待核", *extra])
  two = bool(queries) and len(other) > 1
  limit = 24 if two else 29
  require(1 <= len(tags) <= limit, "LIST.COVER", p.sid, f"use 1–{limit} items per schedule")
  pitch = (185 if two else 196) / (len(tags) + (2 if two else 1))
  y = 35
  for rows, widths, heading, fmt in [
    (pumps, [25, 55, 22, 22, 29, 25, 27, 24, 25, 24, 24, 93], "水泵机组    /    水力及电气工况", "msmmmmmmmmmm"),
    (
      other,
      [40, 65, 43, 91, 29, 29, 98],
      "换热、阀仪与电气设备" if queries else "设备明细",
      "msssmmm",
    ),
  ]:
    if len(rows) < 2:
      continue
    p.label(20, y + 5, heading, 3.65, "start", DARK, "NOTE")
    p.label(404, y + 5, f"本表   {len(rows) - 1}   项", 3.0, "end", ACCENT, "NOTE")
    y += 9
    align = [{"m": "middle", "s": "start"}[c] for c in fmt]
    if rows is pumps:
      align[4:9] = ["end"] * 5
    cells = p.table(y, [pitch] * len(rows), widths, rows, formats=align)
    for row, rec in zip(cells[1:], rows[1:], strict=True):
      t = rec[0]
      if p.directory is not None:
        row_links(p, t, row[-1], widths[-1])
        continue
      refs = [s["id"] for s in p.book["sheets"] if t in tag_of(s) and s["id"] in p.s.get("refs", [])]
      if refs:
        p.reference(row[0], refs[0], t)
    y += pitch * len(rows) + 2
  p.note(248, p.s["caption"])


def register_lines(book):
  used = {m for s in book["sheets"] for a, b, m in s.get("links", [])}
  if any(s.get("taps") for s in book["sheets"]):
    used.add("SENSE")
  return [k for k in MEDIA if k in used] if used else list(MEDIA)


def group(kind):
  family = CATALOG[kind]["family"]
  if kind in ACTUATED | NON_RETURN | {"gate", "butterfly", "ball", "globe", "balance", "strainer"}:
    return "阀门及附件"
  return {
    "water": "水系统设备",
    "boundary": "服务及功能边界",
    "liquid": "液冷接口",
    "instrument": "测量与控制",
    "control": "测量与控制",
    "power": "电气一次",
  }[family]


def connections(kind):
  ports = CATALOG[kind]["ports"]
  names = {
    "water": "水",
    "sense": "取样",
    "signal": "信号",
    "ac": "交流",
    "earth": "接地",
    "tcs": "技术侧",
    "fws": "设施侧",
    "function": "功能",
    "air": "风",
    "status": "状态",
    "heat": "热",
    "alarm": "报警",
    "reserve": "备用",
  }
  summary = defaultdict(int)
  for val in ports.values():
    summary[names[val["kind"]]] += 1
  return "   /   ".join(f"{k} {n}" for k, n in summary.items())


def legend(p):
  keys = p.s["symbols"]
  require(1 <= len(keys) <= 30, "LEGEND.COVER", p.sid, "one to 30 symbols")
  grouped = defaultdict(list)
  for k in CATALOG:
    if k in keys:
      grouped[group(k)].append(k)
  examples = defaultdict(list)
  for tag, obj in p.book["objects"].items():
    examples[obj["kind"]].append(tag)
  # Small project legends are read in trade columns. A complete library uses a denser family-sorted grid.
  short = len(grouped) <= 5 and max(map(len, grouped.values())) <= 6
  parts = list(grouped.items())
  if not short:
    seq = [k for v in grouped.values() for k in v]
    parts = [(" / ".join(dict.fromkeys(map(group, seq[i : i + 6]))), seq[i : i + 6]) for i in range(0, len(keys), 6)]
  dx = 395 / len(parts)
  p.layer = "LEGEND"
  for col, (title, kinds) in enumerate(parts):
    x = 15 + col * dx
    p.put(rect(x, 34, dx, 9, w=0.24, c=MID, fill="#edf2f4") if dx < 300 else rect(x, 34, dx, 9, w=0.24, c=MID))
    p.label(x + dx / 2, 39.9, title, 3.4, c=DARK, limit=dx - 5)
    h = 165 / len(kinds)
    for row, k in enumerate(kinds):
      center = 43 + (row + 0.5) * h
      p.put(rect(x, center - h / 2, dx, h, w=0.18, c=MID))
      # Align an eccentric two-pipe symbol by its outline, preserving its supply insertion point.
      dy = -6 if k in {"supply-return", "return-supply", "paired-header"} else 0
      p.add("K" + str(keys.index(k) + 1), x + 18, center + dy, 1, k)
      p.label(x + 37, center - 5.1, CATALOG[k]["title"], 3.35, "start", DARK, limit=dx - 40)
      tags = examples.get(k, [])
      if p.directory is not None and tags and legend_uses(p, k, tags, x, center, dx):
        continue
      symbol = CATALOG[k]
      scope = SCOPE[symbol["reference_scope"]]
      mark = scope if symbol["reference"] == "project" else scope + "  " + symbol["reference"]
      value = "   ".join(tags[:2]) if tags else mark
      p.label(x + 37, center + 1.3, value, 2.85, "start", ACCENT, limit=dx - 40)
      refs = [s["id"] for s in p.book["sheets"] if set(tags) & tag_of(s)]
      p.label(x + 37, center + 7.4, "   ".join(refs[:3]) if refs else connections(k), 2.7, "start", FINE, limit=dx - 39)
  media = register_lines(p.book)
  p.put(line((15, 208), (410, 208), w=0.33, c=DARK))
  p.label(20, 214, "管线、测量与信号" if examples else "全库线型", 3.15, "start", DARK)
  if examples:
    p.label(
      404,
      214,
      "图形    /    名称、示例位号、图号和分区" if p.directory is not None else "图形    /    名称、示例位号及图号",
      2.85,
      "end",
      FINE,
    )
  ncol = 6 if len(media) <= 12 else 7
  col_width = 392 / ncol
  for i, m in enumerate(media):
    x = 19 + (i % ncol) * col_width
    y = (219 + (i // ncol) * 7.3) if len(media) > 21 else 220 + (i // ncol) * (11 if len(media) <= 12 else 8.0)
    name, c, w, dash = MEDIA[m]
    item = p.put(line((x, y), (x + 16, y), w=w, c=c, dash=dash), m)
    item["sample"] = m
    p.label(x + 19, y + 1.1, m + "   " + name, 2.85, "start", c, limit=col_width - 22)
  p.note(248, p.s["caption"])
