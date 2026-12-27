"""Print source samples and the *actual issued glyphs* side by side. All originals stay local."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import json
from math import isfinite
import tomllib

import pymupdf as pdf

from tools.drafting.issue import digest, encoded, load_volume, require
from tools.drafting.issue_plot import INK, MUTED, PLATE, RUST, TEAL, attach, group, label, line, link, new_page, rect
from tools.drafting.print_book import MM, plot, rgb
from tools.drafting.samples import INDEX, ROOT, orient

WINDOWS = INDEX.with_name("symbol-windows.json")
OUT = ROOT / "refs/drawings/symbol-proof.pdf"
BINDING = ROOT / "examples/plant-library.toml"
TYPES = {"geometry": "符形", "function": "功能", "project": "研究约定"}
COLORS = {"geometry": TEAL, "function": RUST, "project": MUTED}
SPEC = dict(
  title="TexSys    /    图符与工程原图", subtitle="工程研究用    ·    原图与图符分别放大    ·    点选局部查看整页"
)


def check_index(windows, catalog, originals):
  known = {f"{item['id']}/{p['page']}" for item in originals for p in item["sheets"]}
  sources = windows["sources"]
  require(windows["schema"] == 1 and sources.keys() <= known, "unregistered evidence")
  require(
    windows["editions"]
    == {
      f"{source['id']}/{sh['page']}": [source["sha256"], sh.get("view_cw", 0)]
      for source in originals
      for sh in source["sheets"]
      if f"{source['id']}/{sh['page']}" in sources
    },
    "source edition or view changed",
  )
  references = {k: v["reference"] for k, v in catalog.items() if v["reference_scope"] != "project"}
  require(set(references.values()) == sources.keys(), "source sheet set drift")
  require(
    all(
      v["reference_scope"] in TYPES
      and v["reference_note"].strip()
      and ((v["reference"] == "project") == (k not in references))
      for k, v in catalog.items()
    ),
    "unknown scope",
  )
  seen = set()
  for title, *rows in windows["sheets"]:
    require(title and len(rows) == 3, "three comparisons per page")
    for key, source, box, why in rows:
      require(key in references and key not in seen and why, "duplicate, unknown or unsupported glyph " + key)
      require(source == references[key], "crop from incorrect original " + key)
      scale, genre, description = sources[source]
      require(type(scale) is int and scale > 0 and description and genre, "source key")
      require(
        len(box) == 4
        and all(type(x) in (int, float) and isfinite(x) for x in box)
        and 0 <= box[0] < box[2] <= scale
        and 0 <= box[1] < box[3],
        "invalid crop " + key,
      )
      seen.add(key)
  require(seen == set(references), "missing evidence " + str(sorted(references.keys() - seen)))
  return Counter(v["reference_scope"] for v in catalog.values())


def load_originals(stack, originals, windows):
  pages = {}
  for source in originals:
    selected = [
      (f"{source['id']}/{s['page']}", s)
      for s in source["sheets"]
      if f"{source['id']}/{s['page']}" in windows["sources"]
    ]
    if not selected:
      continue
    file = ROOT / source["path"]
    require(
      file.is_file() and digest(file.read_bytes()) == source["sha256"], f"{source['id']} source missing or changed"
    )
    doc = stack.enter_context(pdf.open(file))
    for key, s in selected:
      page = doc[s["page"] - 1]
      orient(page, s)
      pages[key] = (doc, page.number)
  return pages


def read_library():
  spec = tomllib.loads(BINDING.read_text())["volumes"]["library"]
  volume = load_volume(BINDING.parent, "library", spec, False)
  folder = BINDING.parent / spec["folder"]
  require(volume.proof == plot(volume.scene), "stale printed library")
  cat = volume.scene["catalog"]
  require(cat == json.loads((folder / "symbols.json").read_text()), "stale symbol catalogue")
  codes = {}
  with (folder / "ports.csv").open(encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
  require(
    Counter((r["符号"], r["端口"]) for r in rows) == Counter((k, p) for k, v in cat.items() for p in v["ports"]),
    "port inventory",
  )
  for row in rows:
    key = row["符号"]
    item = cat[key]
    terminal = item["ports"][row["端口"]]
    code = codes.setdefault(key, row["图块"])
    require(
      row["图块"] == code
      and row["画法参照"] == item["reference"]
      and row["参照范围"] == TYPES[item["reference_scope"]]
      and row["画法边界"] == item["reference_note"]
      and row["版本"] == item["version"]
      and row["类别"] == terminal["kind"]
      and row["方向"] == terminal["direction"]
      and row["可选"] == ("是" if terminal["optional"] else "否")
      and float(row["X 向右 mm"]) == terminal["x"]
      and float(row["Y 向下 mm"]) == terminal["y"],
      "port evidence mismatch " + key,
    )
  nodes = {}
  for n, sh in enumerate(volume.scene["pages"]):
    for node in sh["nodes"]:
      require(node["kind"] not in nodes, "duplicate specimen")
      nodes[node["kind"]] = (n, sh["id"], node)
  require(nodes.keys() == cat.keys() == codes.keys(), "library glyph coverage")
  return volume, cat, nodes, codes


def glyph_window(node):
  x, y, u, v = node["box"]
  dx = max(0.7, (19 - u + x) / 2)
  dy = max(0.4, (17 - v + y) / 2)
  return rect([x - dx, y - dy, u + dx, v + dy])


def checked(view, crop, name):
  require(view.rect.contains(crop) and not crop.is_empty, "outside source " + name)
  k = 420 / crop.width
  require(k * crop.height < 1800, "bad aspect ratio " + name)
  data = view.get_pixmap(matrix=pdf.Matrix(k, k), clip=crop, colorspace=pdf.csGRAY).samples
  require(sum(data.count(bytes([i])) for i in range(206)) >= 35, "empty crop " + name)


def pins(item):
  parts = []
  for direction, title in [("in", "入"), ("out", "出")]:
    ids = [k + ("*" if p["optional"] else "") for k, p in item["ports"].items() if p["direction"] == direction]
    if ids:
      parts.append(title + "   " + "   ".join(ids))
  return "      /      ".join(parts)


def index(doc, windows, projects, counts, nodes, catalog, total, links):
  sheets = windows["sheets"]
  p = new_page(doc, SPEC, "图符依据与对照索引", "索引", total)
  label(
    p,
    14,
    40,
    "每个对照项均从本地原件和实际发布的图例册截取。依据限定图形或功能，不能作为商汤设备选型或现场安装的凭证。",
    3.8,
    MUTED,
    390,
  )
  for j, (key, meaning) in enumerate(
    [
      ("geometry", "同形要素有据，独立绘制"),
      ("function", "仅功能或接管关系可比"),
      ("project", "暂缺同形依据，保留项目约定"),
    ]
  ):
    x = 14 + 132 * j
    p.draw_rect(rect([x, 48, x + 128, 66]), color=None, fill=rgb(PLATE))
    label(p, x + 4, 60, f"{counts[key]:02}", 7, COLORS[key])
    label(p, x + 20, 59, TYPES[key], 4.5, INK)
    label(p, x + 46, 59, meaning, 3.75, MUTED, 78)
  require(len(sheets) <= 18, "split the comparison index before adding a new section")
  for i, (title, *rows) in enumerate(sheets):
    x, y = 14 + 197 * (i // 9), 76 + 17 * (i % 9)
    line(p, x, y, x + 193, y)
    label(p, x + 2, y + 7.5, f"{i + 2:02}", 4, TEAL)
    label(p, x + 15, y + 7.5, title, 4.25, INK, 175)
    label(p, x + 15, y + 13.3, "    /    ".join(catalog[key]["title"] for key, *_ in rows), 3.4, MUTED, 176)
    link(links, 0, [x, y, x + 193, y + 16.8], i + 1)
  line(p, 14, 232, 406, 232, TEAL, 0.32)
  other = len(sheets) + 1
  for i, (target, name) in enumerate(
    [
      (other, "待补实图"),
      (other + len(projects), "图例原页"),
      (other + len(projects) + len({n for n, _, _ in nodes.values()}), "样本原页"),
    ]
  ):
    x = 14 + 132 * i
    label(p, x, 244, f"{target + 1:02}     {name}    →", 4.45, TEAL, 125)
    link(links, 0, [x, 236, x + 125, 247], target)
  label(
    p,
    14,
    257,
    "阅读顺序    /    先看左侧原图，再看中间的出图图符。右侧列出可借用的要素、没有采用的细节及 CAD 接口。星号为可选端口。",
    3.8,
    INK,
    390,
  )
  label(
    p,
    14,
    268,
    "图例和样本整页均保留原有方向。标注的宽高为图例纸面尺寸。目录和书签可返回任意一组，点选左上角回到本页。",
    3.6,
    MUTED,
    390,
  )


def comparison(p, entries, windows, library, orig, nodes, catalog, codes, crops, links, position, targets):
  label(p, 14, 42, "样本原件    /    局部", 4.0, TEAL)
  label(p, 157, 42, "TexSys    /    出图原样", 4.0, TEAL)
  label(p, 238, 42, "判读与适用范围", 4.0, TEAL)
  label(p, 406, 42, "*  可选端口", 3.2, MUTED, 55, "end")
  line(p, 14, 46, 406, 46, TEAL, 0.32)
  line(p, 151, 46, 151, 275)
  line(p, 232, 46, 232, 275)
  for j, (key, which, box, observation) in enumerate(entries):
    y = 46 + j * 76
    entry = catalog[key]
    scale, genre, title = windows["sources"][which]
    face = entry["reference_scope"]
    src, idx = orig[which]
    actual, sid, node = nodes[key]
    srcbox = pdf.Rect([v * src[idx].rect.width / scale for v in box])
    libbox = glyph_window(node)
    checked(src[idx], srcbox, key + " original")
    checked(library[actual], libbox, key + " issued")
    label(p, 16, y + 9, genre + "      " + which, 3.7, TEAL if genre != "厂商示例" else RUST, 131)
    label(p, 16, y + 70, title, 3.35, MUTED, 131)
    label(p, 157, y + 9, entry["title"], 4.25, INK, 69)
    label(p, 157, y + 70, sid + "     /     " + codes[key], 3.25, MUTED, 70)
    for box1, doc, pg, clip, ref, target in [
      ([17, y + 14, 147, y + 63], src, idx, srcbox, which, position[which]),
      ([159, y + 14, 224, y + 63], library, actual, libbox, sid, position[sid]),
    ]:
      crops.append((p.number, rect(box1), doc, pg, clip, ref))
      link(links, p.number, box1, target)
    targets[key] = (p.number, [14, y, 406, y + 76])
    label(p, 238, y + 10, TYPES[face] + "参照", 4.3, COLORS[face])
    x0, y0, x1, y1 = node["box"]
    label(p, 405, y + 10, f"{x1 - x0:.1f} × {y1 - y0:.1f} mm    /    {len(entry['ports'])} 端口", 3.6, MUTED, 93, "end")
    label(p, 238, y + 24, observation, 3.95, INK, 166)
    label(p, 238, y + 37, entry["reference_note"], 3.7, MUTED, 166)
    line(p, 238, y + 47, 405, y + 47)
    label(p, 238, y + 57, key, 3.9, TEAL, 161)
    label(p, 238, y + 68, pins(entry), 3.55, INK, 166)
    if j < 2:
      line(p, 14, y + 76, 406, y + 76)


def register(p, keys, nodes, catalog, codes, links, position, targets):
  label(
    p, 14, 40, "这些图符已定义端口，缺少足以核对外形的实图。点选任一行可查看出图页。星号为可选端口。", 3.85, MUTED, 390
  )
  cols = [16, 46, 105, 190, 230]
  for x, t in zip(cols, ["图页", "名称", "图块", "类别", "入端 / 出端"], strict=True):
    label(p, x, 52, t, 3.8, TEAL)
  line(p, 14, 56, 406, 56, TEAL, 0.35)
  for j, key in enumerate(keys):
    y = 56 + 9.4 * j
    _, sid, _ = nodes[key]
    v = catalog[key]
    for x, txt, lim in zip(
      cols, [sid, v["title"], codes[key], v["family"], pins(v)], [27, 56, 82, 37, 175], strict=True
    ):
      label(p, x, y + 6.35, txt, 3.65, INK if x != 16 else TEAL, lim)
    line(p, 14, y + 9.4, 406, y + 9.4)
    link(links, p.number, [14, y, 406, y + 9.3], position[sid])
    targets[key] = (p.number, [14, y, 406, y + 9.4])


def verify(result, total, links, crops):
  with pdf.open(stream=result, filetype="pdf") as book:
    require(len(book) == total, "incomplete comparison")
    for page in book:
      for link1, (region, idx, _) in zip(page.get_links(), links[page.number], strict=True):
        require(
          link1["kind"] == pdf.LINK_GOTO
          and link1["page"] == idx
          and max(abs(a - b) for a, b in zip(region, link1["from"], strict=True)) < 0.02,
          "inconsistent link",
        )
    for n, viewport, _, _, _, key in crops:
      checked(book[n], viewport, key + " replay")


def render():
  volume, cat, nodes, codes = read_library()
  windows = json.loads(WINDOWS.read_text())
  originals = json.loads(INDEX.read_text())
  counts = check_index(windows, cat, originals)
  project = group(
    sorted(
      [k for k, v in cat.items() if v["reference_scope"] == "project"], key=lambda k: (nodes[k][0], cat[k]["family"], k)
    ),
    23,
  )
  first = 1 + len(windows["sheets"]) + len(project)
  refs = [p["id"] for p in volume.scene["pages"]] + list(windows["sources"])
  pos = {name: first + n for n, name in enumerate(refs)}
  total = first + len(refs)
  toc = [[1, "图符依据与对照索引", 1]]
  links = defaultdict(list)
  crops = []
  targets = {}
  with ExitStack() as stack:
    doc = stack.enter_context(pdf.open())
    library = stack.enter_context(pdf.open(stream=volume.proof, filetype="pdf"))
    orig = load_originals(stack, originals, windows)
    index(doc, windows, project, counts, nodes, cat, total, links)

    def sheet(title, kind, level=1):
      page = new_page(doc, SPEC, title, kind, total)
      toc.append([level, title, len(doc)])
      link(links, page.number, [12, 6, 135, 16], 0)
      label(page, 406, 287, "↑   目录", 3.6, TEAL, 40, "end")
      link(links, page.number, [367, 281, 407, 292], 0)
      return page

    for title, *entries in windows["sheets"]:
      page = sheet(title, "符形与功能")
      comparison(page, entries, windows, library, orig, nodes, cat, codes, crops, links, pos, targets)
    for i, batch in enumerate(project):
      register(sheet(f"待补实图    /    {i + 1:02}", "研究约定"), batch, nodes, cat, codes, links, pos, targets)
    require(targets.keys() == cat.keys(), "incomplete register")
    for n, sh in enumerate(volume.scene["pages"]):
      key = sh["id"]
      page = sheet(key + "    /    " + sh["title"], "出图图例")
      box = rect([36, 32, 384, 278])
      crops.append((page.number, box, library, n, library[n].rect, key))
      # Match the same aspect-preserving transform that PyMuPDF uses to place each A3 page.
      ratio = min(box.width / library[n].rect.width, box.height / library[n].rect.height)
      dx = (box.x0 + box.x1 - library[n].rect.width * ratio) / 2
      dy = (box.y0 + box.y1 - library[n].rect.height * ratio) / 2
      for node in sh["nodes"]:
        b = glyph_window(node) * pdf.Matrix(ratio, ratio) + (dx, dy, dx, dy)
        link(links, page.number, [t / MM for t in b], targets[node["kind"]][0])
    for ref, (scale, genre, title) in windows["sources"].items():
      src, idx = orig[ref]
      page = sheet(ref + "    /    " + title, genre + "整页")
      crops.append((page.number, rect([15, 33, 405, 277]), src, idx, src[idx].rect, ref))
    doc.subset_fonts()
    for n, viewport, source, idx, crop, key in crops:
      doc[n].show_pdf_page(viewport, source, idx, clip=crop)
    attach(doc, links)
    doc.set_toc(toc)
    doc.set_metadata(dict(title=SPEC["title"], subject="图例参照范围及端口复核", creator="TexSys / plant-drafting"))
    result = doc.tobytes(no_new_id=True, deflate=True, garbage=4)
    verify(result, total, links, crops)
  stats = dict(
    pages=total,
    links=sum(map(len, links.values())),
    sources=len(orig),
    symbols=len(cat),
    ports=sum(len(v["ports"]) for v in cat.values()),
    counts=counts,
  )
  return result, dict(
    schema=2,
    stats=stats,
    windows=digest(WINDOWS.read_bytes()),
    index=digest(INDEX.read_bytes()),
    volume=volume.record,
    targets={
      k: dict(page=n + 1, region_mm=box, block=codes[k], scope=cat[k]["reference_scope"], source=cat[k]["reference"])
      for k, (n, box) in targets.items()
    },
    pdf=digest(result),
  )


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--check", action="store_true")
  opts = parser.parse_args()
  book, report = render()
  for path, contents in [(OUT, book), (OUT.with_suffix(".json"), encoded(report))]:
    if opts.check:
      require(path.is_file() and path.read_bytes() == contents, "stale " + str(path))
    else:
      path.write_bytes(contents)
  print(OUT, report["stats"])


if __name__ == "__main__":
  main()
