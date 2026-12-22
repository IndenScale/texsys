"""Validate all visible item products before exposing the item list to the original parser."""

from __future__ import annotations
import re
import nameplates as names
import balances
from texsys.environments.contracts import require


ONE = re.compile(
  rf"\bcombustion activity comprises (?P<n>{names.COUNT}) (?:diesel[- ]fuelled )?(?:standby |emergency )*generators\. Each generator has a thermal input of (?P<kw>{names.NUMBER}) MW(?:th)?(?=\.)"
)
PRODUCT = re.compile(rf"\s*=\s*(?P<power>{names.NUMBER})\s*MW(?:TH|th)\b")
TOTAL = re.compile(rf"\b(?:Total|TOTAL)\s*=\s*(?P<power>{names.NUMBER})\s*MW(?:TH|th)\b")
DOMAIN = "thermal_input"


def reconcile(text, note, extra):
  masks = []
  terms = []
  items = []
  for m in names.EXPLICIT.finditer(text):
    product = PRODUCT.match(text, m.end())
    if product:
      masks.append(product.span())
    items.append(
      (
        "fleet",
        DOMAIN,
        int(m["count"]),
        names.kilowatts(m["power"]),
        names.kilowatts(product["power"]) if product else None,
      )
    )
  for m in TOTAL.finditer(text):
    masks.append(m.span())
    terms.append(balances.Claim(DOMAIN, "sum", names.kilowatts(m["power"])))
  require(not masks or len(masks) == text.count("="), "unread_equation")
  confirmations = []
  for statement in [note, extra]:
    for m in ONE.finditer(statement):
      rows = [(int(m["n"]), names.kilowatts(m["kw"]))]
      require([(e[2], e[3]) for e in items] == rows, "explicit_unit_disagrees")
      confirmations.append(dict(source=names.hash_text(statement), claim=list(m.span()), n=rows[0][0], kw=rows[0][1]))
  for field in (text, note, extra):
    for m in names.AGGREGATE.finditer(field):
      digits = m["power"].partition(".")[2]
      terms.append(
        balances.Claim(DOMAIN, "sum", names.kilowatts(m["power"]), 10 ** (3 - len(digits)) if m["name"] else 0)
      )
  # Alias only the complete per-unit form that has just independently matched both count and duty.
  align = lambda m: m.group().replace("combustion activity comprises", "combustion plant comprises")  # noqa:E731
  aligned = tuple(ONE.sub(align, statement) for statement in [note, extra])
  proof = {}
  if masks or confirmations:
    counts = [int(n) for s in [text, *aligned] for n in names.UNIT_COUNT.findall(s)]
    _, proof = balances.close(items, counts, terms)
  clear = list(text)
  for a, b in masks:
    clear[a:b] = " " * (b - a)
  return (
    "".join(clear),
    *aligned,
    dict(equations=[list(p) for p in masks], confirmations=confirmations, arithmetic=proof),
  )
