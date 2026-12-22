"""Comparable positioned text for two independently decoded views of an engineering PDF."""

from __future__ import annotations
from contextlib import closing
from dataclasses import dataclass
import math
from pathlib import Path
import re
from unicodedata import normalize

import pdfplumber
import pypdfium2 as pdfium
from pypdfium2 import raw as pdfraw


class Incomplete(ValueError):
  pass


def require(condition, reason):
  if not condition:
    raise Incomplete(reason)


@dataclass(frozen=True)
class Mark:
  left: float
  top: float
  right: float
  bottom: float
  letter: str

  @property
  def x(self):
    return (self.left + self.right) / 2

  @property
  def y(self):
    return (self.top + self.bottom) / 2


@dataclass(frozen=True)
class Line:
  letters: tuple[Mark, ...]
  text: str
  y: float
  size: float

  def bounds(self, begin, end):
    cells = self.letters[begin:end]
    require(cells, "empty_field")
    return (
      min(c.left for c in cells),
      min(c.top for c in cells),
      max(c.right for c in cells),
      max(c.bottom for c in cells),
    )

  def rectangle(self, hit, group=0):
    return [round(v, 2) for v in self.bounds(*hit.span(group))]

  def separated(self, index):
    if index == 0 or index == len(self.letters):
      return True
    return self.letters[index].left - self.letters[index - 1].right > self.size * 0.85

  def after(self, index):
    return self.text[index : next((i for i in range(index, len(self.letters)) if self.separated(i)), len(self.text))]


def flatten(marks):
  chars = []
  for mark in sorted(marks, key=lambda m: (m.left, m.right)):
    for c in normalize("NFKC", mark.letter).lower():
      if c.isspace() or not c.isprintable():
        continue
      chars.append(Mark(mark.left, mark.top, mark.right, mark.bottom, c))
  if not chars:
    return None
  heights = sorted(x.bottom - x.top for x in chars)
  return Line(
    tuple(chars), "".join(c.letter for c in chars), sum(x.y for x in chars) / len(chars), heights[len(heights) // 2]
  )


def rows(marks):
  """Group by physical baselines, preserving cell separation until semantic column assignment."""
  ordered = sorted((m for m in marks if not m.letter.isspace() and m.letter.isprintable()), key=lambda x: x.y)
  require(len(ordered) < 40000, "page_character_limit")
  line = []
  for m in ordered:
    if not all(math.isfinite(x) for x in (m.top, m.left, m.right, m.bottom)):
      raise Incomplete("invalid_coordinates")
    if line and m.y - line[0].y > max(1.1, min(3, (line[0].bottom - line[0].top) * 0.25)):
      if record := flatten(line):
        yield record
      line = []
    line.append(m)
  if line and (record := flatten(line)):
    yield record


def p_marks(page):
  for v in page.chars:
    if v["upright"]:
      yield Mark(v["x0"], v["top"], v["x1"], v["bottom"], v["text"])


def f_marks(page, text):
  h = page.get_height()
  require(text.count_chars() < 65000, "page_character_limit")
  for i in range(text.count_chars()):
    u = pdfraw.FPDFText_GetUnicode(text.raw, i)
    if u == 0 or u > 0x10FFFF:
      continue
    value = chr(u)
    if value.isspace() or not value.isprintable():
      continue
    x0, y0, x1, y1 = text.get_charbox(i, loose=True)
    yield Mark(x0, h - y1, x1, h - y0, value)


def dual(path: Path):
  require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 48 * 1024**2, "bad_file")
  with path.open("rb") as f:
    require(f.read(64).lstrip().startswith(b"%PDF-"), "wrong_media")
  with pdfplumber.open(path) as primary, pdfium.PdfDocument(path) as shadow:
    require(
      not primary.doc.encryption
      and not {"OpenAction", "AA", "AcroForm", "Names", "OCProperties"}.intersection(primary.doc.catalog),
      "conditional_document",
    )
    require(0 < len(shadow) == len(primary.pages) <= 140, "page_count")
    for number, p in enumerate(primary.pages):
      with closing(shadow[number]) as q:
        require(p.rotation == 0 == q.get_rotation() and not p.page_obj.attrs.get("AA"), "conditional_page")
        w, h = q.get_size()
        require(40 < w < 8000 and 40 < h < 8000, "out_of_scope_page_size")
        require(abs(w - p.width) < 0.6 and abs(h - p.height) < 0.6, "page_extent_disagreement")
        with closing(q.get_textpage()) as txt:
          raw = txt.get_text_bounded()
          # The secondary pass reads every page. Avoid materializing vector-heavy plans which lack all accepted fields.
          hints = re.search(
            r"(?:coolingtopology|facilityloop|liquiddirecttochip|evaporatorflow|blockload|itload|liquidcooling|airside)",
            re.sub(r"\s+", "", raw),
            re.I,
          )
          probe = re.search(
            r"(?:coolingtopology|facilityloop|liquiddirecttochip|evaporatorflow|blockload|itload|liquidcooling|airside)",
            re.sub(r"\s+", "", p.extract_text()),
            re.I,
          )
          if hints or probe:
            yield number + 1, (w, h), tuple(rows(p_marks(p))), tuple(rows(f_marks(q, txt)))
        p.close()
