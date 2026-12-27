"""Review projected geometry against model edges, physical ports, paper and references."""

from collections import Counter
from itertools import combinations, pairwise
from math import dist
from texsys_diagram import check_document
from .locator import address, verify_locations
from .graph import PROCESS, require, Network, tag_of, check_book, RULES
from .interfaces import expected_kind as interface_port
from .catalog import CATALOG, MEDIA, inscription
from .registers import register_lines
from .scene import advance, bounds, expand, spanbox, overlaps, symbol_box


def hit(a, b, c, d):
  if a[0] == b[0]:
    a, b, c, d = c, d, a, b
  return (
    a[1] == b[1]
    and c[0] == d[0]
    and min(a[0], b[0]) < c[0] < max(a[0], b[0])
    and min(c[1], d[1]) < a[1] < max(c[1], d[1])
  )


def on_line(pt, pts):
  x, y = pt
  return any(
    min(a[0], b[0]) - 0.005 <= x <= max(a[0], b[0]) + 0.005
    and min(a[1], b[1]) - 0.005 <= y <= max(a[1], b[1]) + 0.005
    and (a[0] == b[0] or a[1] == b[1])
    for a, b in pairwise(pts)
  )


def implicit_anchors(page, net):
  headers = [o["points"] for o in page["items"] if o["op"] == "line" and o["layer"] == "HEADER" and o["w"] >= 0.8]
  locations = {}
  if net.profile in PROCESS:
    require(len(headers) == 2, "PAPER.PORT", net.sid, "header line count")
    locations.update(zip(net.headers, sorted(headers, key=lambda h: h[0][0]), strict=True))
  if net.profile == "SLD":
    require(len(headers) == 1, "PAPER.PORT", net.sid, "bus line count")
    locations[net.bus] = headers[0]
    if net.transfer:
      for path, x in zip(net.transfer, [30, 106], strict=True):
        if net.kinds[path[0]] == "grid":
          locations[path[0]] = [(x, 42), (x, 42)]
    if net.kinds[net.incoming[0]] == "grid":
      locations[net.incoming[0]] = [(43, 42), (43, 42)]
  if net.profile == "BFD":
    for o in page["items"]:
      if o["op"] == "line" and o["owner"] in net.nodes and len(o["points"]) == 5:
        locations[o["owner"]] = o["points"]
    require(locations.keys() == net.nodes, "PAPER.PORT", net.sid, "functional boundary")
  for edge in page["routes"]:
    locations[edge["src"] + ":" + edge["dst"]] = edge["points"]
  return locations


def check_page(page, net, directory=None):
  sid = net.sid
  nodes = {n["id"]: n for n in page["nodes"]}
  require(len(nodes) == len(page["nodes"]), "BOOK.ID", sid, "duplicate insert")
  expected = Counter((a, b, m) for (a, b), m in net.links.items())
  expected.update((a + ":" + b, t, "SENSE") for a, b, t in net.sheet.get("taps", []))
  routes = page["routes"]
  anchors = implicit_anchors(page, net)
  require(
    Counter((e["src"], e["dst"], e["medium"]) for e in routes) == expected,
    "LINK.END",
    sid,
    "projection differs from graph",
  )
  if net.profile == "PID":
    for e in routes:
      if e["medium"] != "SENSE":
        continue
      tag, port = net.takeoffs[tuple(e["src"].split(":"))]
      require(
        e["ports"] == ["tap", port] and e["dst"] == tag and e["role"] == "tap",
        "PID.DP" if port != "tap" else "PID.TAP",
        sid,
        e["id"],
      )
      if port != "tap":
        marks = [m for m in page["items"] if m.get("takeoff") == e["id"]]
        require(
          len(marks) == 1
          and marks[0].get("text") == {"high": "H", "low": "L"}[port]
          and marks[0]["owner"] == tag
          and dist(marks[0]["points"][0], e["points"][0]) <= 6.5,
          "PID.DP",
          sid,
          tag + " missing polarity",
        )
  if "edge_basis" in net.sheet:
    actual = {e["id"]: e.get("basis") for e in routes}
    require(actual == net.sheet["edge_basis"], "BOOK.SOURCE", sid, "incorrect per-edge provenance")
  if net.profile == "INTERFACE":
    require({k: n["kind"] for k, n in nodes.items()} == net.kinds, "LINK.PORT", sid, "open interface symbols")
    for k, n in nodes.items():
      require(n["basis"] == net.objects[k]["basis"] and n["name"] == net.objects[k]["name"], "BOOK.SOURCE", sid, k)
    cuts = set(net.sheet.get("open", {}))
    for label in ("cut", "cut_label"):
      markers = [v[label] for v in page["items"] if label in v]
      require(Counter(markers) == Counter(cuts), "MAP.CUT", sid, "missing or duplicate open terminal")
    for op in page["items"]:
      if "cut" in op:
        t, k = op["cut"].rsplit(".", 1)
        pin = nodes[t]["ports"][k]
        require(
          op["op"] == "circle" and dist(op["points"][0], (pin["x"], pin["y"])) < 0.005, "PAPER.PORT", sid, op["cut"]
        )
    for tag in net.sheet.get("fact_tags", []):
      obj = net.objects[tag]
      values = [op for op in page["items"] if op.get("field") == "detail" and op["owner"] == tag]
      require(
        [v["text"] for v in values] == [tag + "  [" + obj["detail_basis"] + "]", obj["detail"]]
        and all(v["field_basis"] == obj["detail_basis"] for v in values),
        "BOOK.SOURCE",
        sid,
        tag + " scope note",
      )
    for edge in routes:
      rel = net.sheet["contracts"][edge["id"]]
      require(
        edge["ports"] == rel["ports"]
        and edge.get("section") == rel["group"]
        and edge.get("flow") == rel["flow"]
        and edge.get("arrow")
        and not edge["reverse"],
        "MAP.CUT",
        sid,
        edge["id"],
      )
      labels = [t["text"] for t in page["items"] if t.get("relation") and t["owner"] == edge["id"]]
      require(
        len(labels) == 1
        and labels[0]
        in {
          x + "  [" + edge["basis"] + "]" for x in [edge["medium"], rel["flow"], edge["medium"] + "   " + rel["flow"]]
        },
        "BOOK.SOURCE",
        sid,
        edge["id"] + " missing relation caption",
      )
  if net.profile in PROCESS | {"SLD", "CTRL", "LIQUID"}:
    expected_kinds = {i: k for i, k in net.kinds.items() if k not in {"bus", "header", "grid"}}
    require({i: n["kind"] for i, n in nodes.items()} == expected_kinds, "LINK.PORT", sid, "symbol mismatch")
  if net.profile == "LEGEND":
    require(
      Counter(o["kind"] for o in nodes.values()) == Counter(net.sheet["symbols"]), "LEGEND.COVER", sid, "missing symbol"
    )
  rects = {k: symbol_box(n) for k, n in nodes.items()}
  for k, v in rects.items():
    require(v[0] >= 15 and v[1] >= 31 and v[2] <= 410 and v[3] <= 252, "PAPER.CLASH", sid, k)
  for (a, x), (b, y) in combinations(rects.items(), 2):
    require(not overlaps(expand(0.4, x), y), "PAPER.CLASH", sid, f"blocks {a}, {b}")
  segs = []
  port_graph = {}
  for id, item in nodes.items():
    x, y, u, v = rects[id]
    port_graph[id] = dict(id=id, semantic_ref=id, x=x, y=y, width=u - x, height=v - y, ports=[])
  verified = []
  for e in routes:
    a, b = e["src"], e["dst"]
    pts = e["points"]
    emitted = [op for op in page["items"] if op["op"] == "line" and op["owner"] == e["id"] and not op.get("fill")]
    require(
      len(emitted) == 1
      and emitted[0]["layer"] == e["medium"]
      and list(map(list, pts)) == list(map(list, emitted[0]["points"])),
      "PAPER.PORT",
      sid,
      e["id"] + " drawn path differs from declared path",
    )
    both = True
    pair = []
    for tag, port, point in zip([a, b], e["ports"], [pts[0], pts[-1]], strict=True):
      if tag not in nodes:
        both = False
        target = anchors.get(tag)
        require(target and on_line(point, target), "PAPER.PORT", sid, e["id"] + " missing header, boundary or takeoff")
        if net.profile == "BFD":
          require(
            abs(point[0] - target[1 if tag == a else 0][0]) < 0.005,
            "PAPER.PORT",
            sid,
            e["id"] + " functional direction",
          )
        continue
      node = nodes[tag]
      spec = CATALOG[node["kind"]]["ports"].get(port)
      require(spec, "LINK.PORT", sid, tag + "." + port)
      expected_kind = "water" if net.profile in PROCESS else "ac" if net.profile == "SLD" else "signal"
      if net.profile == "INTERFACE":
        expected_kind = interface_port(node["kind"], e["medium"])
      if net.profile == "LIQUID":
        expected_kind = e["medium"].split("-")[0].lower()
      require(
        spec["kind"] == ("sense" if e["medium"] == "SENSE" else expected_kind)
        and spec["direction"] == ("out" if tag == a else "in"),
        "LINK.PORT",
        sid,
        tag + "." + port + " medium or direction",
      )
      x = node["x"] + node["flip"] * spec["x"]
      y = node["y"] + spec["y"]
      require(dist(point, [x, y]) < 0.005, "PAPER.PORT", sid, e["id"] + " shifted end")
      ref = tag + "." + port
      pair.append(ref)
      record = port_graph[tag]
      record["ports"].append(
        dict(
          id=ref,
          semantic_ref=ref,
          kind=e["medium"],
          direction=spec["direction"],
          x=min(record["width"], max(0, x - record["x"])),
          y=min(record["height"], max(0, y - record["y"])),
        )
      )
    if both:
      verified.append(
        dict(
          id=e["id"],
          source=pair[0],
          target=pair[1],
          medium=e["medium"],
          semantic_ref=e["id"],
          points=[dict(x=x, y=y) for x, y in pts],
        )
      )
    if net.profile == "BFD":
      for tag in net.nodes:
        card = expand(-0.15, spanbox(anchors[tag][0], anchors[tag][2]))
        require(
          not any(overlaps(expand(0.04, spanbox(x, y)), card) for x, y in pairwise(pts)),
          "PAPER.CLASH",
          sid,
          e["id"] + " through " + tag,
        )
    for x, y in pairwise(pts):
      require((x[0] == y[0]) != (x[1] == y[1]), "PAPER.PORT", sid, e["id"] + " diagonal or zero segment")
      segs.append((x, y, e["id"]))
      for key, box in rects.items():
        require(
          not overlaps(expand(0.045, spanbox(x, y)), expand(-0.09, box)),
          "PAPER.CLASH",
          sid,
          f"line {e['id']} through {key}",
        )
  # Shared TexSys diagram contract for device-to-device edges. Headers, junction dots
  # and external terminals have their own engineering checks below.
  doc = dict(
    nodes=list(port_graph.values()),
    edges=verified,
    expected_projection=dict(
      nodes=sorted(port_graph),
      ports=sorted(
        (p["id"], p["semantic_ref"], p["kind"], p["direction"]) for n in port_graph.values() for p in n["ports"]
      ),
      edges=sorted((e["semantic_ref"], e["source"], e["target"]) for e in verified),
    ),
  )
  findings = check_document(doc)
  require(not findings, "PAPER.PORT", sid, str(findings[:2]))
  for (a, b, tag), (c, d, other) in combinations(segs, 2):
    require(
      not hit(a, b, c, d)
      and not overlaps(expand(0.04, spanbox(a, b)), expand(0.04, spanbox(c, d)))
      or any(dist(x, y) < 0.005 for x in (a, b) for y in (c, d))
      or (tag.split(">")[0].replace(":", ">") == other or other.split(">")[0].replace(":", ">") == tag),
      "PAPER.CLASH",
      sid,
      f"crossing or coincidence {tag}, {other}",
    )
  labels = [(op, bounds(op)) for op in page["items"] if op["op"] == "text"]
  for op in page["items"]:
    if op["op"] != "line" or op["layer"] not in ("ZONE", "HEADER"):
      continue
    for a, b in pairwise(op["points"]):
      box = expand(0.25 + op["w"] / 2, spanbox(a, b))
      for k, r in rects.items():
        require(not overlaps(r, box), "PAPER.CLASH", sid, f"{op['layer']} through {k}")
      for lab, r in labels:
        require(not overlaps(r, box), "PAPER.CLASH", sid, f"{op['layer']} through {lab['text']}")
  faces = {
    (t, key): value
    for t, n in nodes.items()
    for key, value in inscription(
      n["kind"], t, n if net.profile == "INTERFACE" else None, address(directory, net.sheet.get("cross", {}).get(t), t)
    ).items()
  }
  for op, box in labels:
    if "attribute" in op:
      own = op["owner"]
      expected = faces.pop((own, op["attribute"]), None)
      require(expected is not None, "PAPER.FACE", sid, own)
      value, dy, height, limit = expected
      node = nodes[own]
      require(
        op["text"] == value
        and op["align"] == "middle"
        and op["layer"] == "DEVICE"
        and dist(op["points"][0], (node["x"], node["y"] + dy)) < 0.001
        and abs(op["h"] - min(height, limit / advance(value))) < 0.001
        and abs(op["length"] - advance(value) * op["h"]) < 0.001,
        "PAPER.FACE",
        sid,
        own,
      )
    t = op["text"]
    require(op["h"] >= 2.45 and box[0] >= 4 and box[1] >= 2 and box[2] <= 416 and box[3] <= 295, "PAPER.TYPE", sid, t)
    for k, r in rects.items():
      if "attribute" in op and k == op["owner"]:
        continue
      require(not overlaps(expand(0.25, box), r), "PAPER.CLASH", sid, f"text {t} against {k}")
    for a, b, tag in segs:
      require(not overlaps(expand(0.35, box), expand(0.17, spanbox(a, b))), "PAPER.CLASH", sid, f"text {t} over {tag}")
  require(not faces, "PAPER.FACE", sid, f"missing markings {sorted(faces)}")
  for (a, r), (b, q) in combinations(labels, 2):
    require(not overlaps(expand(0.15, q), r), "PAPER.CLASH", sid, f"text {a['text']} and {b['text']}")
  return dict(
    sheet=sid,
    profile=net.profile,
    objects=len(nodes),
    links=len(routes),
    text=len(labels),
    min_em_mm=round(min(t["h"] for t, _ in labels), 2),
    geometry="pass",
    status="indeterminate" if net.alerts else "pass",
    open_items=net.alerts,
  )


def review(book, pages):
  index = check_book(book)
  require(list(index) == [p["id"] for p in pages], "BOOK.ID", "book", "sheet mismatch")
  result = []
  directory = verify_locations(book, pages) if book.get("grid_refs") else None
  for page in pages:
    if page["profile"] == "LEGEND":
      samples = [o for o in page["items"] if "sample" in o]
      require(
        [o["sample"] for o in samples] == register_lines(book)
        and all(
          (op["c"], op["w"], op["dash"]) == MEDIA[op["sample"]][1:] and op["layer"] == op["sample"] for op in samples
        ),
        "LEGEND.MEDIA",
        page["id"],
        "missing or incorrect pen",
      )
    net = Network(book, index[page["id"]])
    result.append(check_page(page, net, directory))
  used = {t for s in book["sheets"] for t in tag_of(s) if book["objects"][t].get("schedule", False)}
  listed = [tag for s in book["sheets"] if s["profile"] == "LIST" for tag in s["tags"]]
  require(Counter(listed) == Counter(used), "LIST.COVER", "schedule", "object list missing or repeated")
  return dict(version="plant-review-7", checks=result, rule_catalog=RULES, engineering_acceptance="indeterminate")
