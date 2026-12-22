"""Read typed, separately scoped inventories from matching authority documents."""

from __future__ import annotations

import re
from bs4 import BeautifulSoup
from texsys.environments.contracts import require
from texsys.evidence import canonical_json_digest as fingerprint
import nameplates as names
import read_schedule as reader
import parts
import corroboration

ACTIVITIES = parts.Labels(
  reader.HEADER,
  "description of specified activity",
  re.compile(r"ar[1-9][0-9]*"),
  re.compile(r"directly associated activit(?:y|ies)", re.I),
  "activity reference",
)
EQUIPMENT = re.compile(
  r"(?:\d\s*(?:[mk]?w(?:th|e|h)?|[mk]?va)\b|(?:\d+|one)\s+(?:(?:diesel|emergency|standby|backup)\s+)*generators?\b|\boperation of (?:\w+ ){0,4}generators?\b)",
  re.I,
)
WORDS = "|".join(names.word(n).replace(" ", "[- ]") for n in range(1, 100))
ADDITIONAL = re.compile(
  rf"\b(?:\d+|a|an|{WORDS})\s+(?:(?:diesel|life|safety|redundancy|additional|new|emergency|standby|backup|house|stand-by|back-up|main|auxiliary)[- ]+)*generators?\b",
  re.I,
)
CHANGE = re.compile(
  r"\b(?:a further|additional|fewer|more|another|extra)\s+(?:[0-9]+\s+)?(?:\w+ ){0,3}generators?\b|\b(?:on hold|correction|no longer (?:valid|current|in use))\b",
  re.I,
)
LIMITED = re.compile(
  r"\b(?:overstat\w*|understat\w*|delet\w*|expire[ds]?|indicative|invalid\w*|contingent|hypothetical|provisional|omitted|disputed|inaccurate|disregard|cancel\w*|unapproved|unauthorised|rejected|discounted|delayed|removed|excluded|reduced|not (?:counted|current|authorised|available|verified|in use)|pending|tentative|uncertain|exception|disused|decommission\w*)\b",
  re.I,
)


def docket(html):
  readings = []
  for backend in ("lxml", "html.parser"):
    doc = BeautifulSoup(html.decode("utf-8-sig"), backend)
    title = doc.find_all("h1")
    require(len(title) == 1, "single_landing_title")
    heading = names.compact(title[0].get_text(" ", strip=True))
    require(
      not names.MISSING.search(heading) and not names.REVISION.search(heading) and not LIMITED.search(heading),
      "invalid_notice",
    )
    if names.DUTY.search(heading):
      require(re.search(r"/A001\b", heading), "not_initial_notice")
      subject = heading
    else:
      main = doc.find_all("main")
      require(len(main) == 1 and re.search(r"environmental permit issued", heading, re.I), "no_named_notice")
      require(not main[0].select("del,s,strike,template,[hidden],[aria-hidden=true]"), "hidden_record")
      subject = names.compact(main[0].get_text(" ", strip=True))
      require(
        not re.search(r"\b(?:variation|transfer|surrender|withdrawal)\b", subject, re.I), "unresolved_notice_type"
      )
    readings.append(subject)
  require(readings[0] == readings[1], "notice_reader_mismatch")
  values = set(names.DUTY.findall(readings[0]))
  require(len(values) == 1 and not re.search(r"EPR/[A-Z0-9]{8}/(?!A001\b)", readings[0], re.I), "landing_identity")
  return values.pop()


def one_scope(selected, outside):
  require(len(selected) == 1, "additional_primary_activity")
  for row in outside:
    text = names.compact(" ".join(row))
    require(
      not EQUIPMENT.search(text)
      and not ADDITIONAL.search(text)
      and not names.REVISION.search(text)
      and not LIMITED.search(text)
      and not CHANGE.search(text),
      "related_or_contradictory_activity",
    )
  return selected[0]


def grouped(text):
  """Only add list separators at closed item endings. Never discard a token or silently repair a unit."""
  plain = names.compact(text)
  matches = list(names.EXPLICIT.finditer(plain))
  substitutions = []
  for a, b in zip(matches, matches[1:]):
    gap = plain[a.end() : b.start()]
    if re.fullmatch(r"\s+(?:engines?|generators?|emergency standby generators?)\s+|\s+and\s+", gap, re.I):
      substitutions.append(b.start() - 1)
  # A group identifier may also be a heading if it has its own physical line,
  # one common column of repeated title stems and different numeric suffixes.
  anchors = list(
    re.finditer(
      r"(?m)^[ \t]*([A-Z][A-Za-z]{1,18})[ \t]+([1-9][0-9]{0,2})[ \t]*\r?\n[ \t]*(?=[1-9][0-9]{0,2}\s*[×xX])", text
    )
  )
  if len(anchors) >= 2 and len({a[1] for a in anchors}) == 1 and len({a[2] for a in anchors}) == len(anchors):
    for anchor in anchors:
      prefix = names.compact(text[: anchor.end()])
      if prefix and plain.startswith(prefix + " ") and any(m.start() == len(prefix) + 1 for m in matches):
        substitutions.append(len(prefix))
  tokens = list(plain)
  for pos in substitutions:
    require(tokens[pos] == " ", "damaged_list_boundary")
    tokens[pos] = ";"
  return "".join(tokens), substitutions


UNRELATED = re.compile(
  r"\b(?:pumps?|tanks?|transformers?|chillers?|compressors?|fans?|cooling towers?|boilers?)\b", re.I
)
RELATED = re.compile(
  r"\b(?:engines?|generators?|sets?|equipment|stand-?by|fleet|ratings?|totals?|schedule|units?|figures?|combustion (?:plant|activity)|backup)\b",
  re.I,
)


def check_modifiers(text):
  """A negative in supporting prose may target a separately introduced, non-duty asset.
  Require a locally explicit referent, or an uninterrupted plural reference chain.
  A competing queue of equipment, or an unresolved antecedent, is never silently ignored.
  """
  require(not CHANGE.search(text), "unresolved_source_scope")
  protected = []
  for m in LIMITED.finditer(text):
    require(m.group().lower() == "excluded", "unresolved_source_scope")
    clauses = re.split(r"(?<=[.!?])\s+", text[: m.start()])
    sentence = clauses[-1]
    if not UNRELATED.search(sentence):
      require(re.search(r"\b(?:these|they|their)\b", sentence, re.I), "unspecified_exclusion")
      while len(clauses) > 1 and not UNRELATED.search(clauses[-1]):
        clause = clauses.pop()
        require(
          re.search(r"\b(?:these|they|their)\b", clause, re.I) and not RELATED.search(clause), "unspecified_exclusion"
        )
    context = clauses[-1]
    require(UNRELATED.search(context) and not RELATED.search(context), "conflicting_exclusion")
    # The remainder cannot qualify the exclusion as a fleet or rating change.
    rest = re.split(r"(?<=[.!?])\s+", text[m.end() :], 1)[0]
    require(not RELATED.search(rest), "conflicting_exclusion")
    protected.append(dict(anchor=names.hash_text(context), span=list(m.span())))
  return protected


def thermal(cell, note, explanation):
  raw = names.compact(cell)
  require(
    not LIMITED.search(raw)
    and not re.search(r"\b(?:boilers?|pumps?|turbines?|rental|discontinued|deactivated)\b", raw, re.I),
    "mixed_equipment_scope",
  )
  require(
    not re.search(
      r"\b(?:up to|at most|no more than|less than|minimum|maximum|nominally|maybe|not valid|unknown|below|around|roughly|proposed|nearly|approximately)\s*[:;,]?\s*[0-9]+\s*[×x]",
      raw,
      re.I,
    ),
    "uncertain_tier",
  )
  require(not CHANGE.search(raw), "unresolved_source_scope")
  checked = [check_modifiers(text) for text in (note, explanation)]
  normalized, positions = grouped(cell)
  cleared, short_note, short_decision, cross = corroboration.reconcile(normalized, note, explanation)
  observed, audit = names.thermal(cleared, short_note, short_decision)
  # Intact numerals and boundaries on both readings including the exact offsets in the original compact view.
  source = [(m.span(), m["count"], m["power"]) for m in names.EXPLICIT.finditer(raw)]
  require(
    source == [(m.span(), m["count"], m["power"]) for m in names.EXPLICIT.finditer(normalized)], "non_preserving_split"
  )
  return observed, dict(
    applied=audit, original=names.hash_text(raw), separators=positions, compared=cross, non_inventory=checked
  )


def read(html, pdfs):
  require(len(pdfs) == 2, "need_one_schedule_and_companion")
  docket_id = docket(html)
  ids = {}
  for key, data in pdfs:
    pages = reader.read_pages(data)
    first = pages[0]
    require(set(names.DUTY.findall(first)) == {docket_id}, "contradictory_registration")
    require(not re.search(r"\b(?:revoked|withdrawn|superseded|surrendered)\b", first, re.I), "filing_not_current")
    roles = [
      role
      for role, patt in [("schedule", r"Permit with introductory note"), ("companion", r"Permitting decisions?")]
      if re.search(patt, first, re.I)
    ]
    require(len(roles) == 1 and roles[0] not in ids, "document_role")
    ids[roles[0]] = (key, data, pages)
  main, data, pages = ids["schedule"]
  extra, _, other = ids["companion"]
  require(re.search(r"data\s*cent(?:re|er)", pages[1], re.I), "facility_context")
  tabs = [i for i, x in enumerate(pages) if reader.HEADER.search(x)]
  require(len(tabs) == 1, "one_activity_table")
  selected, outside, loc = parts.physical(data, tabs[0], ACTIVITIES)
  return (
    one_scope(selected, outside),
    pages[1],
    " ".join(other[:2]),
    dict(
      schedule=main,
      companion=extra,
      locator=loc,
      registration=names.hash_text(docket_id),
      excluded=fingerprint(outside),
    ),
  )


def authority(html, pdfs):
  cell, note, explanation, source = read(html, pdfs)
  record, checks = thermal(cell, note, explanation)
  return record, dict(**source, thermal=checks, note=names.hash_text(note), explanation=names.hash_text(explanation))
