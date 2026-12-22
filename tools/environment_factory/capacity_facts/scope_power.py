"""Bind closed power declarations to their printed object, role, phase and precision. No site defaults."""

from __future__ import annotations
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
import re
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "observations")]
import visible_bounds as extent  # noqa:E402
from visible_bounds import audit, text  # noqa:E402
from clauses import Candidate  # noqa:E402
from pdf_geometry import Incomplete, require  # noqa:E402

__all__ = ["extent", "audit", "require", "Incomplete", "TRIGGER", "parse", "expressions", "combine", "POLICY"]
POLICY = tomllib.loads((HERE / "scope_rules.toml").read_text())
ID = POLICY["identity"]
IT = POLICY["it"]
RACK = POLICY["rack"]
LIMITS = POLICY["quantity"]


def choice(strings):
  return "(?:" + "|".join(re.escape(s) for s in sorted(strings, key=lambda v: (-len(v), v))) + ")"


TIME = rf"(?:{choice(ID['time'])}|phase[1-9][0-9]?[a-z]?)"
SCOPE = choice(ID["local"]) + r"(?:[a-z]|[1-9][0-9]?[a-z]?)"
NUM = r"(?:[1-9][0-9]{0,5}|0)(?:\.[0-9]{1," + str(LIMITS["decimals"]) + "})?"
VALUE = rf"(?P<number>{NUM})(?P<unit>kw|mw)"
PHASE = rf"(?:(?P<when>{TIME}):?)?"
LOCAL = rf"(?:(?P<where>{SCOPE}):)?"
QUAL = rf"(?P<amount>{choice(IT['max'])})?"
LABEL = rf"(?P<qualifiers>{choice(IT['qualities'])}{{0,2}})(?P<term>{choice(IT['terms'])})"
TAIL = rf"(?P<basis>{choice(ID['basis'])})?(?P<post>{TIME})?\.?"
PREFIX = LOCAL + PHASE
POWER = (
  re.compile(
    PREFIX
    + rf"(?P<limit>{choice(IT['max'])})?"
    + LABEL
    + r"(?::|:upto|of|is|ofupto|isratedat)?"
    + QUAL
    + VALUE
    + r"(?P<expanded>\(megawatts?\)|\(kilowatts?\))?"
    + TAIL
  ),
  re.compile(PREFIX + QUAL + VALUE + r"(?:-|of|\()?" + LABEL + r"\)?" + TAIL),
)
SUBJECT = choice(RACK["subjects"])
LEAD = rf"(?:(?P<special>hotspots)|(?P<verb>{choice(RACK['verbs'])})|(?P<topic>{choice(RACK['topic'])}):?)?"
PEAK = (
  re.compile(
    PHASE
    + LEAD
    + r"(?P<max>upto|maximum|max)"
    + VALUE
    + rf"(?:(?:per|/)(?P<subject>{SUBJECT}))?(?P<condition>{choice(RACK['constraints'])})?\.?"
  ),
  re.compile(PHASE + rf"(?P<max>maximum|max)(?:power)?densityper(?P<subject>{SUBJECT}):?" + VALUE + r"\.?"),
  re.compile(
    PHASE + r"(?P<max>maximum|max)(?P<topic>rackdensity|cabinetdensity|rackpower|cabinetpower):?" + VALUE + r"\.?"
  ),
)
TRIGGER = re.compile(r"[0-9](?:[km]w|kva|mva)")
NEGATIVE = re.compile(
  r"(?:^|[,:;/()])(?:not|no|exclu|inclu|less(?:than)?|except|possible|sample|example|invalid|assumed|draft|estimated|forecast|planned|proposed|future|increment|additional|per|average|existing|initial|current|including|maximum|minimum|upto|nominal|only|phase|approx|tobe|unavailable|[+-])"
)
FOLLOW = re.compile(
  r"(?:per|each|with|outside|unless|if|without|not|except|exclu|inclu|subjectto|basedon|minus|excluding|less|plus|but|and|for|or|planned|atfull|remaining|only|average|estimated|including|additional|to[0-9]|[(/+–−±-])"
)


def value(number, unit, kind, subject, phase, relation):
  scale = {"kw": 1000, "mw": 1000000}[unit]
  watts = Fraction(number) * scale
  digits = len(number.partition(".")[2])
  step = Fraction(scale, 2 * 10**digits)
  require(step < watts and watts.denominator == 1, "resolution_or_range")
  if kind == "rack":
    require(unit == "kw" and watts <= 1000 * LIMITS["per_rack_max_kw"], "rack_out_of_range")
  else:
    require(watts + step <= LIMITS["it_upper_kw"] * 1000, "it_out_of_range")
  return dict(
    role=kind,
    subject=subject or "unspecified",
    phase=phase or "unspecified",
    relation=relation,
    watts=int(watts),
    half_step_w=[step.numerator, step.denominator],
    unit=unit,
  )


def parse(s):
  if len(s) > 100 or not TRIGGER.search(s):
    return None
  for pattern in PEAK:
    q = pattern.fullmatch(s)
    if not q:
      continue
    g = q.groupdict()
    subject = g.get("subject")
    topic = g.get("topic") or ""
    noun = next((v for v in RACK["subjects"] if v in topic), None)
    if subject and noun and subject != noun:
      return None
    if not subject and not noun:
      return None
    if g.get("special"):
      subject = "hotspot/" + subject
    return value(q["number"], q["unit"], "rack", subject or noun, g.get("when"), "ceiling")
  for i, pattern in enumerate(POWER):
    q = pattern.fullmatch(s)
    if not q:
      continue
    g = q.groupdict()
    if s.count("(") != s.count(")") or s.count("(") > 1:
      return None
    if g["term"] == "it" and (not i or g["qualifiers"]):
      return None
    if g.get("expanded") and (g["expanded"].startswith("(mega") != (q["unit"] == "mw")):
      return None
    if g["when"] and g["post"] or g["where"] and g["basis"]:
      return None
    if g.get("limit") and g["amount"] or s.count("upto") > 1:
      return None
    level = "ceiling" if g.get("limit") or g["amount"] or "upto" in s else "printed"
    return value(q["number"], q["unit"], "it", g["where"] or g["basis"], g["when"] or g["post"], level)
  return None


def category(s):
  if re.search(r"(?:cabinet|rack)", s):
    return "rack_unbounded"
  if re.search(r"(?:mva|kva|mwh|kwh|kv[0-9])", s):
    return "other_unit"
  if re.search(r"(?:generat|ups|utility|substation|transformer|electrical)", s):
    return "upstream"
  if re.search(r"(?:it(?:power|capacity|load)|[km]w-?it)", s):
    return "it_unbounded"
  return "other_power"


def context(block, items):
  for other, other_bullet in items:
    if other is block:
      continue
    same = abs(other.y - block.y) < 0.65 * block.size
    above = 0.47 * block.size < block.y - other.y < 2.46 * block.size
    below = 0.47 * block.size < other.y - block.y < 2.15 * block.size
    left = block.x - other.box[2]
    right = other.x - block.box[2]
    near = abs(other.x - block.x) < 2 * block.size
    if same and ((-0.2 * block.size <= left < 2.3 * block.size) or (-0.2 * block.size <= right < 2.3 * block.size)):
      if other.text not in text.BULLETS and other.text not in ("\uf079", "\uf0a7", "\uf0b7"):
        return "neighboring_context"
    if (
      near
      and above
      and (
        NEGATIVE.search(other.text)
        or re.search(
          r"(?:not|except|or|average|planned|excluding|approx|to|up|no|per|less|additional|of|[x+-])$", other.text
        )
      )
    ):
      return "preceding_qualifier"
    if near and below:
      if FOLLOW.match(other.text):
        return "following_qualifier"
      # A close, aligned continuation may contain an unknown limitation even without a familiar prefix.
      if (
        not other_bullet
        and other.y - block.y < 1.5 * block.size
        and abs(other.x - block.x) < block.size
        and 0.76 < other.size / block.size < 1.26
        and not TRIGGER.search(other.text)
      ):
        return "unclosed_statement"
  return None


def expressions(marks):
  items = text.blocks(audit.rows(marks))
  candidates = []
  issues = []
  for c, _ in items:
    if not TRIGGER.search(c.text):
      continue
    try:
      parsed = parse(c.text)
      if parsed:
        reason = context(c, items)
        if reason:
          issues.append(dict(reason=reason, box=c.stamp(), values=parsed))
        else:
          candidates.append(Candidate("clause", parsed["role"], c, c, parsed))
      else:
        issues.append(dict(reason=category(c.text), box=c.stamp()))
    except Incomplete as ex:
      issues.append(dict(reason=str(ex), box=c.stamp()))
  return candidates, issues


def group(v):
  name = v["subject"]
  if v["role"] == "rack":
    name = "hotspot" if name.startswith("hotspot/") else "cabinet"
  return v["role"], name, v["phase"]


def combine(records):
  """An unread positive or a second value blocks the whole scope even if another anchor was visible."""
  groups = defaultdict(list)
  for i, r in enumerate(records):
    groups[group(r["values"])].append(i)
  facts = []
  unresolved = []
  for key, indices in sorted(groups.items()):
    values = [records[i]["values"] for i in indices]
    comparable = {(v["watts"], tuple(v["half_step_w"]), v["relation"]) for v in values}
    if len(comparable) != 1 or not all(records[i]["status"] == "pass" for i in indices):
      reason = "conflict" if len(comparable) > 1 else "incomplete"
      unresolved.append(dict(reason=reason, scope=list(key), observations=indices))
    else:
      facts.append(dict(scope=list(key), values=values[0], observations=indices))
  return facts, unresolved
