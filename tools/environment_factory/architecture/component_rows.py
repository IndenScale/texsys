"""Independent evidence from sectional component quantities, with the caption and full cell grid linked in Chrome."""

from __future__ import annotations
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fabric_tables import source, Outside, require, integer  # noqa:E402

REQUIRED = {"nodes", "units", "leaves", "spines", "node_leaf", "leaf_spine"}
LABELS = {
  "leaves": r"(?:[a-z0-9 ().-]+ - )?compute (?:leafs?|leaves)(?: - (?:ac|dc))?",
  "spines": r"(?:[a-z0-9 ().-]+ - )?compute spines?(?: - (?:ac|dc))?",
  "node_leaf": r"(?:dgx|node|compute node)[ -]+leaf cables?",
  "leaf_spine": r"(?:leaf[ -]+spine|spine[ -]+leaf) cables?",
}


def schedule(table, place, visible, caption):
  for tag in (table, *table.parents, *table.find_all(True)):
    source.shown(tag)
  require(
    not table.find("table") and not table.find_parent("table") and not table.find(["sup", "tfoot", "abbr"]),
    "ambiguous_bill_scope",
  )
  matrix = table.find_all("tr")
  require(2 <= len(matrix) <= 512, "bill_depth")
  grid = [
    [
      (source.span(c, "rowspan"), source.span(c, "colspan"), source.words(c))
      for c in r.find_all(["td", "th"], recursive=False)
    ]
    for r in matrix
  ]
  signature = source.optical(grid)
  names = table.find_all("caption", recursive=False)
  require(len(names) == 1, "no_bill_caption")
  label = source.words(names[0])
  require(
    visible
    and visible["match"]
    and caption
    and caption["shown"]
    and signature == caption["grid"] == visible["shape"]
    and re.sub(r"\s+", "", label) == caption["caption"],
    "bill_view_disagrees",
  )
  # Both scale coordinates are mandatory. No extrapolation from a ratio.
  pat = r"(?:Table [1-9]\d* )?Major components of the ([1-9][\d,]*) SUs?, ([1-9][\d,]*)-node [A-Za-z0-9 -]+(?: \((?:AC|DC) Version\))? ?#?"
  match = re.fullmatch(pat, label, re.I)
  require(match and len(re.findall(r"\d+\s*(?:SU|[- ]node)", label, re.I)) == 2, "unspecified_scale")
  facts = dict(units=integer(match[1]), nodes=integer(match[2]))
  require(
    len(grid[0]) == 3
    and all(r == c == 1 for r, c, _ in grid[0])
    and [v.casefold() for _, _, v in grid[0]] == ["count", "component", "recommended model"],
    "unknown_bill_schema",
  )
  sections = set()
  section = None
  rows = {}
  extra = []
  first = False
  family = None
  for i, row in enumerate(grid[1:], 1):
    if len(row) == 1:
      span, width, name = row[0]
      section = name.casefold()
      require(span == 1 and width == 3 and section and section not in sections, "ambiguous_bill_section")
      sections.add(section)
      first = True
      continue
    require(len(row) == 3 and all(r == c == 1 for r, c, _ in row) and section is not None, "merged_bill_cell")
    count, description, model = (v for _, _, v in row)
    label_lower = description.casefold()
    machine = re.fullmatch(r"([a-z0-9]+) compute and racks", section)
    if first and (machine or section == "nodes"):
      family = machine[1] if machine else None
      valid = (family and label_lower.startswith(family + " ")) or re.fullmatch(
        r"(?:gpu|compute|dgx) nodes?", label_lower
      )
      require(
        "nodes" not in rows
        and valid
        and integer(count) == facts["nodes"]
        and not re.search(r"rack|spare|optional|power|control|management|unfinished", label_lower),
        "unconfirmed_node_count",
      )
      rows["nodes"] = [i, count, description, model]
    first = False
    if section != "compute fabric":
      continue
    require(not re.search(r"\b(?:spare|optional|or|alternative|including|backup)\b", label_lower), "conditional_role")
    roles = [k for k, p in LABELS.items() if re.fullmatch(p, label_lower)]
    if not roles:
      # Unmodeled optics cannot establish a cable count. Other line items could be alternative obligations.
      require(
        re.fullmatch(r"(?:twin port )?(?:osfp )?transceivers? on [a-z0-9 <>-]+", label_lower)
        and not re.search(r"cable|switch|spare|optional", label_lower),
        "unclear_compute_item",
      )
      extra.append([i, count, description, model])
      continue
    require(
      len(roles) == 1 and roles[0] not in facts and model and model not in ("-", "–", "—"),
      "duplicate_or_incomplete_role",
    )
    k = roles[0]
    if k == "node_leaf" and label_lower.startswith("dgx"):
      require(family in (None, "dgx"), "unrelated_family")
    facts[k] = integer(count)
    rows[k] = [i, count, description, model]
  require("nodes" in rows, "missing_node_witness")
  require(facts.keys() == REQUIRED, "incomplete_roles")
  return dict(location=place, shape=signature, caption=label, values=facts, roles=rows, other=extra)


def extract(text, engine, visi, captions):
  doc = BeautifulSoup(text, engine)
  data = []
  tables = doc.find_all("table")
  require(len(tables) <= 256, "too_many_tables")
  for i, tag in enumerate(tables):
    header = tag.find("tr")
    if not header:
      continue
    tokens = [source.words(c).casefold() for c in header.find_all(["td", "th"])]
    if not {"component", "count"} <= set(tokens) or "compute fabric" not in source.words(tag).casefold():
      continue
    key = f"table/{i}"
    try:
      value = schedule(tag, key, visi.get(key), captions[i] if i < len(captions) else None)
    except Outside as exc:
      value = dict(location=key, reason=str(exc))
    data.append(value)
  return data


def read_tables(raw, views, captions):
  try:
    text = raw.decode("utf-8-sig")
  except UnicodeError:
    raise Outside("invalid_bill_encoding") from None
  a = extract(text, "lxml", views, captions)
  b = extract(text, "html.parser", views, captions)
  require(a == b, "competing_bill_parsers")
  return a
