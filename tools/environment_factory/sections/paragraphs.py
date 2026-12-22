"""Allow explicit counts and per-generator duties in separate clauses of the same project description."""

from __future__ import annotations
import re
from texsys.environments.contracts import require, Outside
import nameplates as names
import balances
from inventory import LIMITED, CHANGE
import changeover

OPEN = re.compile(
  rf"\b(?:will|would) (?:include|consist of) (?:a total of )?{names.AMOUNT} "
  rf"diesel[- ]fired (?:backup )?generator(?:s| sets) that (?:would|will) be used exclusively to provide up to "
  rf"(?P<limit>{names.NUMBER}) (?:megawatts?(?: \(MW\))?|MW) of backup emergency generation\b",
  re.I,
)
EACH = re.compile(
  rf"(?<!\S)(?:{names.AMOUNT} (?:of the )?generators? (?:would|will) each|Each generator (?:would|will)) "
  rf"have a (?:generating )?capacity of (?P<mw>{names.NUMBER}) MW(?=\.?(?:$|,? and |\. ))",
  re.I,
)
POWER = re.compile(r"(?<![A-Za-z])(?:megawatts?|kilowatts?|[mk]?w(?:th|e|h)?|[mk]?va)\b", re.I)
OTHER = re.compile(
  r"\b(?:previous(?:ly)?|under review|correction|different|other|another)\b[^.]{0,32}\b(?:report|site|plant|project|design)\b",
  re.I,
)
COUNT = re.compile(
  rf"(?<![\w.])(?P<n>{names.COUNT})\s+(?:(?:diesel|emergency|standby|backup)[- ]+)*generators?\b", re.I
)


def audit_clauses(main, spans):
  for marker in POWER.finditer(main):
    if any(a <= marker.start() < b for a, b in spans):
      require(marker.group() in {"MW", "megawatts", "megawatt"}, "unit_case_or_dimension")
      continue
    # A transformer apparent-power nameplate has no place in a generator tally.
    suffix = main[marker.end() :]
    require(
      marker.group() == "MVA"
      and re.match(r" transformers?\b", suffix, re.I)
      and re.fullmatch(r".*(?<![\w.+-/])\d+(?:/\d+)*\s+", main[: marker.start()]),
      "unbound_electrical_claim",
    )


def read(html):
  fields, ps, body = names.visible(html)
  require(len(fields) == 1 and re.fullmatch(rf"{names.NUMBER}\s*MW", fields[0]), "one_electrical_capacity")
  require(" ".join(ps) == body and re.search(r"\bdata cent(?:er|re)\b", body, re.I), "incomplete_description")
  names.claimant(body)
  require(
    not names.MISSING.search(body) and not LIMITED.search(body) and not CHANGE.search(body) and not OTHER.search(body),
    "changed_context",
  )
  starts = list(OPEN.finditer(body))
  require(len(starts) == 1, "no_unambiguous_electrical_tier")
  header = starts[0]
  lead = body[: header.start()].strip().split(". ")[-1]
  require(
    re.fullmatch(r"(?:The )?[A-Z0-9][A-Za-z0-9&' .()/–-]{0,125}", lead)
    and not re.search(r"\b(?:no|not|might|only|previous|estimate|could|before|other|except)\b", lead, re.I),
    "subject_scope",
  )
  ceiling = names.kilowatts(header["limit"])
  require(ceiling == names.kilowatts(fields[0].removesuffix("MW").strip()), "service_disagreement")
  count = names.counts(header)
  amounts = list(EACH.finditer(body))
  require(amounts and (len(amounts) == 1 or all(x["amount"] for x in amounts)), "ambiguous_nameplate_groups")
  corroboration = [int(x["n"]) for x in COUNT.finditer(body)]
  require(corroboration or all(x["amount"] for x in amounts), "independent_count")
  rows = []
  spans = [header.span()]
  for m in amounts:
    require(m.start() > header.end() and body[: m.start()].endswith(". "), "unqualified_statement")
    kw = names.kilowatts(m["mw"])
    n = names.counts(m) if m["amount"] else count
    spans.append(m.span())
    rows.append(("whole", "electrical_output", n, kw, None))
  audit_clauses(body, spans)
  claims = [balances.Claim("electrical_output", "service_ceiling", ceiling)]
  record, checks = balances.close(rows, [count, *corroboration], claims)
  return record, dict(verification=checks, body=names.hash_text(body), ranges=[list(s) for s in spans])


def electrical(html):
  record, checks = physical(html)
  changeover.validate(dict(field="facility", family="changeover", observed=record, study=changeover.STUDY))
  return record, checks


def physical(html):
  try:
    result, receipt = names.electrical(html)
  except Outside as e:
    if str(e) != "no_unambiguous_electrical_tier":
      raise
    record, checks = read(html)
    return record, dict(style="sentences", checks=checks)
  _, _, body = names.visible(html)
  require(not LIMITED.search(body) and not CHANGE.search(body), "changed_context")
  audit_clauses(body, [m.span() for m in names.LINE.finditer(body)])
  return result, dict(style="enumeration", checks=receipt)
