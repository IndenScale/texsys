"""Read typed inventory records while preserving cell ownership.

No data-set name or product lookup. Evaluate both parsers on identical source bytes.
An observed row can be projected separately. It cannot imply an aggregate site inventory.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
import tomllib
import unicodedata

from bs4 import BeautifulSoup

from intake import digest, encode
import scope

SPEC = tomllib.loads(Path(__file__).with_name("columns.toml").read_text())
RULES = {role: re.compile("(?:" + "|".join(patterns) + ")", re.I) for role, patterns in SPEC["columns"].items()}
LIMIT = SPEC["policy"]


def normalize(s):
  return " ".join(unicodedata.normalize("NFKC", s).split())


def role(text):
  matches = [key for key, pattern in RULES.items() if pattern.fullmatch(normalize(text).strip(" :"))]
  if len(matches) > 1:
    raise Reject("ambiguous_header")
  return matches[0] if matches else None


class Reject(ValueError):
  pass


@dataclass(frozen=True)
class Cell:
  table: int
  row: int
  col: int
  value: str
  heading: bool

  @property
  def name(self):
    return f"table[{self.table}]/tr[{self.row}]/cell[{self.col}]"

  def receipt(self):
    return dict(locator=self.name, hash=digest(self.value.encode()))


def grid(table, seq):
  occupied = {}
  rows = [r for r in table.select("tr") if r.find_parent("table") is table]
  if not rows or len(rows) > LIMIT["max_rows"] or table.find("table"):
    raise Reject("incompatible_table")
  width = 0
  for i, row in enumerate(rows):
    col = 0
    for j, source in enumerate(row.find_all(["th", "td"], recursive=False)):
      while (i, col) in occupied:
        col += 1
      try:
        nr, nc = [int(source.get(key, "1")) for key in ("rowspan", "colspan")]
      except (ValueError, TypeError) as exc:
        raise Reject("bad_span") from exc
      if not (1 <= nr <= len(rows) - i and 1 <= nc <= LIMIT["max_cells"] - col):
        raise Reject("span_bounds")
      content = normalize(source.get_text(" ", strip=True))
      if len(content) > 4096:
        raise Reject("cell_bounds")
      cell = Cell(seq, i, j, content, source.name == "th")
      for r in range(i, i + nr):
        for c in range(col, col + nc):
          if (r, c) in occupied:
            raise Reject("cell_overlap")
          occupied[r, c] = cell
      col += nc
    width = max(width, col)
  return [[occupied.get((r, c)) for c in range(width)] for r in range(len(rows))]


def fields(header, values):
  grouped = defaultdict(list)
  for key, item in zip(header, values, strict=True):
    if key is None or item is None:
      continue
    semantic = role(key.value)
    if semantic:
      grouped[semantic].append((key, item))
  if "quantity" in grouped and "object" in grouped:
    grouped["count"].extend(grouped["quantity"])
  return grouped


def single(g, k, required=False):
  values = g.get(k, [])
  if len(values) > 1:
    raise Reject("multiple_" + k)
  if not values:
    if required:
      raise Reject("missing_" + k)
    return None
  return values[0][1]


def owner(table):
  headings = []
  depth = 7
  for heading in table.find_all_previous(["h1", "h2", "h3", "h4", "h5", "h6"]):
    if int(heading.name[1]) < depth:
      headings.append(heading)
      depth = int(heading.name[1])
      if depth == 1:
        break
  caption = table.find("caption")
  return " ".join(normalize(item.get_text(" ", strip=True)) for item in (*reversed(headings), caption) if item)


def inventory_records(data):
  """Emit column, key/value or transposed records. Do not cross a spanning section."""
  if not data or not data[0]:
    return
  head = data[0]

  def relevant(row):
    return {role(c.value) for c in row if c}

  if (
    len(head) >= 2 and "count" in relevant([r[0] for r in data]) and {"per", "device"} & relevant([r[0] for r in data])
  ):
    keys = [r[0] for r in data]
    for j in range(1, len(head)):
      vals = [r[j] for r in data]
      label = head[j] if head[j] and not role(head[j].value) and head[0] and role(head[0].value) == "field" else None
      yield "columns", j, fields(keys, vals), label, vals
    return
  begin = None
  for i, row in enumerate(data[:4]):
    roles = relevant(row)
    if "count" in roles or "quantity" in roles and "object" in roles:
      begin = i
      head = row
      break
  if begin is None:
    return
  if len({c for c in head if c}) != len(head):
    raise Reject("mixed_header_depth")
  label = None
  inherited = {}
  for i, row in enumerate(data[begin + 1 :], begin + 1):
    present = {c for c in row if c and c.value}
    if not present:
      continue
    if len(present) == 1:
      label = next(iter(present))
      inherited.clear()
      continue
    selected = list(row)
    for j, (key, c) in enumerate(zip(head, row, strict=True)):
      if role(key.value) not in ("object", "group"):
        continue
      if c and c.value:
        inherited[j] = c
      elif c and j in inherited and j == 0:
        selected[j] = inherited[j]
    yield "rows", i, fields(head, selected), label, selected


BOUND = re.compile(
  r"\b(?:up to|down to|more than|at least|over|under|max(?:imum)?|limits?|per job|requested|projected|estimated|"
  r"circa|about|approx[\w.]*|virtual|MIG|vGPU|GCDs?|tiles?|logical|planned|optional|theoretical|"
  r"benchmarks?|forecast|preemptible|interactive|shared(?! (?:L[1-4] )?cache)|retired|login|management|simulation|examples?|"
  r"availability|allocation|quota|emulated|equivalent|previous|historic(?:al)?|legacy|subset|eligible|sample|only on|on demand|hypothetical|decommissioned|archived|removed|maintenance only|canceled|cancelled|old (?:cluster|system))\b|[~≈≥≤<>]",
  re.I,
)
DEVICE = re.compile(r"\b(?:GPU|APU|accelerator|graphics card)s?\b", re.I)
MODEL = r"(?!(?:PCIE|DDR|HBM|NVME)\b)[A-Za-z]{1,7}\d{1,5}[A-Za-z0-9]*(?:-[A-Za-z0-9]+)*"
MULT = re.compile(
  r"(?<![\d.\w,+/~-])([1-9]\d?)\s*[x×]\s*((?:[A-Za-z]{2,18}[ ®™-]+){0,4}"
  + MODEL
  + r")\b(?:\s+(GPU|APU|accelerator)s?\b)?",
  re.I,
)
SIMPLE = re.compile(r"([1-9]\d?)(?:\s*\(([1-9]\d?) per (?:package|superchip|node)\))?", re.I)
CONFLICT = re.compile(
  r"\b(?:or|plus|additional|extra|mixed|per socket|per rack|per CPU|per chassis|per blade|per card|each socket|total|extended by|between|additional)\b|(?<![a-z0-9])\d+\s*[-–+/,]\s*\d+(?!\w)|\b\d+g\.\d+gb\b",
  re.I,
)


def exact(text, max_value):
  if text.startswith("0") or not scope.POSITIVE.fullmatch(text):
    raise Reject("non_integer_count")
  n = int(text.replace(",", ""))
  if not 1 <= n <= max_value:
    raise Reject("out_of_bounds")
  return n


def counted_nodes(cell, table):
  value = cell.value
  if not value.endswith("*"):
    return exact(value, 100000), None
  n = exact(value[:-1].strip(), 100000)
  # A single marker and its arithmetic breakdown must be located within the same block.
  markers = []
  for j, elem in enumerate(table.find_next_siblings(limit=5)):
    if elem.name != "p":
      break
    raw = normalize(elem.get_text(" ", strip=True))
    if raw.startswith("*"):
      markers.append((j, raw))
  if len(markers) != 1:
    raise Reject("unbound_marker")
  position, s = markers[0]
  if (
    not s.startswith("* ")
    or len(s) > 600
    or BOUND.search(s)
    or re.search(r"\b(?:some|per|except|excluded|including|future|out of|not yet)\b", s, re.I)
  ):
    raise Reject("unresolved_footnote")
  nums = [exact(k, 100000) for k in re.findall(r"(?<![.\w,])([\d,]+)\s+(?:nodes?|servers?)\b", s, re.I)]
  if len(nums) < 2 or sum(nums) != n or len(nums) != len(re.findall(r"\b\d[\d,]*\b", s)):
    raise Reject("footnote_total")
  return n, dict(locator=f"table[{cell.table}]/following-p[{position}]", hash=digest(s.encode()), parts=nums)


# Only technical qualifiers may follow a physical item. Reject free-form conditions.
SUFFIX = re.compile(
  r"(?:\s+(?:SXM\d*|PCIe\d*|NVLINK|HBM\d*[A-Za-z]*|\d+\s*Gi?B(?:\s+VRAM)?|"
  r"\(\d+\s*Gi?B(?:\s+VRAM)?(?:,\s*\d+\s+(?:Tensor )?cores?)*\)))*",
  re.I,
)
UNRELATED_DEVICE = re.compile(
  r"\b(?:CPU\d*|PCIe\d*|Xeon|DDR\d*|HBM\d*|NVMe\d*|UFS\d*|SSD\d*|RAM|N?ICs?|network)\b", re.I
)


def card_count(g):
  card = single(g, "device")
  per = single(g, "per")
  candidates = []
  for kind in ("device", "per", "detail", "object"):
    for key, cell in g.get(kind, ()):
      text = cell.value
      if kind not in ("device", "per") and not DEVICE.search(text):
        continue
      if (
        BOUND.search(text)
        or CONFLICT.search(text)
        or scope.RESTRICTED.search(text)
        or re.search(r"\b(?:on|for|in|of|across|within)\s+(?:\S+\s+){0,4}(?:nodes?|servers?)\b", text, re.I)
      ):
        raise Reject("qualified_device_count")
      matches = [m for m in MULT.finditer(text) if m[3] or kind in ("device", "per")]
      if len(matches) > 1 or len(DEVICE.findall(text)) > 1:
        raise Reject("mixed_devices")
      if matches:
        m = matches[0]
        if UNRELATED_DEVICE.search(m[2]) or not SUFFIX.fullmatch(text[m.end() :]):
          raise Reject("unrecognized_device_qualifier")
        # A number on a RAM, CPU core or speed field cannot identify accelerators.
        if not m[3] and (text[: m.start()].strip() or re.search(r"\b(?:memory|vram|units per|cores?)\b", text, re.I)):
          raise Reject("ambiguous_device_axis")
        prefix = re.sub(r"\bCPU\s*[×x]\s*\d+\s*$", "", text[: m.start()], flags=re.I)
        if re.search(r"(?:[\d.,+–~-]\s*|(?:at most|at least|about|by|of the|or)\s+)$", prefix, re.I) or re.search(
          r"\b\d+\s*[x×]\s*[A-Za-z]{1,6}\d", text[m.end() :]
        ):
          raise Reject("device_qualifier")
        candidates.append((exact(m[1], 32), m[2][:60], cell))
      elif kind == "per":
        m = SIMPLE.fullmatch(text)
        if not m or m[2] and m[2] != "1":
          raise Reject("unbound_per_node")
        if not card or not re.search(r"\b" + MODEL + r"\b", card.value) or scope.NO_COUNT.search(card.value):
          raise Reject("missing_device_type")
        candidates.append((exact(m[1], 32), card.value[:60], cell))
  if not candidates:
    raise Reject("missing_cardinality")
  if len(candidates) != 1:
    raise Reject("conflicting_cardinality")
  if not per and not any(g.get(k) for k in ("detail", "object", "group")):
    raise Reject("unqualified_row")
  return candidates[0]


def record(table, position, axis, g, banner, body):
  key = single(g, "count", True)
  if not key or not key.value:
    raise Reject("empty_node_count")
  keys = (*g.get("group", ()), *g.get("object", ()))
  label = " · ".join(dict.fromkeys([*(v.value for _, v in keys if v.value), *([banner.value] if banner else [])]))
  section = owner(table)
  if BOUND.search(" ".join((section, label, key.value))) or scope.RESTRICTED.search(label):
    raise Reject("qualified_scope")
  if re.search(r"CPU[- ]only|(?:without|no) (?:an )?(?:GPU|accelerator)|non[- ]?GPU", label, re.I):
    raise Reject("wrong_object")
  skipped = set(c for _, cells in g.items() for k, c in cells)
  if any(
    (BOUND.search(c.value) or scope.RESTRICTED.search(c.value))
    and (axis == "rows" or re.search(r"\b(?:node|server|gpu|apu|accelerator|device|card)s?\b", c.value, re.I))
    for c in body
    if c and c not in skipped
  ):
    raise Reject("qualified_note")
  if axis == "rows" and key.row != position:
    raise Reject("shared_node_quantity")
  if len([c for c in body if c == key]) != 1:
    raise Reject("spanning_quantity")
  n, note = counted_nodes(key, table)
  if n < 2:
    raise Reject("no_cluster_choice")
  per, model, device = card_count(g)
  if device == key or axis == "rows" and device.row != position:
    raise Reject("shared_device_quantity")
  total = single(g, "total")
  if total and exact(total.value, 3200000) != n * per:
    raise Reject("unreconciled_total")
  loc = f"table[{key.table}]/" + ("tr" if axis == "rows" else "column") + f"[{position}]"
  facts = dict(
    nodes=n,
    packages_per_node=per,
    aggregate_packages=n * per,
    scope=(loc + " · " + (label or model))[: LIMIT["max_scope_chars"]],
  )
  if total:
    facts["reconciled_total"] = n * per
  receipts = {k: [dict(header=h.receipt(), value=v.receipt()) for h, v in pairs] for k, pairs in g.items()}
  evidence = dict(
    locator=loc,
    value=facts,
    unit="node,package/node",
    equipment=model,
    fields=receipts,
    section=digest(section.encode()),
    marker=note,
    banner=banner.receipt() if banner else None,
  )
  evidence["text_digest"] = digest(encode(evidence))
  return evidence


def inspect(table, seq):
  for obj in [table, *table.parents]:
    if obj.get("role") == "tabpanel" or {"tabbed-block", "tab-pane"} & set(obj.get("class", ())):
      raise Reject("unbound_tab")
    if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", obj.get("style", ""), re.I):
      raise Reject("hidden_table")
  preceding = table.find_previous_sibling()
  if preceding and preceding.name == "p":
    note = normalize(preceding.get_text(" ", strip=True))
    if re.search(
      r"\b(?:old (?:system|cluster)|formerly|previous generation|historical|planned|retired|example|illustrative|estimates?|forecast|not installed|decommissioned)\b",
      note,
      re.I,
    ):
      raise Reject("unbound_era")
  for obj in table.select("[style]"):
    if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", obj.get("style", ""), re.I):
      raise Reject("hidden_cell")
  data = grid(table, seq)
  if any(c and DEVICE.search(c.value) and BOUND.search(c.value) for c in data[0]):
    raise Reject("qualified_device_axis")
  occurrences = Counter(c for row in data for c in row if c)
  seen = set()
  items = []
  flags = []
  aggregates = []
  for axis, pos, groups, label, body in inventory_records(data):
    if not groups.get("count"):
      continue
    if axis == "rows" and body[0] and re.fullmatch(r"(?:grand )?(?:total|sum|all)(?: nodes)?", body[0].value, re.I):
      aggregates.append(groups)
      continue
    try:
      item = record(table, pos, axis, groups, label, body)
    except Reject as exc:
      flags.append([seq, axis, pos, str(exc)])
      continue
    actual = {pair[1] for k, pairs in groups.items() if k in ("count", "device", "per", "total") for pair in pairs}
    if any(occurrences[field] > 1 for field in actual):
      raise Reject("spanning_quantity")
    signature = (label.value if label else "", tuple(c.value if c else None for c in body))
    if signature in seen:
      raise Reject("duplicate_object")
    seen.add(signature)
    items.append(item)
  if items and aggregates:
    if len(aggregates) != 1 or flags:
      raise Reject("unresolved_subtotals")
    total = single(aggregates[0], "count", True)
    if exact(total.value, 100000) != sum(d["value"]["nodes"] for d in items):
      raise Reject("node_subtotal")
    quantity = single(aggregates[0], "total")
    if quantity and exact(quantity.value, 3200000) != sum(d["value"]["aggregate_packages"] for d in items):
      raise Reject("device_subtotal")
  return items, flags


def parse(raw, backend):
  doc = BeautifulSoup(raw, backend, from_encoding="utf-8")
  for hidden in doc.select("script,style,header,footer,nav,aside,pre,code,template,[hidden],[aria-hidden=true]"):
    hidden.decompose()
  tables = doc.select("table")
  if len(tables) > LIMIT["max_tables"]:
    raise Reject("table_budget")
  claims = []
  shown = set()
  flags = []
  for seq, table in enumerate(tables):
    try:
      entries, risk = inspect(table, seq)
      if entries:
        signature = digest(
          encode([[owner(table)], [normalize(r.get_text(" ", strip=True)) for r in table.select("tr")]])
        )
        if signature in shown:
          return [], [*flags, [seq, "document", None, "duplicate_tables"]]
        shown.add(signature)
      claims.extend(entries)
      flags.extend(risk)
    except Reject as exc:
      flags.append([seq, "table", None, str(exc)])
  if len(claims) > LIMIT["max_projects"]:
    raise Reject("object_budget")
  return claims, flags


def extract(raw):
  try:
    primary, flags = parse(raw, "lxml")
    alternate, _ = parse(raw, "html.parser")
  except Reject as exc:
    return [], [[None, "document", None, str(exc)]]
  if primary != alternate:
    return [], [*flags, [None, "document", None, "parser_disagreement"]]
  return primary, flags
