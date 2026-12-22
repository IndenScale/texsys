"""Extract energy-side inventories. A registry id is only a join key, never a routing rule."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from hashlib import sha256
import re

from bs4 import BeautifulSoup
from texsys.environments.contracts import require

NUMBER = r"(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,3})?"
COUNT = r"[1-9][0-9]{0,2}"
MISSING = re.compile(
  r"\b(?:not installed|withdrawn|withdrawal|abandoned|obsolete|erroneous|error|superseded|incorrect|instead|replaced|amended|under revision|example|illustrative|planned replacement|revised|corrected|estimate|estimated|provisional|either|cancelled|excluded|excluding|alternative|no longer|decommissioned|void|cancel|removed|fictional|retracted|draft)\b",
  re.I,
)
EXPLICIT = re.compile(
  rf"(?<![\w.+\-–—/,<>~])(?P<count>{COUNT})\s*(?:[x×]\s*|\s+generators?\s+of\s+)(?P<power>{NUMBER})\s*MWth\b", re.I
)
AGGREGATE = re.compile(
  rf"\b(?:combined\s+|aggregate(?:d)?\s+|total\s+)(?:net\s+)?(?:rated\s+)?(?:thermal input|combustion capacity|thermal capacity)(?:\s+on[- ]site)?(?:\s+(?:of|is|:\s*))?\s+(?P<name>approximately\s+)?(?P<power>{NUMBER})\s*MWth\b",
  re.I,
)
SUFFIX_SUM = re.compile(rf"(?P<name>approximately\s+)?(?P<power>{NUMBER})\s*MWth\s+in total\b", re.I)
UNIT_COUNT = re.compile(
  rf"\b(?:operation of|incorporates|installation comprises|combustion plant comprises|there are|on site there are|thermal input of the)\s+({COUNT})\s+(?:(?:emergency|stand-?\s?by|diesel(?:-fired| fuelled)?|backup|electricity)\s+)*generators?\b",
  re.I,
)
DUTY = re.compile(r"EPR/([A-Z]{2}[0-9]{4}[A-Z]{2})", re.I)


# A positive numerical assertion must have a current, unqualified scope.
# The schedule is intentionally narrow. Unknown contexts do not gain coverage.
REVISION = re.compile(
  r"\b(?:supersed\w*|errat\w*|revo(?:ked|cation)|void\w*|invalid\w*|incorrect\w*|obsolete|"
  r"retract\w*|illustrat\w*|hypothe\w*|speculat\w*|unverified|preliminary|optional|optio(?:n|ns)\s+only|under\s+consideration|tentative|specimen|unconfirmed|disregard\w*|"
  r"histor(?:ic|ical|ically)|former\w*|wrong|cancel\w*|withdraw\w*|retir\w*|outdated|inaccurate|"
  r"not\s+(?:be\s+)?(?:applicable|valid|installed|adopted|approved|accurate|correct|reliable)|"
  r"(?:(?:these|the)\s+)?(?:generator[s]?|capacity|rating[s]?|value[s]?|unit[s]?|figures?|schedule|data)"
  r"[^.]{0,72}?\b(?:replaced|removed|decommissioned|correct(?:ion|ed)|another\s+(?:site|project)|different\s+(?:site|project)|no longer|option(?:al)?\s+only))\b",
  re.I,
)
SCHEDULE_START = re.compile(r"^Operation of (?:[1-9]\d{0,2}\s+)?(?:emergency|stand-?\s?by)\b", re.I)
THERMAL_UNITS = re.compile(r"\d\s*(?P<u>[mk]?w(?:th|e|h)?|[mk]?va)\b", re.I)


def thermal_context(cell, matches):
  require(SCHEDULE_START.match(cell) and not REVISION.search(cell), "uncertain_activity")
  for marker in THERMAL_UNITS.finditer(cell):
    require(
      marker["u"] in {"MWth", "MWTH"} and not re.match(r"\s*[/^*]", cell[marker.end() :]), "input_unit_case_or_rate"
    )
  for m in matches:
    # A numeric list is introduced by punctuation or follows another closed entry.
    # Opening prose, comparisons and free qualifiers are outside that grammar.
    prefix = cell[: m.start()].rstrip()
    require(
      prefix.endswith((":", ".", ";", "−", "-", ")", ",")) or re.search(r"\bMWth$", prefix, re.I),
      "unspecified_quantity_context",
    )
    if prefix.endswith(("-", "−")):
      require(re.search(r"(?::|[)]|MWth)\s+-$", prefix, re.I), "ambiguous_negative")


def claimant(text):
  require(not REVISION.search(text), "historical_or_revised_scope")


def compact(text):
  return " ".join(text.split())


def hash_text(text):
  return "sha256:" + sha256(text.encode()).hexdigest()


def kilowatts(value):
  amount = Decimal(value) * 1000
  require(0 < amount <= 1000000 and amount == int(amount), "integral_kilowatts")
  return int(amount)


def check_totals(text, power):
  claims = []
  for exp in [AGGREGATE, SUFFIX_SUM]:
    for m in exp.finditer(text):
      lit = m["power"]
      scale = max(0, -Decimal(lit).as_tuple().exponent)
      quantum = 10 ** (3 - scale)
      eta = kilowatts(lit)
      radius = quantum if m["name"] else 0
      require(2 * abs(eta - power) <= radius, "aggregate_disagrees")
      claims.append(dict(span=list(m.span()), stated=eta, twice_tolerance_kw=radius))
  return claims


def entries(matches):
  grouped = Counter()
  for m in matches:
    grouped[kilowatts(m["power"])] += int(m["count"])
  return [[n, kw] for kw, n in sorted(grouped.items())]


def thermal(cell, note, decision):
  """All item values are in the activity cell. Other sections are cross-checks, never donors."""
  cell, note, decision = map(compact, [cell, note, decision])
  require(
    re.search(r"\b(?:emergency|stand-?\s?by)\b", cell, re.I) and re.search(r"\bgenerators?\b", cell, re.I),
    "no_standby_scope",
  )
  require(
    not MISSING.search(cell)
    and not re.search(
      r"\b(?:about|up to|fewer than|at least|at most|over|more than|maximum of|proposed)\s+\d|\d\s*(?:-|–|—|to|or)\s*\d",
      cell,
      re.I,
    ),
    "unqualified_schedule",
  )
  matches = list(EXPLICIT.finditer(cell))
  require(matches, "no_explicit_thermal_tiers")
  thermal_context(cell, matches)
  for memo in [note, decision]:
    claimant(memo)
  for m in matches:
    require(
      not re.search(
        r"\b(?:approximately|not|excluding|except|or|less than|not to exceed)\s*$|[<>~−–+]\s*$", cell[: m.start()], re.I
      ),
      "uncertain_tier",
    )
  tiers = entries(matches)
  n = sum(k for k, w in tiers)
  power = sum(k * w for k, w in tiers)
  counts = UNIT_COUNT.findall(cell + " " + note + " " + decision)
  require(counts and all(int(v) == n for v in counts), "count_disagrees_or_missing")
  sums = [check_totals(t, power) for t in (cell, note, decision)]
  require(sums[0] or sums[1], "no_aggregate_check")
  covered = [m.span() for m in matches] + [r["span"] for r in sums[0]]
  for marker in re.finditer(r"(?:[mk]?w(?:th|e|h)?|[mk]?va|megawatts?|kilowatts?)\b", cell, re.I):
    if marker.start() and cell[marker.start() - 1].isalpha():
      continue
    require(any(start <= marker.start() < end for start, end in covered), "unparsed_power_in_cell")
  # Require all product forms, when the explanatory text provides a complete second schedule, to agree.
  corroboration = []
  for witness in (note, decision):
    other = entries(EXPLICIT.finditer(witness))
    if other:
      pieces = dict((w, q) for q, w in tiers)
      require(all(pieces.get(w, 0) >= q for q, w in other), "rival_tiers")
      corroboration.append(other)
  return dict(boundary="thermal_input", tiers=tiers), dict(
    cell=hash_text(cell),
    entries=[dict(span=list(m.span()), count=int(m["count"]), kw=kilowatts(m["power"])) for m in matches],
    checks=counts,
    aggregates=sums,
    corroboration=corroboration,
  )


def word(n):
  small = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
  tens = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
  require(0 < n < 100, "number_word_budget")
  if n < 20:
    return small[n]
  return tens[n // 10] + (" " + small[n % 10] if n % 10 else "")


def counts(m):
  n = int(m["amount"])
  if m["word"]:
    raw = compact(m["word"].lower().replace("-", " "))
    require(word(n) == raw, "number_word_mismatch")
  return n


AMOUNT = rf"(?:(?P<word>(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[ -])?[A-Za-z]+)\s+\((?P<amount>{COUNT})\))"
LINE = re.compile(
  rf"\b(?:will|would)\s+consist of (?:a total of )?{AMOUNT}\s+(?P<mw>{NUMBER})\s*[- ]\s*(?:megawatts?(?:\s*\(MW\))?|MW)\s+diesel[- ]\s*fired (?:backup )?generators?\s+that (?:will|would) be used exclusively to provide up to (?P<limit>{NUMBER})\s*(?:megawatts?(?:\s*\(MW\))?|MW) of backup emergency generation\b",
  re.I,
)
DISTRIBUTION = re.compile(rf"\b{AMOUNT} of the generators? (?:would|will) be (?:dedicated|used)\b", re.I)


def visible(raw):
  views = []
  require(len(raw) <= 4000000, "page_size")
  for backend in ("lxml", "html.parser"):
    root = BeautifulSoup(raw.decode("utf-8-sig"), backend)
    main = root.find_all("main")
    require(len(main) == 1, "single_main")
    core = main[0]
    require(not core.select("del,s,strike,[hidden],template,script,[aria-hidden=true]"), "ambiguous_visibility")
    require(
      not any(
        re.search(r"(display\s*:\s*none|opacity\s*:\s*0|visibility\s*:\s*hidden)", s.get("style", ""), re.I)
        for s in core.find_all(style=True)
      ),
      "hidden_declaration",
    )
    fields = [
      compact(z.find_next_sibling("dd").get_text(" ", strip=True))
      for z in core.find_all("dt")
      if compact(z.get_text()) == "Capacity" and z.find_next_sibling("dd")
    ]
    headers = [
      h
      for h in core.find_all(["div", "dt", "h2", "h3", "h4"])
      if h.string and compact(h.string).lower() == "project description"
    ]
    require(len(headers) == 1, "one_project_description")
    detail = headers[0].find_next_sibling()
    require(detail is not None, "missing_body")
    paragraphs = [compact(p.get_text(" ", strip=True)) for p in detail.find_all("p")]
    views.append((fields, paragraphs, compact(detail.get_text(" ", strip=True))))
  require(views[0] == views[1], "html_readers_disagree")
  return views[0]


def electrical(html):
  fields, paragraphs, main = visible(html)
  require(len(fields) == 1 and re.fullmatch(rf"{NUMBER}\s*MW", fields[0]), "one_electrical_capacity")
  require(re.search(r"\bdata (?:center|centre|hub)\b", main, re.I), "facility_context")
  claimant(main)
  require(not MISSING.search(main), "changed_context")
  require(
    not re.search(
      r"\b(?:previous(?:ly)?|still under review|correction|different|other|another)\b[^.]{0,32}\b(?:report|site|plant|project|design)\b",
      main,
      re.I,
    ),
    "unknown_context",
  )
  require(not re.search(r"\d\s*(?:[mM][Ww]|[kK][Ww])\s*/", main), "invalid_rate")
  matches = [(i, m) for i, s in enumerate(paragraphs) for m in LINE.finditer(s)]
  require(len(matches) == 1 and len(list(LINE.finditer(main))) == 1, "no_unambiguous_electrical_tier")
  i, m = matches[0]
  n = counts(m)
  prefix = paragraphs[i][: m.start()].strip()
  lead = prefix.split(". ")[-1]
  require(
    re.fullmatch(r"(?:The\s+)?[A-Z0-9][A-Za-z0-9&' .()/–-]{0,125}", lead)
    and not re.search(r"(?i)\b(?:no|not|might|only|previous|estimate|could|before|other|except)\b", lead),
    "subject_scope",
  )
  require(all(u == "MW" for u in re.findall(r"\bMW\b", m.group(), re.I)), "electrical_unit_case")
  for value in re.findall(
    rf"(?<![A-Za-z0-9])({COUNT})\s+(?:(?:diesel|emergency|standby|backup)[- ]+)*generators?\b", main, re.I
  ):
    require(int(value) == n, "conflicting_generator_total")
  kw = kilowatts(m["mw"])
  limit = kilowatts(m["limit"])
  require(limit == kilowatts(fields[0].removesuffix("MW").strip()) and limit <= n * kw, "backup_capacity_disagrees")
  breakdown = list(DISTRIBUTION.finditer(main))
  require(len(breakdown) >= 2 and sum(counts(x) for x in breakdown) == n, "purpose_counts_not_closed")
  numbers = re.findall(rf"(?<![\w.+\-–])({NUMBER})\s*[- ]?\s*(?:MW(?:th|e)?|MVA|megawatts?)\b", main, re.I)
  require(numbers and all(kilowatts(z) in {kw, limit} for z in numbers), "rival_power_in_scope")
  return dict(boundary="electrical_output", tiers=[[n, kw]]), dict(
    paragraph=i,
    span=list(m.span()),
    paragraph_sha=hash_text(paragraphs[i]),
    nameplate_sum_kw=kw * n,
    declared_limit_kw=limit,
    roles=[counts(x) for x in breakdown],
  )


def docket(html):
  views = []
  for backend in ("lxml", "html.parser"):
    root = BeautifulSoup(html.decode("utf-8-sig"), backend)
    tags = root.find_all("h1")
    require(len(tags) == 1, "single_landing_title")
    heading = compact(tags[0].get_text(" ", strip=True))
    require("/A001" in heading and not MISSING.search(heading), "unrecognized_filing")
    views.append(heading)
  ids = DUTY.findall(views[0])
  require(views[0] == views[1] and len(ids) == 1, "landing_identity")
  return ids[0]
