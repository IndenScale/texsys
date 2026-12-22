"""Dimensioned vector sheets with stable object references for locked discipline projections."""

from __future__ import annotations

import csv
from html import escape
import io
import json
import math
from typing import Any

INK = "#162e41"
MUTED = "#496478"
SOFT = "#dde5e8"
TEAL = "#00695c"
RED = "#ab4120"
GOLD = "#946016"
BLUE = "#205e9d"
PAPER = "#ffffff"


def number(x: float, places: int = 3) -> str:
  if not math.isfinite(x):
    raise ValueError("Non-finite value in engineering projection.")
  return f"{x:.{places}f}".rstrip("0").rstrip(".") if places else f"{x:.0f}"


def quoted(value: Any) -> str:
  return escape(str(value), quote=True)


def as_json(obj: Any) -> str:
  return json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n"


def tabulate(header, data) -> str:
  stream = io.StringIO(newline="")
  writer = csv.writer(stream, lineterminator="\n")

  def cell(value):
    if isinstance(value, (list, dict)):
      return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    if isinstance(value, str) and value.lstrip().startswith(("=", "@", "+", "-")):
      return "'" + value
    return value

  writer.writerow(header)
  for line in data:
    if len(line) != len(header):
      raise ValueError("Unexpected number of columns.")
    writer.writerow([cell(v) for v in line])
  return stream.getvalue()


class Sheet:
  """Millimetre model dimensions, in a bounded paper coordinate frame. No inferred CAD tolerances."""

  width = 1440
  height = 980

  def __init__(self, title, code, report, note):
    self.refs = set()
    self.parts = [
      f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
      f'width="{self.width}" height="{self.height}" role="img" aria-labelledby="title desc">',
      f'<title id="title">{quoted(code)} · {quoted(title)}</title><desc id="desc">{quoted(note)}</desc>',
      '<style>text {font-family:"PingFang SC","Noto Sans CJK SC",sans-serif;font-variant-numeric:tabular-nums}'
      'path,line,rect,circle,polyline {stroke-linecap:round;stroke-linejoin:round}</style>',
      '<rect width="100%" height="100%" fill="white"/>',
    ]
    self.rect(26, 24, 1388, 932, stroke=INK, width=1.5)
    self.text(56, 70, title, 30, weight=650)
    self.text(1382, 66, code, 24, TEAL, align="end", weight=650)
    self.rule(26, 94, 1414, 94, INK)
    self.rule(26, 876, 1414, 876, INK)
    self.text(56, 909, note, 16, MUTED)
    color = {"pass": TEAL, "fail": RED}.get(report["status"], GOLD)
    label = {"pass": "通过", "fail": "未通过", "error": "错误", "indeterminate": "待判定"}[report["status"]]
    self.text(1382, 909, "范围内核算 " + label, 17, color, align="end", weight=600)
    self.text(56, 937, report["basis"]["model"] + "   /   " + report["basis"]["profile"], 15, MUTED)
    self.text(1382, 937, "输入  " + report["input_digest"] + "     ·     研究审查图", 14, MUTED, align="end")

  def _put(self, tag, target=None):
    if target is not None:
      self.refs.add(target)
      tag = tag.replace(" ", f' data-target="{quoted(target)}" ', 1)
    self.parts.append(tag)

  def text(self, x, y, value, size=18, fill=INK, *, align="start", weight=400, target=None):
    self._put(f'<text x="{number(x)}" y="{number(y)}" fill="{fill}" font-size="{size}" '
              f'font-weight="{weight}" text-anchor="{align}">{quoted(value)}</text>', target)

  def rect(self, x, y, w, h, fill="none", stroke=INK, width=1.25, *, target=None, radius=0, dashed=False):
    if min(w, h) <= 0:
      raise ValueError("Empty projection rectangle.")
    dash = ' stroke-dasharray="8 5"' if dashed else ""
    self._put(f'<rect x="{number(x)}" y="{number(y)}" width="{number(w)}" height="{number(h)}" '
              f'rx="{radius}" stroke="{stroke}" stroke-width="{width}" fill="{fill}"{dash}/>', target)

  def circle(self, x, y, r, fill=PAPER, stroke=INK, width=1.4, *, target=None):
    self._put(f'<circle cx="{number(x)}" cy="{number(y)}" r="{number(r)}" stroke="{stroke}" '
              f'stroke-width="{width}" fill="{fill}"/>', target)

  def rule(self, x1, y1, x2, y2, color=INK, width=1.25, **options):
    self.poly([(x1, y1), (x2, y2)], color, width, **options)

  def poly(self, pts, color=INK, width=1.25, *, target=None, dashed=False, arrow=False):
    vertices = " ".join(f"{number(x)},{number(y)}" for x, y in pts)
    dash = ' stroke-dasharray="8 5"' if dashed else ""
    self._put(f'<polyline points="{vertices}" fill="none" stroke="{color}" stroke-width="{width}"{dash}/>', target)
    if arrow:
      (a, b), (x, y) = pts[-2:]
      angle = math.atan2(y-b, x-a)
      directions = [angle - 0.42, angle + 0.42]
      left, right = [(x-11*math.cos(v), y-11*math.sin(v)) for v in directions]
      self.poly([left, (x, y), right], color, width, target=target)

  def dimension(self, a, b, axis, caption, *, vertical=False, target=None, side=-1):
    def point(t, off):
      return (axis + off, t) if vertical else (t, axis + off)

    self.poly([point(a, 0), point(b, 0)], MUTED, 1, target=target)
    for end in (a, b):
      self.poly([point(end, -7), point(end, 7)], MUTED, target=target)
      self.poly([point(end-4, 4), point(end+4, -4)], MUTED, 2, target=target)
    tx, ty = point((a+b)/2, (12 if vertical else 10) * side)
    anchor = ("end" if side < 0 else "start") if vertical else "middle"
    self.text(tx, ty + (6 if vertical else 0), caption, 16, MUTED, align=anchor, target=target)

  def table(self, x, y, widths, header, rows, *, step=34, size=16):
    if len(header) != len(widths) or x + sum(widths) > 1400 or y + (len(rows)+1) * step > 870:
      raise ValueError("Schedule does not fit sheet.")
    self.rect(x, y, sum(widths), step, "#e5eff2", "none")
    for idx, (target, line) in enumerate([(None, header), *rows]):
      yy = y + idx * step
      xx = x
      for cell, width in zip(line, widths, strict=True):
        self.text(xx+10, yy + 0.66 * step, cell, size, INK if idx else MUTED, weight=400 if idx else 600, target=target)
        xx += width
      self.rule(x, yy+step, xx, yy+step, SOFT, 1)

  def output(self):
    return "\n".join([*self.parts, "</svg>"]) + "\n"
