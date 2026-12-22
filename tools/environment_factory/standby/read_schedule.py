"""Read one equipment boundary per complete group. Reject mixed identities and partially read power schedules."""

from __future__ import annotations
from io import BytesIO
import re

import pdfplumber
import pypdfium2 as pdfium
from texsys.environments.contracts import require, Outside
from texsys.evidence import canonical_json_digest as fingerprint
import nameplates as names

CAP = 16 * 1024**2
HEADER = re.compile(r"\bTable\s+S1\.1\s+activities\b", re.I)


def read_pages(data):
  require(data.startswith(b"%PDF-"), "unidentified_attachment")
  require(
    not re.search(rb"/(?:Launch|JavaScript|EmbeddedFile|OpenAction|RichMedia|XFA|Encrypt)\b", data),
    "active_or_locked_document",
  )
  pages = []
  with pdfium.PdfDocument(data) as book:
    require(2 <= len(book) <= 96, "document_page_count")
    require(not book.count_attachments(), "embedded_document")
    for seq in range(len(book)):
      p = book[seq]
      try:
        require(0 < p.get_width() <= 3000 and 0 < p.get_height() <= 3000, "nonstandard_page")
        text = p.get_textpage()
        try:
          require(text.count_chars() <= 100000, "page_budget")
          pages.append(names.compact(text.get_text_bounded()))
        finally:
          text.close()
      finally:
        p.close()
  return pages


def physical_cell(raw, seq):
  with pdfplumber.open(BytesIO(raw)) as book:
    page = book.pages[seq]
    require(not page.rotation and page.bbox[:2] == (0, 0), "unsupported_orientation")
    candidates = []
    for table in page.find_tables():
      entries = table.extract()
      if not entries or not HEADER.search(names.compact(" ".join(x for x in entries[0] if x))):
        continue
      require(len(entries) >= 3, "missing_operations")
      positions = [
        i
        for i, title in enumerate(entries[1])
        if title and names.compact(title).lower() == "description of specified activity"
      ]
      require(len(positions) == 1, "activity_column")
      col = positions[0]
      for i, line in enumerate(entries[2:], 2):
        if not line or not re.fullmatch(r"AR\s*[0-9]+", names.compact(line[0] or ""), re.I):
          continue
        require(line[col], "empty_activity")
        if not re.search(r"generator|MWth", line[col], re.I):
          continue
        bbox = table.rows[i].cells[col]
        candidates.append((i, col, bbox, line[col]))
    require(len(candidates) == 1, "one_generator_schedule")
    i, col, box, parsed = candidates[0]
    x1, y1, x2, y2 = box
    height = page.height
    require(x2 > x1 >= 0 and height >= y2 > y1 >= 0, "invalid_cell")
  with pdfium.PdfDocument(raw) as book:
    page = book[seq]
    try:
      require(abs(page.get_height() - height) < 0.1, "page_space_mismatch")
      text = page.get_textpage()
      try:
        second = text.get_text_bounded(x1, height - y2, x2, height - y1)
      finally:
        text.close()
    finally:
      page.close()

  # Some text backends emit STX for a nonbreaking internal hyphen; permit this only within alphabetic words.
  def content(txt):
    return re.sub(r"(?<=[A-Za-z])\x02(?=[A-Za-z])", "-", re.sub(r"\s", "", txt))

  require(parsed and content(parsed) == content(second), "independent_cell_read")
  return parsed, dict(
    page=seq + 1, row=i + 1, column=col + 1, rect_mpt=[round(1000 * x) for x in box], other=names.hash_text(second)
  )


def authority(html, pdfs):
  require(len(pdfs) == 2, "need_one_schedule_and_companion")
  root = names.docket(html)
  files = {}
  for src, raw in pdfs:
    pages = read_pages(raw)
    match = set(names.DUTY.findall(pages[0]))
    require(match == {root}, "contradictory_registration")
    require(not re.search(r"\b(?:revoked|withdrawn|superseded)\b", pages[0], re.I), "filing_not_current")
    official = re.search("Permit with introductory note", pages[0], re.I)
    reasoning = re.search("Permitting decisions?", pages[0], re.I)
    require(bool(official) != bool(reasoning), "document_role")
    role = "schedule" if official else "companion"
    require(role not in files, "duplicate_role")
    files[role] = (src, raw, pages)
  src, raw, pages = files["schedule"]
  other, _, decisions = files["companion"]
  require(re.search(r"data cent(?:re|er)", pages[1], re.I), "facility_context")
  schedule = [i for i, p in enumerate(pages) if HEADER.search(p)]
  require(len(schedule) == 1, "one_activity_table")
  cell, location = physical_cell(raw, schedule[0])
  note = pages[1]
  support = " ".join(decisions[:2])
  observed, audit = names.thermal(cell, note, support)
  return observed, dict(
    registered=names.hash_text(root),
    schedule=src,
    companion=other,
    locator=location,
    note=names.hash_text(note),
    explanation=names.hash_text(support),
    thermal=audit,
  )


def extract(documents):
  require(1 <= len(documents) <= 3 and sum(z.size for z in documents) <= 32 * 1024**2, "dossier_budget")
  html = []
  pdfs = []
  for doc in documents:
    data = doc.read(CAP)
    if data.startswith(b"%PDF-"):
      pdfs.append((doc.seal, data))
    else:
      html.append((doc.seal, data))
  require(len(html) == 1, "one_source_page")
  seal, page = html[0]
  try:
    observed, evidence = authority(page, pdfs) if pdfs else names.electrical(page)
  except Outside:
    raise
  except (pdfium.PdfiumError, UnicodeError) as e:
    raise Outside("unreadable_document") from e
  rec = dict(
    page=seal,
    members=sorted(d.seal for d in documents),
    evidence=evidence,
    boundary=observed["boundary"],
    facts=fingerprint(observed),
  )
  return rec, [(fingerprint(rec), dict(observed=observed, trace=rec))]
