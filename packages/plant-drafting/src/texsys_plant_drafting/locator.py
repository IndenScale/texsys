"""Printed A3 grid references resolved from the final insert or first network contact."""

import csv
from io import StringIO
from math import floor

from .graph import tag_of, require


def zone(x, y):
  """A..F from top to bottom and 1..8 from left to right. An interior tick belongs to the next cell."""
  require(15 <= x <= 410 and 10 <= y <= 287, "BOOK.ZONE", "paper", f"outside frame: {x} {y}")
  return chr(65 + min(5, floor((y - 10) * 6 / 277 + 1e-9))) + str(1 + min(7, floor((x - 15) * 8 / 395 + 1e-9)))


def locate(book, pages):
  result = {}
  for s, page in zip(book["sheets"], pages, strict=True):
    if s["profile"] == "LEGEND":
      continue
    tags = tag_of(s)
    points = {n["id"]: (n["x"], n["y"], "插入点") for n in page["nodes"] if n["id"] in tags}
    if s["profile"] == "BFD":
      for o in page["items"]:
        if o["owner"] in tags and o["op"] == "line" and len(o["points"]) == 5:
          (x, y), _, (u, v), _, _ = o["points"]
          points[o["owner"]] = ((x + u) / 2, (y + v) / 2, "功能框")
    # A bus or header spans several zones. Locate a reproducible true wire endpoint, never the caption.
    contacts = {}
    for r in page["routes"]:
      for end, n in (("src", 0), ("dst", -1)):
        if r[end] in tags:
          contacts.setdefault(r[end], []).append(tuple(r["points"][n]))
    for t in tags - points.keys():
      require(contacts.get(t), "BOOK.ZONE", s["id"], f"{t} has no plotted anchor")
      points[t] = (*min(contacts[t], key=lambda xy: (xy[1], xy[0])), "首接点")
    for tag, (x, y, mode) in sorted(points.items()):
      result[s["id"], tag] = (zone(x, y), x, y, mode)
  return result


def address(directory, ref, tag):
  if directory is None or ref is None:
    return ref
  require((ref, tag) in directory, "BOOK.ZONE", str(ref), str(tag) + " is not plotted")
  return ref + " " + directory[ref, tag][0]


def verify_locations(book, pages):
  from .scene import bounds

  lookup = locate(book, pages)
  for sheet, p in zip(book["sheets"], pages, strict=True):
    links = p["refs"][len(sheet.get("refs", [])) :]
    items = [t for t in p["items"] if t.get("target")]
    require(len(links) == len(items), "BOOK.ZONE", p["id"], "missing object link")
    for ref in links:
      sid, tag = ref["to"], ref["tag"]
      label = address(lookup, sid, tag)
      grid, x, y, _ = lookup[sid, tag]
      labels = [
        o
        for o in items
        if o.get("target") == sid
        and o.get("target_tag") == tag
        and o.get("locator") == grid
        and tuple(ref["box"]) == bounds(o)
      ]
      expected = [max(0, round(x - 65, 3)), max(0, round(y - 45, 3))]
      require(
        ref.get("zone") == grid
        and ref.get("destination") == expected
        and len(labels) == 1
        and labels[0]["text"].endswith(label),
        "BOOK.ZONE",
        p["id"],
        "stale locator " + label + " " + tag,
      )
      items.remove(labels[0])
  return lookup


def location_csv(book, pages):
  result = StringIO()
  out = csv.writer(result, lineterminator="\n")
  out.writerow(
    ["版次", "图号", "分区", "图上位号", "对应对象", "名称", "功能依据", "定位基准", "纸面 X mm", "纸面 Y mm"]
  )
  directory = locate(book, pages)
  for s in book["sheets"]:
    aliases = {v: k for k, v in s.get("origin", {}).get("alias", {}).items()}
    for tag in sorted(tag_of(s)):
      obj = book["objects"][tag]
      key, x, y, kind = directory[s["id"], tag]
      out.writerow(
        [
          book["revision"],
          s["id"],
          key,
          tag,
          aliases.get(tag, tag),
          obj["name"],
          obj["basis"],
          kind,
          f"{x:.4f}",
          f"{y:.4f}",
        ]
      )
  return "\ufeff" + result.getvalue()
