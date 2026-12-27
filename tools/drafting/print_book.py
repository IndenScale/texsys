"""Headless A3 plotting from the locked scene output. No design, layout, or geometry imports."""

import argparse
from itertools import pairwise
from math import ceil, cos, floor, radians, sin, tan
from hashlib import sha256
import json
from pathlib import Path
import re

import pymupdf as pdf

MM = 72 / 25.4
CJK = pdf.Font("china-s")
LATIN = pdf.Font("helv")
HEAVY = pdf.Font("hebo")


def rgb(c):
  return tuple(n / 255 for n in bytes.fromhex(c[1:]))


def flattened(scene, page):
  for op in page["items"]:
    if op["op"] != "insert":
      yield op
      continue
    node = page["nodes"][op["index"]]
    for atom in scene["catalog"][node["kind"]]["primitives"]:
      if atom["op"] == "arc" and node["flip"] == -1:
        atom = {**atom, "start": (180 - atom["start"]) % 360, "sweep": -atom["sweep"]}
      yield {**atom, "points": [[node["x"] + node["flip"] * x, node["y"] + y] for x, y in atom["points"]]}


def draw_arc(shape, center, item):
  # PDF has Beziers, no circular primitive. Split on 45 degree rays so every
  # cardinal extreme is an endpoint, with matching tangents at all joins.
  a = item["start"]
  b = a + item["sweep"]
  lo, hi = sorted((a, b))
  angles = [lo, *[45 * k for k in range(floor(lo / 45) + 1, ceil(hi / 45))], hi]
  if a > b:
    angles.reverse()
  r = item["r"] * MM

  def point(t, tangent=0):
    return pdf.Point(center.x + r * (cos(t) - tangent * sin(t)), center.y + r * (sin(t) + tangent * cos(t)))

  for t, u in pairwise(map(radians, angles)):
    k = 4 * tan((u - t) / 4) / 3
    shape.draw_bezier(point(t), point(t, k), point(u, -k), point(u))


def plot_label(page, item, pt):
  txt = item["text"]
  h = item["h"] * MM
  bold = item["h"] > 3.8
  chunks = []
  for part in re.findall(r"[\x20-\x7e]+|[^\x20-\x7e]+", txt):
    font = (HEAVY if bold else LATIN) if part.isascii() else CJK
    if not all(font.has_glyph(ord(c)) for c in part):
      raise ValueError("missing glyph: " + part)
    chunks.append((font, part, font.text_length(part, fontsize=h)))
  natural = sum(chunk[2] for chunk in chunks)
  width = item.get("length", natural / MM) * MM
  if not natural:
    raise ValueError("empty run")
  anchor = pdf.Point(pt.x - {"middle": 0.5, "start": 0, "end": 1}[item["align"]] * width, pt.y)
  pos = pdf.Point(anchor)
  writer = pdf.TextWriter(page.rect)
  for font, part, span in chunks:
    writer.append(pos, part, font=font, fontsize=h)
    pos.x += span
  writer.write_text(page, color=rgb(item["c"]), morph=(anchor, pdf.Matrix(width / natural, 1)))


def plot(scene):
  book = pdf.open()
  toc = []
  ids = [s["id"] for s in scene["pages"]]
  for n, sheet in enumerate(scene["pages"], 1):
    w, h = sheet["paper"]
    p = book.new_page(width=w * MM, height=h * MM)
    toc.append([1, sheet["id"] + "    " + sheet["title"], n])
    for item in flattened(scene, sheet):
      pts = [pdf.Point(x * MM, y * MM) for x, y in item["points"]]
      if item["op"] == "text":
        plot_label(p, item, pts[0])
        continue
      shape = p.new_shape()
      if item["op"] == "arc":
        draw_arc(shape, pts[0], item)
      elif item["op"] == "circle":
        shape.draw_circle(pts[0], item["r"] * MM)
      elif item["op"] == "line":
        shape.draw_polyline(pts)
      else:
        raise ValueError(item["op"])
      dash = item.get("dash")
      if dash:
        dash = "[" + " ".join(f"{float(k) * MM:.3f}" for k in dash.split(",")) + "] 0"
      shape.finish(
        color=rgb(item["c"]),
        fill=rgb(item["fill"]) if item.get("fill") else None,
        dashes=dash or None,
        closePath=False,
        lineJoin=1,
        width=item["w"] * MM,
      )
      shape.commit()
  book.set_toc(toc)
  for page, sheet in zip(book, scene["pages"], strict=True):
    for item in sheet["refs"]:
      page.insert_link(
        dict(
          kind=pdf.LINK_GOTO,
          **{"from": pdf.Rect(*[v * MM for v in item["box"]])},
          page=ids.index(item["to"]),
          to=pdf.Point(*(z * MM for z in item.get("destination", [0, 0]))),
        )
      )
  book.set_metadata(
    {"title": scene["source"]["project"], "subject": scene["source"]["stage"], "creator": "TexSys / plant-drafting"}
  )
  book.subset_fonts()
  result = book.tobytes(no_new_id=True, deflate=True, garbage=4, clean=True)
  with pdf.open(stream=result, filetype="pdf") as verify:
    for p, s in zip(verify, scene["pages"], strict=True):
      if s["id"] not in p.get_text() or len(p.get_links()) != len(s["refs"]):
        raise ValueError(s["id"])
  return result


def main():
  cmd = argparse.ArgumentParser(description=__doc__)
  cmd.add_argument("directory", type=Path)
  args = cmd.parse_args()
  file = args.directory / "drawing.json"
  original = file.read_bytes()
  if json.loads((file.parent / "review.json").read_text())["sha256"]["drawing.json"] != sha256(original).hexdigest():
    raise ValueError("The drawing is outside its build record")
  (file.parent / "plant.pdf").write_bytes(plot(json.loads(original)))


if __name__ == "__main__":
  main()
