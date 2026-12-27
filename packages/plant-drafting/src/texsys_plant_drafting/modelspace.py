"""One editable DXF array with named views, plotted through locked A3 viewports."""

import csv
import io
from math import ceil, sqrt

from .graph import require

FRAME = "TX-VIEWPORT"
STOCK = (420, 297)
GAP = 30
COLUMNS = (
  "图号",
  "命名视图",
  "左下 X mm",
  "左下 Y mm",
  "右上 X mm",
  "右上 Y mm",
  "比例",
  "图元数",
  "图块数",
  "属性数",
  "端口数",
)


def _assert(condition, where, info):
  require(condition, "CAD.MODEL", where, info)


def _cells(book):
  # Top left is the first sheet. Positive model y points up. Anchor the
  # whole array in quadrant I; distinct sheets never share clipping edges.
  cols = ceil(sqrt(len(book)))
  rows = ceil(len(book) / cols)
  for i, page in enumerate(book):
    _assert(tuple(page["paper"]) == STOCK, page["id"], "A3 landscape required")
    y, x = divmod(i, cols)
    yield page["id"], x * (STOCK[0] + GAP), (rows - 1 - y) * (STOCK[1] + GAP)


def _signature(item, x=0, y=0):
  """Compare semantic group codes in local sheet coordinates, including INSERT sub-entities."""
  from ezdxf.lldxf.tagwriter import TagCollector

  normalized = item.copy()
  normalized.discard_xdata("TXPAGE")
  # Normalize *both* with the same translation API. A zero length shift
  # can materialize default z or extrusion fields on an LWPOLYLINE.
  normalized.translate(-x, -y, 0)
  return tuple(
    (t.code, round(t.value, 6) if type(t.value) is float else t.value)
    for t in TagCollector.dxftags(normalized)
    if t.code != 67
  )


def _check_view(doc, key, x, y):
  from ezdxf.lldxf.const import (
    VSF_VIEWPORT_ZOOM_LOCKING,
    VSF_TURN_VIEWPORT_OFF,
    VSF_PERSPECTIVE_MODE,
    VSF_NON_RECTANGULAR_CLIPPING,
  )

  paper = doc.layouts.get(key)
  windows = [ent for ent in paper.query("VIEWPORT") if ent.dxf.id > 1]
  _assert(len(paper) == 2 and len(windows) == 1 and len(paper.query("VIEWPORT")) == 2, key, "one window only")
  vp = windows[0].dxf
  view = doc.views.get(key).dxf
  w, h = STOCK
  center = (x + w / 2, y + h / 2, 0)
  _assert(
    vp.layer == FRAME
    and vp.status > 0
    and vp.flags & VSF_VIEWPORT_ZOOM_LOCKING
    and not vp.flags & (VSF_TURN_VIEWPORT_OFF | VSF_PERSPECTIVE_MODE | VSF_NON_RECTANGULAR_CLIPPING)
    and not windows[0].frozen_layers
    and (vp.width, vp.height) == STOCK
    and vp.view_height == h
    and vp.center == (w / 2, h / 2, 0)
    and vp.view_center_point == center
    and vp.view_target_point == (0, 0, 0)
    and vp.view_direction_vector == (0, 0, 1)
    and not vp.view_twist_angle
    and view.center == center
    and view.direction == (0, 0, 1)
    and view.target == (0, 0, 0)
    and not view.view_twist
    and view.width >= w
    and view.height >= h,
    key,
    "view must show this sheet at 1:1",
  )


def validate(paper, doc, pages):
  """Require every entity, attribute, locator, symbol definition and window to survive read-back."""
  faults = doc.audit()
  _assert(not faults.fixes and not faults.errors, "DXF", "repairs required")
  _assert(
    doc.header["$TILEMODE"] == 1 and doc.units == 4 and not doc.layers.get(FRAME).dxf.plot,
    "DXF",
    "expected model start in mm with non-plotting window frames",
  )
  keys = [p["id"] for p in pages]
  _assert(
    [s.name for s in doc.layouts if not s.is_modelspace] == keys
    and sorted(v.dxf.name for v in doc.views) == sorted(keys),
    "DXF",
    "sheet or named view list",
  )
  for layer in paper.layers:
    name = layer.dxf.name
    _assert(name in doc.layers, "DXF", "missing layer " + name)
    actual = doc.layers.get(name).dxf
    _assert(
      all(
        getattr(layer.dxf, k) == getattr(actual, k)
        for k in ("linetype", "color", "lineweight", "flags", "plot", "true_color")
      ),
      name,
      "layer state",
    )
  for part in paper.blocks:
    if not part.name.startswith("TX_"):
      continue
    _assert(
      part.name in doc.blocks and tuple(map(_signature, part)) == tuple(map(_signature, doc.blocks[part.name])),
      part.name,
      "symbol definition",
    )
  msp = doc.modelspace()
  stream = iter(msp)
  result = []
  for key, x, y in _cells(pages):
    _check_view(doc, key, x, y)
    counts = [0] * 4
    for raw in paper.layouts.get(key):
      if raw.dxftype() == "VIEWPORT":
        continue
      item = next(stream, None)
      _assert(
        item is not None
        and item.dxftype() == raw.dxftype()
        and item.dxf.handle == raw.dxf.handle
        and not item.dxf.paperspace
        and item.dxf.owner == msp.layout_key
        and item.has_xdata("TXPAGE")
        and item.get_xdata("TXPAGE") == [(1000, key)]
        and _signature(raw) == _signature(item, x, y),
        key,
        f"model entity or attributes differ at {raw.dxf.handle}",
      )
      counts[0] += 1
      if item.dxftype() == "INSERT":
        _assert(
          all(not a.dxf.paperspace and a.dxf.owner == item.dxf.handle for a in item.attribs), key, "attribute owner"
        )
        counts[1] += 1
        counts[2] += len(item.attribs)
        counts[3] += sum(a.dxf.tag.startswith("PORT_") for a in item.attribs)
    result.append([key, key, x, y, x + STOCK[0], y + STOCK[1], "1:1", *counts])
  _assert(next(stream, None) is None, "DXF", "extra model entities")
  xmax, ymax = max(r[4] for r in result), max(r[5] for r in result)
  active = doc.viewports.get("*Active")
  _assert(
    doc.header["$EXTMIN"] == (0, 0, 0)
    and doc.header["$EXTMAX"] == (xmax, ymax, 0)
    and doc.header["$LIMMIN"] == (0, 0)
    and doc.header["$LIMMAX"] == (xmax, ymax)
    and len(active) == 1
    and active[0].dxf.center == (xmax / 2, ymax / 2, 0)
    and active[0].dxf.height >= max(ymax, xmax * 0.85),
    "DXF",
    "incomplete start view",
  )
  return result


def modelspace(source, pages):
  """Project the verified paper drawing. Only the model entities own geometry in this edition."""
  import ezdxf
  from ezdxf.lldxf.const import VSF_VIEWPORT_ZOOM_LOCKING, VSF_CURRENTLY_ALWAYS_ENABLED

  doc = ezdxf.read(io.StringIO(source))
  msp = doc.modelspace()
  _assert(pages and not len(msp) and not len(doc.views), "DXF", "unexpected source geometry")
  doc.appids.add("TXPAGE")
  doc.layers.add(FRAME, plot=False)
  w, h = STOCK
  right = top = 0
  for key, x, y in _cells(pages):
    lay = doc.layouts.get(key)
    for entity in list(lay):
      if entity.dxftype() == "VIEWPORT":
        continue
      lay.move_to_layout(entity, msp)
      entity.translate(x, y, 0)
      entity.set_xdata("TXPAGE", [(1000, key)])
    c = x + w / 2, y + h / 2
    lay.add_viewport(
      (w / 2, h / 2),
      STOCK,
      c,
      h,
      dxfattribs={"layer": FRAME, "flags": VSF_VIEWPORT_ZOOM_LOCKING | VSF_CURRENTLY_ALWAYS_ENABLED},
    )
    doc.views.new(
      key, dxfattribs={"center": c, "height": h + 16, "width": w + 16, "target": (0, 0, 0), "direction": (0, 0, 1)}
    )
    right, top = max(right, x + w), max(top, y + h)
  msp.reset_extents((0, 0, 0), (right, top, 0))
  msp.reset_limits((0, 0), (right, top))
  doc.set_modelspace_vport(max(top, right * 0.85) * 1.1, center=(right / 2, top / 2))
  # The library skips $EXTMIN when its value is the zero vector.
  doc.header["$EXTMIN"], doc.header["$EXTMAX"] = (0, 0, 0), (right, top, 0)
  doc.header["$TILEMODE"] = 1
  stream = io.StringIO()
  old = ezdxf.options.write_fixed_meta_data_for_testing
  try:
    ezdxf.options.write_fixed_meta_data_for_testing = True
    for name in sorted(doc.entitydb.dxf_types_in_use()):
      doc.classes.add_class(name)
    doc.write(stream)
  finally:
    ezdxf.options.write_fixed_meta_data_for_testing = old
  stream.seek(0)
  rows = validate(ezdxf.read(io.StringIO(source)), ezdxf.read(stream), pages)
  index = io.StringIO()
  csv.writer(index, lineterminator="\n").writerows([COLUMNS, *rows])
  return stream.getvalue(), "\ufeff" + index.getvalue()
