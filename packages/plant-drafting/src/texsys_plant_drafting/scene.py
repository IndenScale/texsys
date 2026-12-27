"""Paper-space scene. All renderers consume the same paths, reference text and block transforms."""

from itertools import pairwise
from math import hypot
import unicodedata

from .catalog import (
  INK,
  FINE,
  ACCENT,
  DARK,
  MEDIA,
  CATALOG,
  glyph,
  inscription,
  line,
  text,
  circle,
  rect,
  transform,
  arc_extrema,
)
from .graph import require, finite
from .locator import address

PAPER = (420, 297)
BODY = (20, 35, 404, 206)
LIGHT = "#d7e0e5"
MID = "#6a7888"
GRID_WEIGHT = 0.25  # Stay distinct under subpixel alignment on a reduced A3 proof.
PALE = "#edf2f4"


def advance(t):
  # Conservative, renderer-independent em budget. Exact width is carried to all media.
  total = 0
  for c in str(t):
    if c in "—…" or unicodedata.east_asian_width(c) in "WF":
      total += 1
    elif c in "M@W%":
      total += 0.9
    elif c in " .,:;!|iIl-'()[]":
      total += 0.31
    elif c.isupper():
      total += 0.69
    else:
      total += 0.56
  return total


def bounds(t):
  x, y = t["points"][0]
  w = t["length"]
  left = x - {"start": 0, "end": w, "middle": w / 2}[t["align"]]
  return left, y - t["h"] * 0.9, left + w, y + t["h"] * 0.22


def expand(pad, b):
  return b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad


def overlaps(a, b):
  return min(a[2], b[2]) - max(a[0], b[0]) > 0.015 and min(a[3], b[3]) - max(a[1], b[1]) > 0.015


def spanbox(a, b):
  return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def symbol_box(item):
  pts = []
  for op in CATALOG[item["kind"]]["primitives"]:
    p = transform(op, item["x"], item["y"], item["flip"])
    pts.extend(arc_extrema(p) if p["op"] == "arc" else p["points"])
    if p["op"] == "circle":
      ((x, y),) = p["points"]
      r = p["r"]
      pts.extend([(x - r, y - r), (x + r, y + r)])
  x, y = zip(*pts)
  if min(y) == max(y):
    half = max(op["w"] for op in CATALOG[item["kind"]]["primitives"]) / 2
    return (min(x), min(y) - half, max(x), max(y) + half)
  return (min(x), min(y), max(x), max(y))


class Page:
  def __init__(self, book, net, overlay, ix, total, directory=None):
    self.directory = directory
    self.book, self.net, self.s = book, net, net.sheet
    self.sid = net.sid
    self.edits = overlay
    self.items = []
    self.nodes = []
    self.connections = []
    self.refs = []
    self.symbols = set()
    self.labels = []
    self.locks = set()
    self.ix, self.total = ix, total
    self.layer = "FRAME"
    self.group = ""
    self.style = "standard"
    self.notes = []
    self.frame()
    self.layer = "DEVICE"

  def put(self, primitive, layer=None, owner=None):
    obj = {**primitive, "layer": layer or self.layer, "owner": owner if owner is not None else self.group}
    if primitive["op"] == "text":
      obj["length"] = round(advance(obj["text"]) * obj["h"], 4)
    self.items.append(obj)
    return obj

  def label(self, x, y, t, h=3, align="middle", c=INK, layer=None, owner=None, limit=0, field=None):
    if t is None or t == "":
      return
    require(
      isinstance(t, (str, int, float)) and not any(ord(i) < 32 for i in str(t)),
      "PAPER.TYPE",
      self.sid,
      "control or non-text label",
    )
    if limit:
      h = min(h, limit / max(0.1, advance(t)))
    require(h >= 2.45, "PAPER.TYPE", self.sid, f"overset label {t!r}")
    label = self.put(text(x, y, t, h, align, c), layer, owner)
    if field:
      obj = self.book["objects"][label["owner"]]
      label["field"] = field
      # A functional reference alone never proves a numerical value or a specific operating point.
      label["field_basis"] = (
        "?" if field == "interlock" else obj.get(field + "_basis", obj["basis"] if field == "name" else "?")
      )
    return label

  def segment(self, x, y, u, v, w=0.25, c=INK, **kw):
    return self.put(line((x, y), (u, v), w=w, c=c, **kw))

  def frame(self):
    b = self.book
    s = self.s
    self.put(rect(15, 10, 395, 277, w=0.65, c=DARK))
    for x in [15 + 395 * i / 8 for i in range(1, 8)]:
      for y, z in [(10, 7.5), (287, 289.5)]:
        self.segment(x, y, x, z)
    for n in range(8):
      for y in (7.7, 292):
        self.label(15 + 395 * (n + 0.5) / 8, y, str(n + 1), 2.6, c=FINE)
    for n in range(6):
      for x in (11, 414):
        self.label(x, 11 + 277 * (n + 0.5) / 6, chr(65 + n), 2.6, c=FINE)
    for n in range(1, 6):
      y = 10 + 277 * n / 6
      for x, z in [(12, 15), (410, 413)]:
        self.segment(x, y, z, y)
    self.segment(15, 31, 410, 31, 0.42)
    self.segment(53, 10, 53, 31, 0.35)
    self.label(34, 20, self.sid, 4.35, c=ACCENT, limit=33)
    self.label(34, 26, s.get("discipline", s["profile"]), 2.65, c=FINE, limit=33)
    self.label(59, 23.5, s["title"], 6.3, "start", DARK, limit=156)
    self.label(403, 19, s.get("subtitle", b["project"]), 3.65, "end", INK, limit=175)
    self.label(403, 26, b["stage"] + "    /    " + b["revision"], 3.0, "end", FINE, limit=105)
    self.segment(15, 252, 410, 252, 0.48)
    for x in (175, 281, 353):
      self.segment(x, 252, x, 287, 0.35)
    self.label(21, 259, "设计依据与适用范围", 3.1, "start", ACCENT)
    for n, note in enumerate(b["notes"]):
      self.label(21, 266 + 7 * n, note, 2.85, "start", INK, limit=149)
    r = s.get("refs", [])
    self.label(
      181,
      259,
      ("关联图纸    /    图中引用附分区" if self.directory is not None else "关联图纸    /    图号跳转")
      if r
      else "本页接口",
      3.1,
      "start",
      ACCENT,
    )
    if not r:
      notes = s.get("interface_notes", ["独立图页，无其他图号引用。"])
      require(len(notes) <= 3, "BOOK.REF", self.sid, "up to three interface notes")
      for j, t in enumerate(notes):
        self.label(181, 266 + j * 7, t, 2.9, "start", INK, limit=94)
    require(len(r) <= 6, "BOOK.REF", self.sid, "at most six references per footer")
    for j, ref in enumerate(r):
      px = 181 + (j // 3) * 49
      py = 266 + (j % 3) * 7
      other = next(t for t in b["sheets"] if t["id"] == ref)
      t = self.label(px, py, ref + "   " + other.get("short", other["profile"]), 2.9, "start", INK, limit=46)
      self.refs.append(dict(to=ref, box=bounds(t)))
    self.label(286, 258, "工程名称", 2.5, "start", FINE)
    self.label(286, 265, b["project"], 3.7, "start", DARK, limit=62)
    self.segment(281, 269, 410, 269, 0.25)
    self.label(286, 275, "设计           校对           审核", 2.7, "start", FINE)
    self.label(286, 283, "未签           未签           未签", 3.0, "start", INK)
    self.label(358, 258, "图号    /    版次", 2.5, "start", FINE)
    self.label(358, 265, self.sid + "   " + b["revision"], 4.1, "start", DARK, limit=47)
    self.label(358, 275, b["date"], 3, "start", INK)
    self.label(358, 283, f"NTS     {self.ix:02d} / {self.total:02d}", 3.3, "start", ACCENT)

  def address(self, target, tag):
    return address(self.directory, target, tag)

  def can_link(self, target):
    refs = self.s.get("refs", [])
    if target in refs:
      return True
    if self.directory is not None and self.net.profile in {"LIST", "LEGEND"}:
      page = next((s for s in self.book["sheets"] if s["id"] == target), {})
      return page.get("section", {}).get("id") in refs
    return False

  def reference(self, item, target, tag):
    require(item and self.can_link(target), "BOOK.REF", self.sid, tag)
    item["target"] = target
    ref = dict(to=target, box=bounds(item), tag=tag)
    if self.directory is not None:
      ref["zone"] = self.directory[target, tag][0]
      item.update(locator=ref["zone"], target_tag=tag)
    self.refs.append(ref)

  def table(self, y, heights, widths, rows, start=15, formats=()):
    self.layer = "TABLE"
    require(
      len(heights) == len(rows) and all(len(row) == len(widths) for row in rows), "PAPER.TYPE", self.sid, "table shape"
    )
    bottom = y + sum(heights)
    right = start + sum(widths)
    require(bottom <= 252.01 and right <= 410.01, "PAPER.TYPE", self.sid, "table overflow")
    cells = []
    self.put(rect(start, y, sum(widths), heights[0], w=0.2, c=FINE, fill=PALE))
    self.segment(start, y, right, y, 0.35)
    for i, (dy, row) in enumerate(zip(heights, rows, strict=True)):
      cells.append([])
      left = start
      for j, (w, t) in enumerate(zip(widths, row, strict=True)):
        if j:
          self.segment(left, y, left, y + dy, GRID_WEIGHT, MID)
        align = "middle" if not i or not formats else formats[j]
        px = left + w / 2 if align == "middle" else (left + 2 if align == "start" else left + w - 2)
        cells[-1].append(
          self.label(px, y + dy / 2 + 1.05, t, 3.0 if i else 2.9, align, ACCENT if i == 0 else INK, limit=w - 3.4)
        )
        left += w
      y += dy
      self.segment(start, y, right, y, 0.35 if i == 0 else GRID_WEIGHT, MID)
    self.layer = "DEVICE"
    return cells

  def note(self, y, t):
    self.label(21, y, t, 3.1, "start", FINE, "NOTE", limit=380)

  def pin(self, tag, x, y):
    if tag not in self.edits.get("pins", {}):
      return round(x, 4), round(y, 4)
    spec = self.edits["pins"][tag]
    require(
      isinstance(spec, dict) and spec and set(spec) <= {"x", "y"} and all(finite(v) for v in spec.values()),
      "LAYOUT.PIN",
      tag,
      "expected absolute millimetres",
    )
    self.locks.add(tag)
    return spec.get("x", x), spec.get("y", y)

  def label_at(self, tag, x, y, t, h=3, c=INK, limit=0, align="middle", field=None):
    edit = self.edits.get("labels", {}).get(tag, [0, 0])
    require(len(edit) == 2 and all(finite(a) for a in edit), "LAYOUT.PIN", tag, "offset")
    return self.label(x + edit[0], y + edit[1], t, h, align, c, "TAG", tag, limit=limit, field=field)

  def add(self, tag, x, y, flip=1, kind=None):
    obj = self.book["objects"].get(tag, {})
    kind = kind or obj["kind"]
    shape = glyph(kind)
    data = dict(
      id=tag,
      x=x,
      y=y,
      flip=flip,
      kind=kind,
      name=obj.get("name", shape["title"]),
      basis=obj.get("basis", "?"),
      ports={k: {**p, "x": x + flip * p["x"], "y": y + p["y"]} for k, p in shape["ports"].items()},
    )
    data["box"] = symbol_box(data)
    self.nodes.append(data)
    self.symbols.add(kind)
    self.items.append(dict(op="insert", layer="DEVICE", owner=tag, index=len(self.nodes) - 1))
    for key, (t, dy, h, limit) in inscription(
      kind, tag, data if self.net.profile == "INTERFACE" else None, self.address(self.s.get("cross", {}).get(tag), tag)
    ).items():
      op = self.label(x, y + dy, t, h, c=INK, layer="DEVICE", owner=tag, limit=limit)
      op["attribute"] = key
      if key == "USE_NAME":
        op.update(field="name", field_basis=obj.get("name_basis", obj["basis"]))
    return data

  def endpoint(self, tag, name):
    n = next(i for i in self.nodes if i["id"] == tag)
    p = n["ports"][name]
    return (p["x"], p["y"])

  def junction(self, x, y, medium):
    c = MEDIA[medium][1]
    self.put(circle(x, y, 0.93, w=0.18, c=c, fill=c), medium)

  def connect(self, a, b, medium, points, arrow=True, role="main", ports=("out", "in"), reverse=False):
    uid = a + ">" + b
    if uid in self.edits.get("routes", {}):
      bends = self.edits["routes"][uid]
      require(
        isinstance(bends, list) and all(len(p) == 2 and all(finite(v) for v in p) for p in bends),
        "LAYOUT.PIN",
        uid,
        "route bends",
      )
      points = [points[0], *bends, points[-1]]
    points = [(round(x, 4), round(y, 4)) for x, y in points]
    points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    require(len(points) > 1, "PAPER.PORT", uid, "coincident terminals")
    c, w, dash = MEDIA[medium][1:]
    self.put(line(*points, w=w, c=c, dash=dash), medium, uid)
    if arrow:
      start, end = max(pairwise(points), key=lambda pair: hypot(pair[0][0] - pair[1][0], pair[0][1] - pair[1][1]))
      if reverse:
        start, end = end, start
      self.arrow(start, end, medium, uid)
    self.connections.append(
      dict(
        id=uid, src=a, dst=b, medium=medium, points=points, ports=list(ports), role=role, reverse=reverse, arrow=arrow
      )
    )

    if "edge_basis" in self.s:
      self.connections[-1]["basis"] = self.s["edge_basis"][uid]

  def arrow(self, start, end, medium, uid):
    c = MEDIA[medium][1]
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    length = hypot(dx, dy)
    dx, dy = dx / length, dy / length
    x += 0.55 * length * dx
    y += 0.55 * length * dy
    size = min(3.2, 0.55 * length)
    tip = (x + 0.5 * size * dx, y + 0.5 * size * dy)
    tail = (x - 0.5 * size * dx, y - 0.5 * size * dy)
    self.put(
      line(
        tip,
        (tail[0] + 0.34 * size * dy, tail[1] - 0.34 * size * dx),
        (tail[0] - 0.34 * size * dy, tail[1] + 0.34 * size * dx),
        tip,
        w=0.18,
        c=c,
        fill=c,
      ),
      medium,
      uid,
    )

  def finish(self):
    require(self.locks == set(self.edits.get("pins", {})), "LAYOUT.PIN", self.sid, "unused equipment pin")
    require(
      set(self.edits.get("labels", {})) <= {o["owner"] for o in self.items if o["layer"] == "TAG"},
      "LAYOUT.PIN",
      self.sid,
      "unused label",
    )
    require(
      set(self.edits.get("routes", {})) <= {e["id"] for e in self.connections}, "LAYOUT.PIN", self.sid, "unused route"
    )
    return dict(
      id=self.sid,
      title=self.s["title"],
      profile=self.net.profile,
      paper=PAPER,
      nodes=self.nodes,
      items=self.items,
      basis={tag: self.book["objects"][tag]["basis"] for tag in self.net.kinds},
      link_basis=self.s.get("link_basis", "?"),
      routes=self.connections,
      refs=self.refs,
      edits=self.edits,
      alerts=self.net.alerts,
    )
