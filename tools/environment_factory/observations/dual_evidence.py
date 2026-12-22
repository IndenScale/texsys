"""Bind page-local engineering claims to two text/layout decoders and a default-view optical check."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from contextlib import closing
import re
import sys
from unicodedata import normalize
from hashlib import sha256

import pdfplumber
import pypdfium2 as pdfium

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "benchmarks/transfer/architecture")]
import published_fields as parser  # noqa:E402
from cells import split  # noqa:E402
from pdf_geometry import Incomplete, require, p_marks, f_marks, rows  # noqa:E402
import optical  # noqa:E402

SIGNAL = re.compile(
  r"it(?:critical|capacity|design|load|power)|power(?:consumption|draw|use)|(?:typical|maximum|max)power|(?:typical|typ)/max"
)
FLAGS = {"OpenAction", "AA", "AcroForm", "Names", "OCProperties"}


def token(data):
  return "sha256:" + sha256(data).hexdigest()


def compact(s):
  return re.sub(r"\s+", "", normalize("NFKC", s)).lower()


def basis(item):
  if item.kind != "equipment":
    return item
  return parser.Candidate(
    item.kind,
    item.scope,
    item.key,
    item.reading,
    {k: v for k, v in item.value.items() if k not in {"weight", "weight_status"}},
    item.witnesses[:2],
  )


def match(candidates, other):
  require(len(candidates) <= 192 and len(other) <= 192, "excessive_candidates")

  def near(a, b):
    return a.text == b.text and max(abs(i - j) for i, j in zip(a.box, b.box, strict=True)) < 0.68 * max(a.size, b.size)

  def equal(a, b):
    a, b = basis(a), basis(b)
    return (
      a.kind == b.kind
      and a.scope == b.scope
      and a.value == b.value
      and len(a.anchors()) == len(b.anchors())
      and all(near(x, y) for x, y in zip(a.anchors(), b.anchors(), strict=True))
    )

  used = set()
  pairs = []
  for row in candidates:
    hits = [j for j, u in enumerate(other) if equal(row, u)]
    if len(hits) == 1 and hits[0] not in used and sum(equal(v, other[hits[0]]) for v in candidates) == 1:
      used.add(hits[0])
      alt = other[hits[0]]
      if row.kind == "equipment" and (
        row.value.get("weight") != alt.value.get("weight")
        or row.value["weight_status"] != alt.value["weight_status"]
        or len(row.anchors()) != len(alt.anchors())
        or any(not near(x, y) for x, y in zip(row.anchors(), alt.anchors(), strict=True))
      ):

        def core(x):
          z = basis(x)
          return parser.Candidate(
            z.kind, z.scope, z.key, z.reading, dict(z.value, weight_status="decoder_disagreement"), z.witnesses
          )

        pairs.append((core(row), core(alt)))
      else:
        pairs.append((row, alt))
  return pairs, len(other) + len(candidates) - 2 * len(pairs)


def original(marks, cell):
  # Text folding is for labels only. A milliwatt cannot become a megawatt.
  inside = [
    v
    for v in marks
    if cell.box[0] - 0.01 <= v.x <= cell.box[2] + 0.01 and cell.box[1] - 0.01 <= v.y <= cell.box[3] + 0.01
  ]
  word = "".join(v.letter for v in sorted(inside, key=lambda x: x.left))
  require(compact(word) == cell.text, "overlapping_content")
  return re.sub(r"\s+", "", normalize("NFKC", word)), [m for m in inside if m.letter.strip()]


def verify_power_unit(marks, cell):
  word, _ = original(marks, cell)
  require(not re.search(r"m[wW]", word), "ambiguous_milliwatt")
  return token(word.encode())


def model_id(marks, cell):
  native, letters = original(marks, cell)
  heights = [v.bottom - v.top for v in letters]
  require(
    heights and min(heights) >= max(heights) * 0.81 and re.fullmatch("[A-Za-z0-9._+-]+", native),
    "ambiguous_model_suffix",
  )
  return native


def visible(path, number, cell, literal=None):
  x, y, u, v = cell.box
  for scale, margin in [(4, 1.6), (5, 0.8), (6, 1.25), (3, 1.4)] if literal else [(4, 1.6), (5, 0.8)]:
    crop = (max(0, x - 2), max(0, y - margin), u + 2, v + margin)
    pixels = optical.raster(path, number, crop, scale)
    raw = re.sub(r"\s+", "", normalize("NFKC", optical.read_block(pixels)))
    found = compact(raw)
    if found and cell.text == found and (not literal or raw == literal):
      return dict(
        image=token(pixels), text=token(found.encode()), dpi=scale * 72, bounds=[round(t, 4) for t in crop], match=True
      )
  return dict(
    image=token(pixels), text=token(found.encode()), dpi=scale * 72, bounds=[round(t, 4) for t in crop], match=False
  )


def record(item, duplicate, number, cache, path, left, right, probe):
  checks = []
  missing = []
  for j, (a, b) in enumerate(zip(item.anchors(), duplicate.anchors(), strict=True)):
    strict = j == 3 and item.kind == "equipment"
    literal = original(left, a)[0] if strict else None
    if a not in cache:
      cache[a] = visible(path, number, a, literal) if probe else dict(match=None)
    if cache[a]["match"] is not True:
      missing.append(j)
    checks.append(dict(primary=a.stamp(), secondary=b.stamp(), optical=cache[a]))
  verification = []
  reason = None
  value = dict(item.value)
  try:
    for letters, witness in ((left, item), (right, duplicate)):
      verification.append(verify_power_unit(letters, witness.reading))
      if witness.kind == "facility" and witness.key != witness.reading:
        verification.append(verify_power_unit(letters, witness.key))
    if item.kind == "equipment":
      ids = [model_id(marks, c.witnesses[1]) for marks, c in ((left, item), (right, duplicate))]
      require(ids[0] == ids[1], "model_case_disagreement")
      value["model"] = ids[0]
      verification.append(token(ids[0].encode()))
    if missing and item.kind == "equipment" and "weight" in value and min(missing) >= 4:
      value.pop("weight")
      value["weight_status"] = "unreadable_weight"
      missing = []
    require(not missing, "unconfirmed_visible_text")
  except Incomplete as exc:
    reason = str(exc)
  return dict(
    page=number,
    kind=item.kind,
    scope=item.scope,
    values=value,
    positions=checks,
    originals=verification,
    status="pass" if reason is None else "indeterminate",
    reason=reason,
    unread=missing,
  )


def pages(path):
  require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 48 * 2**20, "bad_media")
  with path.open("rb") as f:
    require(f.read(64).lstrip().startswith(b"%PDF-"), "not_pdf")
  with pdfplumber.open(path) as first, pdfium.PdfDocument(path) as second:
    require(not first.doc.encryption and 0 < len(second) == len(first.pages) <= 220, "document_outside_bounds")
    flags = sorted(FLAGS.intersection(first.doc.catalog))
    for index, p in enumerate(first.pages):
      with closing(second[index]) as q:
        w, h = q.get_size()
        if (
          p.rotation != 0
          or q.get_rotation() != 0
          or not (40 < w < 8000 and 40 < h < 8000 and abs(w - p.width) < 0.6 and abs(h - p.height) < 0.6)
        ):
          yield index + 1, flags, None, None
          continue
        with closing(q.get_textpage()) as text:
          require(text.count_chars() <= 65000, "dense_page")
          yield index + 1, flags, p, (q, text)
      p.close()


def scan(path, probe=True):
  blocked = Counter()
  claims = []
  rejected = []
  pages_read = 0
  optics = 0
  for number, flags, p, pair in pages(path):
    pages_read += 1
    if p is None:
      blocked["page_orientation_or_extent"] += 1
      continue
    q, txt = pair
    # Always test the projections independently. Missing evidence is a reason to withhold, never to interpolate.
    a = bool(SIGNAL.search(compact(p.extract_text() or "")))
    b = bool(SIGNAL.search(compact(txt.get_text_bounded() or "")))
    if not (a and b):
      if a or b:
        blocked["screen_disagreement"] += 1
      continue
    left = list(p_marks(p))
    right = list(f_marks(q, txt))
    lines = parser.grid.horizontal(p)
    x, notes = parser.extract(list(split(rows(left))), lines)
    y, notes2 = parser.extract(list(split(rows(right))), lines)
    for lane, log in [("primary", notes), ("secondary", notes2)]:
      rejected.extend(dict(page=number, lane=lane, **r) for r in log)
    same, mismatch = match(x, y)
    if mismatch:
      blocked["unpaired_readings"] += mismatch
    cache = {}
    for one, two in same:
      require(len(claims) < 300 and optics + len(cache) < 1000, "optics_budget")
      claims.append(record(one, two, number, cache, path, left, right, probe))
    optics += len(cache)
  return dict(pages=pages_read, flags=flags, counts=dict(blocked), candidates=claims, blocked=rejected, crops=optics)
