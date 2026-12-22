"""Evidence from the same local assertion in PDFMiner, PDFium and a raster crop read by Tesseract."""

from __future__ import annotations
from collections import Counter
import hashlib
from pathlib import Path
import re
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scope_power import audit, extent, Incomplete, require, TRIGGER, expressions, combine  # noqa:E402


def confirm(marks, cell, values):
  raw, letters = audit.original(marks, cell)
  require(raw.isascii(), "ambiguous_glyph")
  found = re.search(r"[0-9](MW|kW|KW|kw)(?=[^A-Za-z]|$|[pPoOfFmMiI])", raw)
  require(found and found[1].lower() == values["unit"], "ambiguous_unit_case")
  require(values["role"] != "it" or "IT" in raw, "nontechnical_it")
  for a, b in zip(letters, letters[1:]):
    digits = "0123456789."
    if a.letter in digits and b.letter in digits:
      require(b.left - a.right < 0.21 * cell.size, "split_digits")
  return raw


def read_pair(path, page, a, b, first, second, p, q):
  require(a.key == a.reading and b.key == b.reading, "Annotation must be local")
  result = dict(page=page, values=a.value, primary=a.key.stamp(), secondary=b.key.stamp(), status="indeterminate")
  try:
    require(not extent.inspect(a, b, p, q), "clipped_scope")
    left = confirm(first, a.key, a.value)
    right = confirm(second, b.key, b.value)
    require(left == right, "unit_or_glyph_disagreement")
    result["printed"] = audit.token(left.encode())
    proof = audit.visible(path, page, a.key, left)
    result["optical"] = proof
    require(proof["match"], "unconfirmed_visible_text")
    result.update(status="pass", reason=None)
  except Incomplete as exc:
    result["reason"] = str(exc)
  return result


def parse_pdf(path):
  rows = []
  counts = Counter()
  last = 0
  for number, flags, p, pair in audit.pages(path):
    last = number
    if p is None:
      counts["page_orientation_or_extent"] += 1
      continue
    q, txt = pair
    if not TRIGGER.search(audit.compact(txt.get_text_bounded())) and not TRIGGER.search(
      audit.compact(p.extract_text() or "")
    ):
      continue
    left = list(audit.p_marks(p))
    right = list(audit.f_marks(q, txt))
    a, skipped = expressions(left)
    b, missing = expressions(right)
    counts.update(v["reason"] for v in skipped)
    for v in skipped + missing:
      if "values" in v:
        rows.append(dict(page=number, status="indeterminate", **v))
    matches, n = audit.match(a, b)
    if n:
      counts["position_or_text_mismatch"] += n
      for item in a + b:
        if not any(item is u or item is v for u, v in matches):
          rows.append(
            dict(page=number, values=item.value, status="indeterminate", reason="unpaired", box=item.key.stamp())
          )
    require(len(rows) + len(matches) <= 480, "evidence_limit")
    for u, v in matches:
      rows.append(read_pair(path, number, u, v, left, right, (p.width, p.height), q.get_size()))
  facts, blocked = combine(rows)
  if counts["page_orientation_or_extent"]:
    blocked.extend(dict(scope=f["scope"], observations=f["observations"], reason="incomplete_document") for f in facts)
    facts = []
  return dict(pages=last, flags=flags, observations=rows, issues=dict(counts), facts=facts, blocked=blocked)


def scan(path):
  start = monotonic()
  require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 64 * 2**20, "bad_original")

  def sha():
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

  token = sha()
  try:
    record = parse_pdf(path)
    status = "pass" if record["facts"] else "indeterminate"
    reason = None if status == "pass" else "not_resolved" if record["observations"] else "no_supported_clause"
  except Incomplete as exc:
    record = dict(facts=[], observations=[], issues={}, blocked=[])
    status, reason = "indeterminate", str(exc)
  except Exception as exc:
    record = dict(facts=[], observations=[], issues={}, blocked=[])
    status, reason = "error", type(exc).__name__
  require(sha() == token, "changed_during_scan")
  return dict(sha=token, status=status, reason=reason, record=record, elapsed=round(monotonic() - start, 6))
