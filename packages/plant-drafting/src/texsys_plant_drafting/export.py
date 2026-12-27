"""Vector drawing backends. Printed geometry and CAD instances share paper-space definitions."""

import io
from collections import Counter
from xml.etree import ElementTree as ET

from .catalog import MEDIA, CATALOG, INK, RUST, ACCENT, transform, arc_point
from .scene import advance
from .graph import require


def explode(page, catalog=CATALOG):
  for op in page["items"]:
    if op["op"] != "insert":
      yield op
      continue
    node = page["nodes"][op["index"]]
    for e in catalog[node["kind"]]["primitives"]:
      item = transform(e, node["x"], node["y"], node["flip"])
      if item["op"] == "text":
        item["length"] = advance(item["text"]) * item["h"]
      yield dict(item, owner=node["id"], layer=op["layer"])


def svg(page, *, review=False):
  w, h = page["paper"]
  root = ET.Element(
    "svg",
    xmlns="http://www.w3.org/2000/svg",
    width=f"{w}mm",
    height=f"{h}mm",
    viewBox=f"0 0 {w} {h}",
    **{
      "font-family": "Noto Sans CJK SC,PingFang SC,Microsoft YaHei,sans-serif",
      "data-drawing-number": page["id"],
      "data-profile": page["profile"],
    },
  )
  ET.SubElement(root, "title").text = page["id"] + " " + page["title"]
  ET.SubElement(root, "rect", width=str(w), height=str(h), fill="white")
  provenance = {e["id"]: e.get("basis", page["link_basis"]) for e in page["routes"]} | page["basis"]
  known = set(provenance)
  for op in explode(page):
    key = op["owner"]
    color = op["c"]
    code = op.get("field_basis", provenance.get(key, page["link_basis"]))
    if review and key in known:
      color = ACCENT if code != "?" else RUST
    attrs = {"data-layer": op["layer"], "data-owner": key}
    if op.get("target"):
      attrs["data-sheet"] = op["target"]
      if "locator" in op:
        attrs.update({"data-zone": op["locator"], "data-target": op["target_tag"]})
    if review and key in known:
      attrs["data-basis"] = code
      if op.get("field"):
        attrs["data-field"] = op["field"]
    if review and op["op"] == "text" and op["points"][0] == [403, 19]:
      ET.SubElement(
        root, "text", x="403", y="19", fill=INK, **{"font-size": "3.25", "text-anchor": "end"}
      ).text = "依据审查    /    青色  资料支持    ·    棕色  候选    ·    表内数据另核"
      continue
    points = op["points"]
    x, y = points[0]
    if op["op"] == "text":
      ET.SubElement(
        root,
        "text",
        x=str(x),
        y=str(y),
        fill=color,
        textLength=str(op["length"]),
        lengthAdjust="spacingAndGlyphs",
        **attrs,
        **{"text-anchor": op["align"], "font-size": str(op["h"])},
      ).text = op["text"]
      continue
    fill = op.get("fill")
    if review and key in known and fill == op["c"]:
      fill = color
    style = {"stroke": color, "stroke-width": str(op["w"]), "fill": fill or "none", "stroke-linejoin": "round"}
    if op.get("dash"):
      style["stroke-dasharray"] = op["dash"]
    if op["op"] == "arc":
      a, d, r = op["start"], op["sweep"], op["r"]
      (x0, y0), (x1, y1) = arc_point(op, a), arc_point(op, a + d)
      path = f"M {x0:.6f} {y0:.6f} A {r} {r} 0 {int(abs(d) > 180)} {int(d > 0)} {x1:.6f} {y1:.6f}"
      ET.SubElement(root, "path", d=path, **style, **attrs)
    elif op["op"] == "circle":
      ET.SubElement(root, "circle", cx=str(x), cy=str(y), r=str(op["r"]), **style, **attrs)
    else:
      ET.SubElement(root, "polyline", points=" ".join(f"{a},{b}" for a, b in points), **style, **attrs)
  return ET.tostring(root, encoding="unicode") + "\n"


def cadname(kind, flip):
  return "TX_" + kind.upper().replace("-", "_") + ("_REV" if flip < 0 else "")


def cad(pages):
  import ezdxf
  from ezdxf.enums import TextEntityAlignment as Align
  from ezdxf.colors import rgb2int

  previous = ezdxf.options.write_fixed_meta_data_for_testing
  try:
    ezdxf.options.write_fixed_meta_data_for_testing = True
    doc = ezdxf.new("R2013", units=4)
    doc.styles.add("TX-CN", font="simsun.ttc")
    doc.appids.add("TXSYS")
    dash_map = {
      "1,1": "TX_SENSE",
      "3,1.5": "TX_ANALOG",
      "4,1,1,1": "TX_DIGITAL",
      "5,1,1,1": "TX_BUS",
      "1,1.5": "TX_GRID",
      "1,0.7": "TX_FILTER",
    }
    for pattern, name in dash_map.items():
      lengths = list(map(float, pattern.split(",")))
      doc.linetypes.add(name, pattern=[sum(lengths)] + [(-1) ** i * u for i, u in enumerate(lengths)])
    for key in sorted(set(MEDIA) | {op["layer"] for p in pages for op in p["items"]}):
      doc.layers.add("TX-" + key, color=7, linetype=dash_map.get(MEDIA.get(key, [None] * 4)[3], "Continuous"))

    def entity(space, op, base=297):
      pts = [(x, base - y) for x, y in op["points"]]
      attrs = dict(layer="TX-" + op["layer"] if base else "0")
      attrs["true_color"] = rgb2int(tuple(bytes.fromhex(op["c"][1:])))
      if op["op"] == "text":
        alignment = {"start": Align.LEFT, "middle": Align.CENTER, "end": Align.RIGHT}[op["align"]]
        height = op["h"] * 0.81
        width = op.get("length", advance(op["text"]) * op["h"])
        # A fit alignment makes the paper width stable with CAD font substitution.
        x, y = pts[0]
        lft = x - {"start": 0, "middle": width / 2, "end": width}[op["align"]]
        obj = space.add_text(op["text"], height=height, dxfattribs={**attrs, "style": "TX-CN"})
        obj.set_placement((lft, y), (lft + width, y), align=Align.FIT) if width else obj.set_placement(
          (x, y), align=alignment
        )
      else:
        attrs["lineweight"] = min(
          [13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 100, 120], key=lambda k: abs(k - op["w"] * 100)
        )
        if op.get("dash"):
          attrs["linetype"] = dash_map[op["dash"]]
        if op["op"] == "arc":
          first, delta = op["start"], op["sweep"]
          start, end = -first, -first - delta
          if delta > 0:
            start, end = end, start
          obj = space.add_arc(pts[0], op["r"], start % 360, end % 360, dxfattribs=attrs)
        elif op["op"] == "circle":
          obj = space.add_circle(pts[0], op["r"], dxfattribs=attrs)
          if op.get("fill"):
            hatch = space.add_hatch(dxfattribs=attrs)
            edge = hatch.paths.add_edge_path()
            edge.add_arc(pts[0], op["r"], 0, 360)
            hatch.dxf.true_color = rgb2int(tuple(bytes.fromhex(op["fill"][1:])))
        else:
          closed = pts[-1] == pts[0]
          if op.get("fill") and closed:
            hatch = space.add_hatch(dxfattribs=attrs)
            hatch.paths.add_polyline_path(pts[:-1], is_closed=True)
            hatch.dxf.true_color = rgb2int(tuple(bytes.fromhex(op["fill"][1:])))
          obj = space.add_lwpolyline(pts[:-1] if closed else pts, close=closed, dxfattribs=attrs)
      if op.get("owner"):
        data = [(1000, op["owner"])]
        if op["owner"] in evidence:
          data.append((1000, "BASIS=" + evidence[op["owner"]]))
        if "locator" in op:
          data.extend(
            [(1000, "SHEET=" + op["target"]), (1000, "TAG=" + op["target_tag"]), (1000, "ZONE=" + op["locator"])]
          )
        obj.set_xdata("TXSYS", data)

    made = set()
    doc.layouts.rename("Layout1", pages[0]["id"])
    for ix, page in enumerate(pages):
      evidence = {e["id"]: e["basis"] for e in page["routes"] if "basis" in e}
      lay = doc.layouts.new(page["id"]) if ix else doc.layouts.get(page["id"])
      lay.page_setup(size=tuple(page["paper"]), margins=(0, 0, 0, 0), units="mm")
      faces = {}
      for op in page["items"]:
        if "attribute" in op:
          faces.setdefault(op["owner"], {})[op["attribute"]] = op
      for op in page["items"]:
        if "attribute" in op:
          continue
        if op["op"] != "insert":
          entity(lay, op)
          continue
        n = page["nodes"][op["index"]]
        key = cadname(n["kind"], n["flip"])
        data = CATALOG[n["kind"]]
        if key not in made:
          block = doc.blocks.new(key)
          for prim in data["primitives"]:
            entity(block, transform(prim, 0, 0, n["flip"]), 0)
          for field in ("TAG", "KIND", "NAME", "BASIS", "SHEET"):
            block.add_attdef(field, (0, 0), height=2.5, dxfattribs={"flags": 1, "style": "TX-CN"})
          for tag, face in faces.get(n["id"], {}).items():
            y = n["y"] - face["points"][0][1]
            block.add_attdef(
              tag,
              (0, y),
              height=face["h"] * 0.81,
              dxfattribs={"style": "TX-CN", "true_color": rgb2int(tuple(bytes.fromhex(face["c"][1:])))},
            )
          for pid, port in data["ports"].items():
            block.add_attdef(
              "PORT_" + pid.upper(),
              (port["x"] * n["flip"], -port["y"]),
              height=2.5,
              dxfattribs={"flags": 1, "style": "TX-CN"},
            )
          made.add(key)
        ref = lay.add_blockref(key, (n["x"], 297 - n["y"]), dxfattribs={"layer": "TX-DEVICE"})
        ref.add_auto_attribs(
          {
            "TAG": n["id"],
            "KIND": n["kind"],
            "NAME": n["name"],
            "BASIS": n["basis"],
            "SHEET": page["id"],
            **{tag: face["text"] for tag, face in faces.get(n["id"], {}).items()},
            **{"PORT_" + pid.upper(): p["kind"] + "/" + p["direction"] for pid, p in n["ports"].items()},
          }
        )
        # Inscribed letters travel with the INSERT when users move or copy the instrument.
        for tag, face in faces.get(n["id"], {}).items():
          label = ref.get_attrib(tag)
          label.dxf.height = face["h"] * 0.81
          if "locator" in face:
            label.set_xdata(
              "TXSYS",
              [
                (1000, face["owner"]),
                (1000, "SHEET=" + face["target"]),
                (1000, "TAG=" + face["target_tag"]),
                (1000, "ZONE=" + face["locator"]),
              ],
            )
          x, y = face["points"][0]
          r = face["length"] / 2
          label.set_placement((x - r, 297 - y), (x + r, 297 - y), align=Align.FIT)
    # Geometry is in paper layouts. Open the first populated layout at its print view.
    doc.layouts.set_active_layout(pages[0]["id"])
    doc.header["$TILEMODE"] = 0
    doc.header["$LWDISPLAY"] = 1
    # ezdxf discovers additional CLASS records by iterating a set at write time.
    # Register them in a defined order so fresh interpreter processes agree.
    for name in sorted(doc.entitydb.dxf_types_in_use()):
      doc.classes.add_class(name)
    buf = io.StringIO()
    doc.write(buf)
    buf.seek(0)
    check = ezdxf.read(buf)
    require(
      not check.header["$TILEMODE"] and check.layouts.active_layout().name == pages[0]["id"],
      "CAD.REUSE",
      "DXF",
      "empty start view",
    )
    audit = check.audit()
    require(not audit.fixes and not audit.errors, "CAD.REUSE", "DXF", "read-back repaired entities")
    for page in pages:
      expected = Counter((n["id"], n["kind"]) for n in page["nodes"])
      saved = check.layouts.get(page["id"])
      actual = Counter((r.get_attrib_text("TAG"), r.get_attrib_text("KIND")) for r in saved.query("INSERT"))
      require(expected == actual, "CAD.REUSE", page["id"], "attribute loss")
      faces = {(op["owner"], op["attribute"]): op["text"] for op in page["items"] if "attribute" in op}
      visible = {
        (r.get_attrib_text("TAG"), att.dxf.tag): att.dxf.text
        for r in saved.query("INSERT")
        for att in r.attribs
        if not att.is_invisible
      }
      require(faces == visible, "CAD.REUSE", page["id"], "loop inscription loss")
    return buf.getvalue()
  finally:
    ezdxf.options.write_fixed_meta_data_for_testing = previous
