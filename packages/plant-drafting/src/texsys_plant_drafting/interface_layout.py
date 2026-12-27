"""Series ranking, orthogonal routing and label fitting for open plant interface drawings."""

from collections import Counter
from itertools import pairwise
from math import dist
from .catalog import MEDIA, FINE, INK, DARK, ACCENT, circle, rect, line
from .graph import finite, require, Invalid
from .interfaces import FIXED
from .scene import advance, spanbox, expand, overlaps, bounds


def _ordered(net, tags, start=None):
  """The membership of a band is a view choice, the order comes from the graph."""
  pool = set(tags)
  order = []
  while pool:
    ready = {t for t in pool if not pool.intersection(net.ins[t])}
    if not order and start:
      require(
        start in pool and (not ready or start in ready),
        "LAYOUT.PIN",
        net.sid,
        "start must be a source or break a cycle",
      )
      tag = start
    else:
      if order:
        ready_on_path = (ready or pool).intersection(net.outs[order[-1]])
        ready = ready_on_path or ready
      tag = min(ready or pool)
    order.append(tag)
    pool.remove(tag)
  return order


def _components(net):
  remain = set(net.kinds)
  while remain:
    group = {min(remain)}
    todo = list(group)
    while todo:
      tag = todo.pop()
      for nxt in net.ins[tag] + net.outs[tag]:
        if nxt not in group:
          group.add(nxt)
          todo.append(nxt)
    yield sorted(group)
    remain -= group


def _place(p):
  net = p.net
  components = list(_components(net))
  count = len(components)
  default = [dict(tags=g, at=45 + (i + 0.5) * 154 / count, span=[49, 375]) for i, g in enumerate(components)]
  bands = p.edits.get("bands", default)
  mirror = p.edits.get("mirror", [])
  sides = p.edits.get("sides", {})
  require(
    isinstance(bands, list)
    and bands
    and isinstance(mirror, list)
    and len(mirror) == len(set(mirror))
    and set(mirror) <= set(net.kinds)
    and isinstance(sides, dict)
    and set(sides) <= set(net.kinds)
    and all(v in {"top", "bottom", "left", "right"} for v in sides.values())
    and "order" not in p.edits,
    "LAYOUT.PIN",
    p.sid,
    "unknown mirror, label side or order",
  )
  seen = set()
  for band in bands:
    require(
      isinstance(band, dict)
      and set(band) <= {"tags", "axis", "at", "span", "start"}
      and band.get("axis", "x") in {"x", "y"}
      and finite(band.get("at"))
      and isinstance(band.get("tags"), list)
      and band["tags"]
      and len(set(band["tags"])) == len(band["tags"])
      and set(band["tags"]) <= set(net.kinds) - seen
      and isinstance(band.get("span"), list)
      and len(band["span"]) == 2
      and all(finite(i) for i in band["span"]),
      "LAYOUT.PIN",
      p.sid,
      "invalid band, repeated or unbound members",
    )
    first, last = band["span"]
    order = _ordered(net, band["tags"], band.get("start"))
    seen.update(order)
    for i, tag in enumerate(order):
      value = (first + last) / 2 if len(order) == 1 else first + i * (last - first) / (len(order) - 1)
      xy = (value, band["at"]) if band.get("axis", "x") == "x" else (band["at"], value)
      x, y = p.pin(tag, *xy)
      n = p.add(tag, x, y, -1 if tag in mirror else 1, net.kinds[tag])
      require(
        19 <= n["box"][0] and n["box"][2] <= 406 and 42 <= n["box"][1] and n["box"][3] <= 201,
        "PAPER.CLASH",
        p.sid,
        tag + " outside interface area",
      )
  require(seen == set(net.kinds), "LAYOUT.PIN", p.sid, "unplaced tags " + str(sorted(set(net.kinds) - seen)))


def _clean(points):
  result = []
  for pt in points:
    if result and result[-1] == pt:
      continue
    if len(result) >= 2:
      a, b = result[-2:]
      if a[0] == b[0] == pt[0] or a[1] == b[1] == pt[1]:
        if (b[0] - a[0]) * (pt[0] - b[0]) + (b[1] - a[1]) * (pt[1] - b[1]) < 0:
          return []
        result.pop()
    result.append(pt)
  return result


def _normal(n, pt):
  x, y = pt
  left, t, r, b = n["box"]
  dx = min(abs(x - left), abs(x - r))
  dy = min(abs(y - t), abs(y - b))
  if dx < dy or (dx == dy and abs(x - n["x"]) > abs(y - n["y"])):
    return (-1 if abs(x - left) < abs(x - r) else 1, 0)
  return (0, -1 if abs(y - t) < abs(y - b) else 1)


def _escape(n, pt):
  return tuple(round(v + 4 * d, 4) for v, d in zip(pt, _normal(n, pt), strict=True))


def _routes(n1, n2, a, b, tracks):
  u, v = _escape(n1, a), _escape(n2, b)
  x, y = u
  w, z = v
  if x == w or y == z:
    yield _clean([a, u, v, b])
  yield _clean([a, u, (x, z), v, b])
  yield _clean([a, u, (w, y), v, b])
  for q in [(x + w) / 2, *tracks[0]]:
    yield _clean([a, u, (q, y), (q, z), v, b])
  for r in [(y + z) / 2, *tracks[1]]:
    yield _clean([a, u, (x, r), (w, r), v, b])


def _free(path, boxes, taken):
  if len(path) < 2 or any(not (20 <= x <= 405 and 42 <= y <= 201) for x, y in path):
    return False
  segs = []
  for i, (a, b) in enumerate(pairwise(path)):
    box = expand(0.04, spanbox(a, b))
    if min(dist(a, b), 3.0) < 1.7:
      return False
    if any(overlaps(box, s) for s in taken) or any(overlaps(box, s) for s in segs[:-1]):
      return False
    for j, body in enumerate(boxes):
      pad = -0.1 if (i == 0 and j == 0) or (i == len(path) - 2 and j == 1) else 2.1
      if overlaps(box, expand(pad, body)):
        return False
    segs.append(box)
  return True


def _connect(p):
  nodes = {n["id"]: n for n in p.nodes}
  candidates = []
  tracks = []
  for ix in (0, 1):
    tracks.append(sorted({round(n["box"][j] + d, 4) for n in p.nodes for j in [ix, ix + 2] for d in (-9, 9)}))
  for (a, b), medium in sorted(p.net.links.items()):
    uid = a + ">" + b
    c = p.s["contracts"][uid]
    ports = c["ports"]
    u, v = p.endpoint(a, ports[0]), p.endpoint(b, ports[1])
    bends = p.edits.get("routes", {}).get(uid)
    straight = (u[0] == v[0] or u[1] == v[1]) and _normal(nodes[a], u) == tuple(-d for d in _normal(nodes[b], v))
    candidates.append(
      ((0 if bends is not None else 1 if straight else 2, dist(u, v), uid), a, b, u, v, medium, c, bends)
    )
  taken = []
  for (_, _, uid), a, b, u, v, medium, c, bends in sorted(candidates):
    boxes = [nodes[a]["box"], nodes[b]["box"]] + [n["box"] for k, n in nodes.items() if k not in {a, b}]
    if bends is not None:
      require(
        isinstance(bends, list)
        and all(isinstance(q, list) and len(q) == 2 and all(finite(w) for w in q) for q in bends),
        "LAYOUT.PIN",
        p.sid,
        uid + " invalid coordinates",
      )
      choices = [[u, *map(tuple, bends), v]]
    else:
      choices = _routes(nodes[a], nodes[b], u, v, tracks)
    best = None
    for path in choices:
      if not _free(path, boxes, taken):
        continue
      score = 9 * len(path) + sum(dist(x, y) for x, y in pairwise(path))
      if best is None or score < best[0]:
        best = (score, path)
      if len(path) == 2:
        break
    require(best, "PAPER.CLASH", p.sid, "no clear channel for " + uid)
    points = best[1]
    p.connect(a, b, medium, points, ports=c["ports"], role=("tap" if medium == "SENSE" else "interface"))
    p.connections[-1].update(flow=c["flow"], section=c["group"])
    taken.extend(expand(1.6, spanbox(x, y)) for x, y in pairwise(points))


def _inside(rect):
  return 19 <= rect[0] and rect[2] <= 406 and 41 <= rect[1] and rect[3] <= 202


def _reserved(p):
  boxes = [expand(1.3, n["box"]) for n in p.nodes]
  for e in p.connections:
    for a, b in pairwise(e["points"]):
      boxes.append(expand(1.8, spanbox(a, b)))
  return boxes


def _labelfit(text, h):
  return h * advance(text)


def _device_labels(p, boxes):
  cross = p.s.get("cross", {})

  def labels(n):
    tag = n["id"]
    heading = tag + "  [" + n["basis"] + "]"
    if tag in p.s.get("specimens", []):
      heading += "  型式"
    ref = "   > " + p.address(cross[tag], tag) if tag in cross else ""
    return [(heading + ref, 3.05, ACCENT if ref else INK), (n["name"], 3.1, DARK)]

  fixed = p.edits.get("sides", {})
  for n in sorted(p.nodes, key=lambda n: (n["id"] not in fixed, -len(n["ports"]), n["id"])):
    k = n["id"]
    if n["kind"] == "function":
      if k in cross:
        p.reference(
          next(op for op in p.items if op.get("owner") == k and op.get("attribute") == "TAG_REF"), cross[k], k
        )
      continue
    rows = labels(n)
    w = max(_labelfit(t, h) for t, h, _ in rows)
    left, t, r, b = n["box"]
    x, y = n["x"], 0.5 * (t + b)
    options = {"top": (x, t - 7.1), "bottom": (x, b + 7.1), "left": (left - w / 2 - 4, y), "right": (r + w / 2 + 4, y)}
    dx, dy = p.edits.get("labels", {}).get(k, [0, 0])
    sides = [fixed[k]] if k in fixed else ["top", "bottom", "right", "left"]
    found = False
    for shift in [0, 5, -5, 10, -10, 16, -16]:
      for side in sides:
        lx, ly = options[side]
        if side in {"top", "bottom"}:
          lx += shift
        else:
          ly += shift
        area = (lx + dx - w / 2, ly + dy - 4.8, lx + dx + w / 2, ly + dy + 4.5)
        if not _inside(area) or any(overlaps(area, r) for r in boxes):
          continue
        for i, (txt, h, c) in enumerate(rows):
          label = p.label_at(k, lx, ly - 1.6 + i * 5.15, txt, h, c, field="name" if i else None)
          if not i and k in cross:
            p.reference(label, cross[k], k)
        boxes.append(expand(1, area))
        found = True
        break
      if found:
        break
    require(found, "PAPER.CLASH", p.sid, k + " tag does not fit")


def _offsets(a, b, width):
  x, y = a
  u, v = b
  for frac in (0.5, 0.35, 0.65, 0.25, 0.75):
    if y == v:
      if abs(x - u) < width + 2 or min(frac, 1 - frac) * abs(x - u) < width / 2:
        continue
      for dy in (-3.45, 5.1):
        yield x + (u - x) * frac, y + dy
    else:
      if abs(y - v) < 6 or min(frac, 1 - frac) * abs(y - v) < 2.4:
        continue
      for dx in (width / 2 + 3.3, -width / 2 - 3.3):
        yield x + dx, y + (v - y) * frac + 1


def _edge_labels(p, boxes):
  def spans(e):
    return sorted(pairwise(e["points"]), key=lambda xy: -dist(*xy))

  for e in sorted(p.connections, key=lambda e: (dist(*spans(e)[0]), e["id"])):
    key = e["medium"]
    variants = list(dict.fromkeys([key + "   " + e["flow"], key, e["flow"]]))
    for name in variants:
      txt = name + "  [" + e["basis"] + "]"
      h = 2.85
      w = _labelfit(txt, h)
      active = False
      for a, b in spans(e):
        for x, y in _offsets(a, b, w):
          rect = (x - w / 2, y - h * 0.90, x + w / 2, y + h * 0.22)
          if _inside(rect) and not any(overlaps(rect, r) for r in boxes):
            op = p.label(x, y, txt, h, c=MEDIA[key][1], layer="TAG", owner=e["id"])
            op["relation"] = True
            boxes.append(expand(1, bounds(op)))
            active = True
            break
        if active:
          break
      if active:
        break
    if not active:
      raise Invalid("PAPER.CLASH", p.sid, e["id"] + " link label does not fit")


def _limits(p, boxes):
  nodes = {n["id"]: n for n in p.nodes}
  for key in sorted(p.s.get("open", {})):
    tag, pin = key.rsplit(".", 1)
    n = nodes[tag]
    pt = p.endpoint(tag, pin)
    dx, dy = _normal(n, pt)
    x, y = pt
    marker = p.put(circle(x, y, 1.02, w=0.36, c=FINE, fill="#ffffff"), "TAG", tag)
    marker["cut"] = key
    port = n["ports"][pin]
    kind = FIXED.get(p.net.kinds[tag], {}).get(pin, port["kind"].upper())
    title = kind + "  待核"
    w = advance(title) * 2.85
    op = p.label(x + dx * (3 + w / 2), y + dy * 5 + 1.1, title, 2.85, c=FINE, layer="TAG", owner=tag)
    op.update(cut_label=key, field_basis="?")
    require(
      _inside(bounds(op)) and not any(overlaps(bounds(op), r) for r in boxes), "PAPER.CLASH", p.sid, key + " cut label"
    )
    boxes.append(expand(1, bounds(op)))


def _facts(p, boxes):
  tags = p.s.get("fact_tags", [])
  pos = p.edits.get("facts", [])
  require(bool(tags) == bool(pos), "LAYOUT.PIN", p.sid, "fact table needs [left,top,width]")
  if not tags:
    return
  require(isinstance(pos, list) and len(pos) == 3 and all(finite(i) for i in pos), "LAYOUT.PIN", p.sid, "fact table")
  x, y, w = pos
  h = 9 + 8 * len(tags)
  box = (x, y, x + w, y + h)
  require(
    _inside(box) and not any(overlaps(box, other) for other in boxes), "PAPER.CLASH", p.sid, "fact table conflicts"
  )
  boxes.append(expand(2, box))
  p.put(rect(x, y, w, h, w=0.28, c=FINE), "TABLE")
  p.put(rect(x, y, w, 9, w=0.26, c=FINE, fill="#edf2f4"), "TABLE")
  p.label(x + 3, y + 6, "资料摘录    /    仅限所列对象和范围", 3.1, "start", ACCENT, "TABLE", limit=w - 6)
  for i, t in enumerate(tags):
    obj = p.book["objects"][t]
    yy = y + 9 + i * 8
    if i:
      p.put(line((x, yy), (x + w, yy), w=0.20, c=FINE), "TABLE")
    p.put(line((x + 24, yy), (x + 24, yy + 8), w=0.20, c=FINE), "TABLE")
    p.label(
      x + 12, yy + 5, t + "  [" + obj["detail_basis"] + "]", 2.85, "middle", INK, "TABLE", t, limit=21, field="detail"
    )
    p.label(x + 27, yy + 5, obj["detail"], 2.95, "start", INK, "TABLE", t, limit=w - 30, field="detail")


def _schedule(p):
  subj = ["接口或系统", "图示介质与关系", "连接数", "资料 / 推断", "尚需核对的工程边界"]
  rows = [subj]
  for group, limit in p.s["groups"].items():
    idx = {e["id"]: e for e in p.connections if e["section"] == group}
    lines = [idx[a + ">" + b] for a, b, m in p.s["links"] if a + ">" + b in idx]
    supported = sum(e["basis"] != "?" for e in lines)
    names = list(dict.fromkeys(e["flow"] for e in lines))
    rows.append([group, "    ".join(names), len(lines), str(supported) + "  /  " + str(len(lines) - supported), limit])
  p.table(
    205,
    [39 / len(rows)] * len(rows),
    [52, 112, 23, 29, 179],
    rows,
    formats=["start", "start", "middle", "middle", "start"],
  )
  p.note(249, p.s["caption"])


def interface(p):
  _place(p)
  _connect(p)
  count = Counter(e["basis"] == "?" for e in p.connections)
  p.label(
    21,
    38.25,
    "接口核对    /    " + p.s["discipline"] + "     " + p.s.get("zone", ""),
    3.3,
    "start",
    ACCENT,
    "NOTE",
    limit=182,
  )
  p.label(
    404,
    38.25,
    f"连接   {count[False]} 条有据   /   {count[True]} 条推断      [ ? ]  待核     标签 > 图号可跳转",
    3.0,
    "end",
    FINE,
    "NOTE",
  )
  p.put(line((20, 40.6), (405, 40.6), w=0.21, c=FINE), "NOTE")
  boxes = _reserved(p)
  _limits(p, boxes)
  _facts(p, boxes)
  _device_labels(p, boxes)
  _edge_labels(p, boxes)
  _schedule(p)
