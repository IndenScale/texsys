"""Vector-only issue front matter and checked GOTO links over unchanged A3 drawings."""

from collections import defaultdict
from contextlib import ExitStack
from itertools import zip_longest
from math import ceil
import re

import pymupdf as pdf

from tools.drafting.issue import require
from tools.drafting.print_book import CJK, HEAVY, LATIN, MM, plot_label, rgb

INK = "#172e41"
TEAL = "#006b6c"
MUTED = "#485e70"
RUST = "#99441e"
RULE = "#a9b9c2"
PLATE = "#edf3f4"


def rect(coords):
  return pdf.Rect(*(v * MM for v in coords))


def line(p, x, y, x1, y1, c=RULE, width=0.18):
  p.draw_line((x * MM, y * MM), (x1 * MM, y1 * MM), color=rgb(c), width=width * MM)


def label(p, x, y, s, h=3.5, color=INK, span=None, align="start"):
  length = sum(
    (CJK if not t.isascii() else HEAVY if h > 3.8 else LATIN).text_length(t, fontsize=h)
    for t in re.findall(r"[\x20-\x7e]+|[^\x20-\x7e]+", s)
  )
  if span is not None and length > span:
    h *= span / length
    length = span
  start = x - {"start": 0, "middle": 0.5, "end": 1}[align] * length
  require(h >= 2.8 and 4 <= start and start + length <= 416 and 5 <= y - h and y <= 294, f"outside annotated area: {s}")
  plot_label(p, dict(text=s, h=h, align=align, c=color), pdf.Point(x * MM, y * MM))


def group(items, count):
  return [items[i : i + count] for i in range(0, len(items), count)]


def new_page(doc, spec, title, section, total):
  p = doc.new_page(width=420 * MM, height=297 * MM)
  label(p, 14, 13, spec["title"], 4.1, TEAL, 220)
  label(p, 406, 13, f"{section}       {p.number + 1:02}  /  {total:02}", 3.65, MUTED, 155, "end")
  line(p, 14, 17, 406, 17, INK, 0.5)
  label(p, 14, 29, title, 7.1, INK, 237)
  label(p, 406, 28, spec["subtitle"], 3.8, MUTED, 150, "end")
  line(p, 14, 279, 406, 279, INK, 0.32)
  label(
    p,
    14,
    287,
    "TexSys     /     工程研究     ·     图中证据与假设按各册原标注保留，尚未核定，禁止施工。",
    3.55,
    MUTED,
    270,
  )
  return p


def link(links, n, box, target, point=(0, 0)):
  links[n].append((rect(box), target, pdf.Point(*(v * MM for v in point))))


def index_page(doc, spec, sections, rows, pos, details, idx_count, total, links):
  p = new_page(doc, spec, "分册目录", "目录", total)
  label(p, 14, 39, spec["note"], 3.95, MUTED, 390)
  for i, (vol, batch) in enumerate(sections):
    x = 14 + (i % 2) * 201
    y = 46 + (i // 2) * 93
    p.draw_rect(rect([x, y, x + 191, y + 12]), color=None, fill=rgb(PLATE))
    label(p, x + 3, y + 8.3, vol.spec["revision"], 4.1, TEAL, 24)
    label(p, x + 31, y + 8.3, vol.spec["title"], 4.6, INK, 44)
    label(p, x + 186, y + 8.1, vol.spec["subtitle"], 3.5, MUTED, 106, "end")
    line(p, x, y + 12, x + 191, y + 12, TEAL, 0.37)
    for j, sheet in enumerate(batch):
      by = y + 12 + j * 9.65
      number = pos[vol.key, sheet["id"]]
      label(p, x + 3, by + 6.7, sheet["id"], 3.85, TEAL, 25)
      label(p, x + 31, by + 6.7, sheet["title"], 3.85, INK, 135)
      label(p, x + 186, by + 6.7, f"{number + 1:02}", 4.0, MUTED, 17, "end")
      line(p, x, by + 9.65, x + 191, by + 9.65)
      link(links, p.number, [x, by, x + 191, by + 9.65], number)
  if rows:
    label(p, 14, 236, "跨册待核", 4.75, RUST, 44)
    label(p, 406, 236, "点选条目并排比对，点选局部查看原图。", 3.5, MUTED, 155, "end")
    line(p, 14, 240, 406, 240, RUST, 0.31)
    for i, case in enumerate(rows):
      x = 14 + (i % 3) * 132
      y = 240 + (i // 3) * 10.5
      number = details[case["number"]]
      label(p, x + 1, y + 7.1, f"{case['number']:02}", 4.0, RUST)
      label(p, x + 12, y + 7.1, case["title"], 3.85, INK, 91)
      label(p, x + 125, y + 7.1, f"第 {number + 1:02} 页", 3.65, MUTED, 19, "end")
      link(links, p.number, [x, y, x + 127, y + 10.5], number)
  label(
    p,
    14,
    272,
    "点原图左上图号返回本册目录。点右下图号和版次轮换同组同号图，原图其余索引保留在本册内。",
    3.62,
    TEAL,
    391,
  )
  if idx_count > 1:
    label(p, 406, 287, "下一目录页", 3.7, TEAL, 74, "end")
    link(links, p.number, [356, 281, 406, 290], (p.number + 1) % idx_count)


def detail_page(doc, spec, cases, crops, volumes, pos, total, links):
  p = new_page(doc, spec, "跨册待核    /    原图局部", "目录", total)
  link(links, p.number, [336, 6, 406, 16], (cases[0]["number"] - 1) // 6)
  for i, row in enumerate(cases):
    y = 35 + i * 121
    label(p, 14, y + 6, f"{row['number']:02}", 5.3, RUST)
    label(p, 27, y + 6, row["title"], 5.3, INK, 300)
    line(p, 14, y + 10, 406, y + 10, TEAL, 0.33)
    for x, side in [(14, row["left"]), (215, row["right"])]:
      key, sid = side["sheet"].split("/")
      vol = volumes[key]
      target = pos[key, sid]
      title = f"{vol.spec['revision']}    /    {sid}    /    {side['focus']}"
      label(p, x, y + 17, title, 3.95, TEAL, 109)
      others = [volumes[k].spec["revision"] for k in side["books"] if k != key]
      desc = ("同接法    " + "    ".join(others)) if others else ""
      label(p, x + 191, y + 17, desc + f"       原图  {target + 1:02}", 3.45, MUTED, 79, "end")
      viewport = [x, y + 20, x + 191, y + 90]
      crops.append(
        (p.number, rect([x + 1, y + 21, x + 190, y + 89]), key, list(vol.pages).index(sid), rect(side["clip"]))
      )
      p.draw_rect(rect(viewport), color=rgb(RULE), width=0.21 * MM)
      label(p, x, y + 98, side["text"], 4.05, INK, 190)
      link(links, p.number, [x, y + 11, x + 191, y + 100], target, [max(0, t - 6) for t in side["clip"][:2]])
    label(p, 14, y + 110, "核对依据", 3.85, RUST)
    label(p, 38, y + 110, row["note"], 3.85, INK, 367)
    line(p, 14, y + 115, 406, y + 115)
  label(p, 406, 287, "局部非同比例    /    点击返回目录", 3.65, TEAL, 112, "end")
  link(links, p.number, [310, 281, 406, 291], (cases[0]["number"] - 1) // 6)


def sheet_box(page, text):
  tag = next((i for i in page["items"] if i.get("text") == text and i["points"][0][1] < 31), None)
  require(tag is not None, f"{text}: no drawing identifier")
  x, y = tag["points"][0]
  return (x - 14, y - 6, x + 14, y + 7)


def replay(doc, sources, volumes, pos, indices, links, toc):
  for v in volumes.values():
    source = sources[v.key]
    offset = len(doc)
    doc.insert_pdf(source, links=False, annots=False)
    toc.append([1, v.spec["revision"] + "     " + v.spec["title"], offset + 1])
    siblings = [k for k, o in volumes.items() if o.family == v.family]
    for pg, scene in zip(source, v.pages.values(), strict=True):
      sid = scene["id"]
      number = pos[v.key, sid]
      require(number == offset + pg.number, "page order")
      toc.append([2, sid + "     " + scene["title"], number + 1])
      for ref in pg.get_links():
        require(ref["kind"] == pdf.LINK_GOTO and 0 <= ref["page"] < len(source), f"{sid}: nonlocal destination")
        links[number].append((ref["from"], offset + ref["page"], ref["to"]))
      link(links, number, sheet_box(scene, sid), indices[v.key, sid])
      if len(siblings) > 1:
        partner = siblings[(siblings.index(v.key) + 1) % len(siblings)]
        labels = [
          i
          for i in scene["items"]
          if i.get("op") == "text" and sid in i["text"] and v.spec["revision"] in i["text"] and i["points"][0][1] > 250
        ]
        require(len(labels) == 1, f"{sid}: revision cell")
        x, y = labels[0]["points"][0]
        link(links, number, [x - 1, y - 5, min(409, x + 48), y + 3], pos[partner, sid])


def attach(doc, links):
  for n, plan in links.items():
    page = doc[n]
    for i, (box, dst, point) in enumerate(plan):
      require(page.rect.contains(box) and not box.is_empty and doc[dst].rect.contains(point), f"{n}: invalid link")
      for prev, _, _ in plan[:i]:
        overlap = prev & box
        require(overlap.width * overlap.height < 0.1, f"{n}: links collide {box} {prev}")
      page.insert_link({"kind": pdf.LINK_GOTO, "from": box, "page": dst, "to": point})


def validate(output, sources, volumes, pos, links, total):
  count = 0
  with pdf.open(stream=output, filetype="pdf") as proof:
    require(len(proof) == total, "page count")
    for p in proof:
      require(not p.get_images(), f"{p.number}: unexpected raster")
      for got, want in zip(p.get_links(), links[p.number], strict=True):
        box, dest, pt = want
        require(
          got["kind"] == pdf.LINK_GOTO
          and dest == got["page"]
          and abs(pt - got["to"]) < 0.02
          and max(abs(a - b) for a, b in zip(box, got["from"], strict=True)) < 0.02,
          f"{p.number}: link replay",
        )
        count += 1
    for v in volumes.values():
      for old, tag in zip(sources[v.key], v.pages, strict=True):
        new = proof[pos[v.key, tag]]
        require(
          old.get_text() == new.get_text() and old.get_pixmap().digest == new.get_pixmap().digest,
          f"{v.key}/{tag}: reprint differs",
        )
  original = sum(v.record["links"] for v in volumes.values())
  return dict(
    pages=total,
    drawings=len(pos),
    links=count,
    original_links=original,
    new_links=count - original,
    unchanged_drawings=len(pos),
    raster_images=0,
  )


def render(spec, volumes, rows):
  sections = [(v, b) for v in volumes.values() for b in group(list(v.pages.values()), 8)]
  n_indices = max(ceil(len(sections) / 4), ceil(len(rows) / 6))
  n_details = ceil(len(rows) / 2)
  flat = [(v.key, p["id"]) for v in volumes.values() for p in v.pages.values()]
  pos = {k: i for i, k in enumerate(flat, n_indices + n_details)}
  indices = {(v.key, p["id"]): i // 4 for i, (v, batch) in enumerate(sections) for p in batch}
  details = {c["number"]: n_indices + i // 2 for i, c in enumerate(rows)}
  links = defaultdict(list)
  total = len(pos) + n_indices + n_details
  toc = []
  with ExitStack() as stack:
    doc = stack.enter_context(pdf.open())
    sources = {k: stack.enter_context(pdf.open(stream=v.proof, filetype="pdf")) for k, v in volumes.items()}
    for parts, batch in zip_longest(group(sections, 4), group(rows, 6), fillvalue=[]):
      toc.append([1, f"分册目录     {len(doc) + 1:02}", len(doc) + 1])
      index_page(doc, spec, parts, batch, pos, details, n_indices, total, links)
    crops = []
    for batch in group(rows, 2):
      toc.append([1, "  /  ".join(c["title"] for c in batch), len(doc) + 1])
      detail_page(doc, spec, batch, crops, volumes, pos, total, links)
    # Subset only new text. A detail can share a font with sheets outside its crop.
    doc.subset_fonts()
    for page, viewport, key, sheet, clip in crops:
      doc[page].show_pdf_page(viewport, sources[key], sheet, clip=clip)
    replay(doc, sources, volumes, pos, indices, links, toc)
    attach(doc, links)
    doc.set_toc(toc)
    doc.set_metadata(dict(title=spec["title"], subject=spec["subtitle"], creator="TexSys / plant-drafting"))
    result = doc.tobytes(no_new_id=True, deflate=True, garbage=4)
    stats = validate(result, sources, volumes, pos, links, total)
  return result, stats
