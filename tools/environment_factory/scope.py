"""Section ownership, count qualifiers and typed hardware columns for independent inventory checks."""

from __future__ import annotations

import re

INEXACT = re.compile(
  r"\b(?:approx\w*|about|nearly|roughly|around|estimated?|(?:more|fewer|less|greater) than|at most|"
  r"at least|over|up to|maximum)\s+(?:of\s+)?\d|[~≈≥≤]\s*\d",
  re.I,
)
AMBIGUOUS = re.compile(
  r"\b(?:approx\w*|about|nearly|roughly|around|estimated?|[mf](?:ore|ewer) than|(?:less|greater) than|"
  r"at (?:most|least)|over|up to|maximum|optional|projected|proposed|planned|forecast|example|"
  r"on demand|on request|subject to|subset|per socket|virtual|logical|only on|GCDs?|MIG|tiles?)\b|[~≈≥≤]",
  re.I,
)
RESTRICTED = re.compile(r"\b(?:for|on|within|across)\s+(?:only\s+)?(?:[\d,]+|some)\s+(?:[\w-]+\s+){0,3}nodes?\b", re.I)
ACCELERATOR = re.compile(r"\b(?:GPU|APU|accelerator)s?\b", re.I)
NO_COUNT = re.compile(
  r"\b(?:login|management|storage|head|queue|scheduler|partition limits?|statistics|"
  r"jobs?|credits?|availability|example|training results|memory|VRAM|G[ib]B|GiB|"
  r"throughput|TDP|clock|speed|capacity|cores?|RAM|bandwidth|peak)\b",
  re.I,
)
UNRELATED_SECTION = re.compile(
  r"\b(?:login|management|storage|head|queue|scheduler|partition limits?|"
  r"statistics|jobs?|credits?|example|tutorial|planned|retired)\b",
  re.I,
)
POSITIVE = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)")
MODEL = re.compile(r"\b[A-Za-z]{1,6}\d{2,5}[a-zA-Z]{0,3}\b")
KEYS = re.compile(r"^block\[(\d+)\]|^table\[(\d+)\]")


def text(node):
  return " ".join(" ".join(node.stripped_strings).split())


def section_paths(doc):
  paths = {}
  owners = {}
  for seq, node in enumerate(doc.select("h1,h2,h3,h4,h5,h6,table,p,li,dd")):
    if node.name.startswith("h"):
      rank = int(node.name[1])
      owners = {k: v for k, v in owners.items() if k < rank}
      owners[rank] = (seq, text(node))
      continue
    paths[id(node)] = tuple(owners.values())
  return paths


def related(pair):
  a, b = pair
  sa, sb = a[0], b[0]
  if sa == sb:
    return True
  if not sa or not sb:
    # Link a stand-first to a specification only if both identify the same hardware model.
    return bool(a[1] & b[1])
  n = min(len(sa), len(sb))
  if sa[:n] == sb[:n]:
    return True
  if sa[0] != sb[0]:
    return False
  return bool(a[1] & b[1]) and (bool(a[2] & b[2]) or (len(sa) >= 2 and len(sb) >= 2 and sa[1] == sb[1]))


def consistent(doc, e, fields):
  paths = section_paths(doc)
  blocks = doc.select("p,li,dd")
  tables = doc.select("table")
  sources = []
  for role in fields:
    matches = []
    for claim in e.fields.get(role, ()):
      match = KEYS.match(claim["locator"])
      if not match:
        continue
      node = blocks[int(match[1])] if match[1] else tables[int(match[2])]
      path = paths.get(id(node), ())
      title = path[0][1] if path else ""
      own = set(re.findall(r"\b[A-Z][A-Z0-9-]{2,}\b", title)) - {"CPU", "GPU", "HPC", "DGX", "GPU-BASED"}
      local = set(re.findall(r"\b[A-Z][A-Z0-9-]{2,}\b", text(node)))
      matches.append((path, set(MODEL.findall(text(node))), own & local))
    if not matches:
      return False
    sources.append(matches)
  if any(len(m) > 16 for m in sources):
    return False
  # Joining the terms of an arithmetic coincidence across sibling sections is not evidence.
  return any(
    all(any(related((primary, value)) for value in others) for others in sources[1:]) for primary in sources[0]
  )


def headings(table):
  node = table.find_previous(["h1", "h2", "h3", "h4", "h5", "h6"])
  return text(node)[:100] if node else ""


def identity(table, rows):
  models = [v for k, v in rows if re.fullmatch(r"Models?|Hardware|Partition|System name", k, re.I)]
  cards = [v for k, v in rows if re.fullmatch(r"(?:GPUs?|APUs?|accelerators?)(?:\s*\([a-z0-9 -]+\))?", k, re.I)]
  if len(models) == 1:
    return models[0]
  if not models and len(cards) == 1 and cards[0] and not NO_COUNT.search(cards[0]):
    title = headings(table)
    if title and ACCELERATOR.search(title) and not UNRELATED_SECTION.search(title):
      return title
  return None


def totals(rows):
  return [
    v
    for k, v in rows
    if re.fullmatch(
      r"(?:(?:aggregate|total)(?: number of)?\s+(?:GPU|APU|accelerator)s?|"
      r"(?:GPU|APU|accelerator)s?\s+(?:aggregate|total))",
      k,
      re.I,
    )
  ]


def inventory_axis(header, values):
  if len(header) != len(values) or len(values) < 3 or not ACCELERATOR.search(values[0]) or NO_COUNT.search(values[0]):
    return None
  if AMBIGUOUS.search(values[0]):
    return None
  pair = []
  for role in (r"(?:count |number )?per (?:compute )?node", r"(?:aggregate|system total|total)(?: count)?"):
    cells = [s for h, s in zip(header, values, strict=True) if re.fullmatch(role, h, re.I)]
    if len(cells) != 1 or not POSITIVE.fullmatch(cells[0]):
      return None
    pair.append(int(cells[0].replace(",", "")))
  return tuple(pair)


def aggregate_axes(doc, e):
  """A horizontal inventory complements an explicit system size only. No inference by dividing totals."""
  for i, t in enumerate(doc.select("table")):
    rows = [[text(c) for c in row.find_all(["td", "th"], recursive=False)] for row in t.select("tr")]
    if not rows or UNRELATED_SECTION.search(headings(t)):
      continue
    for j, row in enumerate(rows[1:], 1):
      pair = inventory_axis(rows[0], row)
      if not pair or not all(pair):
        continue
      loc = f"table[{i}]/tr[{j}]"
      for (key, unit), n in zip(
        (("accelerators", "package/node"), ("site_accelerators", "package")), pair, strict=True
      ):
        e.add(key, n, unit, loc, str([rows[0], row]))


def unsupported_power_rows(line):
  return bool(
    re.search(
      r"\b(?:number of|racks? (?:at|@))\s+(?:up to|at least|about|from|approximately|"
      r"maximum|(?:\d+[.,]?\d*)\s*[-–—]\s*\d+)(?=[^;]{0,35}\b[mk]w\b)",
      line,
      re.I,
    )
  )
