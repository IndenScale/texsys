"""Resolve scoped quantities. A card, an addressable tile, a node and a rack are different objects."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re

from bs4 import BeautifulSoup
import pdfplumber

import scope as roles

from intake import encode, digest, file_sha

INTEGER = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
NUMBER = INTEGER + r"(?:\.\d+)?"
POWER = rf"({NUMBER})\s*(kW|MW)\b"
WORDS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen".split()
CARD = r"(?<![\w.])(?:\[\s*)?(\d{1,2}|" + "|".join(WORDS) + r")(?:[x×])?\]?\s+"
ACCEL = r"(?:GPUs?\b|APUs?\b|MI\d{3}[A-Z]?\b|GH\d{3}\b|accelerators?\b)"
HARDWARE = rf"(?:(?!and\b|CPU\b|with\b|GCDs?\b|dies\b|separate\b|virtual\b|logical\b)[A-Z][\w-]*\s+){{0,5}}{ACCEL}"


def integer(s):
  return WORDS.index(s.lower()) if s.lower() in WORDS else int(s.replace(",", ""))


def watts(s, unit):
  result = Decimal(s.replace(",", "")) * (1000000 if unit.lower() == "mw" else 1000)
  if result <= 0 or result != int(result):
    from texsys.environments.contracts import Outside

    raise Outside("unsupported_power_resolution")
  return int(result)


def kw(s, unit):
  w = watts(s, unit)
  if w % 1000:
    from texsys.environments.contracts import Outside

    raise Outside("whole_kw_study_required")
  return w // 1000


def rack(blocks, e, count, amount, unit, kind, loc, line):
  w = watts(amount, unit)
  if w % 1000:
    e.reject("fractional_rack_rating")
  record = dict(count=integer(count), w=w, type=kind)
  blocks.append(record)
  if w % 1000:
    e.add("rack_rating", record, "rack,W/rack", loc, line)
  else:
    e.add("rack_type", dict(count=record["count"], kw=w // 1000, type=kind), "rack,kW/rack", loc, line)


def clean(text):
  return " ".join(text.replace("\u00ad", "").split())


class Evidence:
  def __init__(self):
    self.fields = defaultdict(list)
    self.flags = set()

  def add(self, key, value, unit, loc, text):
    self.fields[key].append(dict(value=value, unit=unit, locator=loc, text_digest=digest(text.encode())))

  def reject(self, reason):
    self.flags.add(reason)

  def one(self, key):
    unique = {encode(f["value"]): f["value"] for f in self.fields.get(key, ())}
    if len(unique) > 1:
      self.reject("conflict_" + key)
    return next(iter(unique.values())) if len(unique) == 1 else None


def tables(doc, e):
  """Accept repeated partitions only when node count and per-node package count share a row."""
  for i, table in enumerate(doc.select("table")):
    rows = [
      [clean(" ".join(c.stripped_strings)) for c in t.find_all(["th", "td"], recursive=False)]
      for t in table.select("tr")
    ]
    if not rows:
      continue
    head = [s.lower() for s in rows[0]]
    columns = [
      next((j for j, v in enumerate(head) if re.fullmatch(expr, v)), None)
      for expr in (r"partition|node type", r"# of nodes|node count|nodes", r"gpus?|accelerators?")
    ]
    if None in columns:
      continue
    group, ncol, device = columns
    previous = None
    pieces = []
    for j, row in enumerate(rows[1:]):
      if len(row) != len(head):
        e.reject("ambiguous_table_spans")
        continue
      partition = row[group] or previous
      previous = partition
      if not partition or not re.search(r"\b(GPU|accelerated|booster)\b", partition, re.I):
        continue
      qty = re.fullmatch(INTEGER, row[ncol])
      per = re.match(r"(\d+)\s*[x×]\s+(\S.*)", row[device])
      if not qty or not per:
        e.reject("missing_partition_detail")
        continue
      piece = dict(nodes=integer(qty[0]), accelerators=integer(per[1]), equipment=per[2][:100])
      pieces.append(piece)
      e.add("node_group", piece, "node,package/node", f"table[{i}]/tr[{j + 1}]", " | ".join(row))
    if pieces:
      e.add("nodes", sum(v["nodes"] for v in pieces), "node", f"table[{i}]", str(rows))
      for value in {v["accelerators"] for v in pieces}:
        e.add("accelerators", value, "package/node", f"table[{i}]", str(rows))


def compute(text_lines, e):
  for loc, text in text_lines:
    if re.search(
      r"\b(?:sister|separate cluster|future|will expand|planned|example|maximum job|queue|request|"
      r"forward.looking|reservation|job size|upgrad\w*|if |up to|previously|simulat\w*|can support|in the process of|doubling|targeting)\b",
      text,
      re.I,
    ):
      continue
    if roles.INEXACT.search(text):
      continue
    if re.search(
      r"\b(?:consist\w* of|comprises?|contains?|has|includes?)\s+"
      + INTEGER
      + r"\s+nodes?\s+(?:and|with)\s+"
      + INTEGER
      + r"\s+"
      + HARDWARE,
      text,
      re.I,
    ):
      for n in re.findall(rf"(?<![\d,.])({INTEGER})\s+nodes?\s+(?:and|with)\s+{INTEGER}\s+{HARDWARE}", text, re.I):
        e.add("nodes", integer(n), "node", loc, text)
    # An inventory can be written as an explicit number of identical named server nodes.
    for n in re.findall(rf"(?<![\d,.])({INTEGER})\s+(?:\w+ )?DGX [\w-]+ nodes?\b", text, re.I):
      if re.search(r"\b(?:compris\w*|contains?|consist\w*|built|has)\b", text, re.I):
        e.add("nodes", integer(n), "node", loc, text)
    for m in re.finditer(
      rf"(?<![\d,.])({INTEGER})[- ](?:(?:\w+ )?compute nodes?\b|GPU[- ]accelerated nodes?\b|"
      r"node\b(?= .{0,65}\bsystem\b)|(?:\w+ ){0,2}DGX [A-Z0-9]+ systems?\b)",
      text,
      re.I,
    ):
      n = integer(m[1])
      prefix = text[: m.start()]
      if re.search(r"\b(?:racks|cabinets)\b.*\beach (?:with|containing|housing)\s*$", prefix, re.I) or re.search(
        r"\s+per (?:rack|cabinet)\b", text[m.end() :], re.I
      ):
        e.add("nodes_per_rack", n, "node/rack", loc, text)
        continue
      if n >= 64 and re.search(
        r"\b(?:system|is|has|with|contains|comprises?|consist\w*|total|featur\w*)\b", text, re.I
      ):
        e.add("nodes", n, "node", loc, text)
    for m in re.finditer(rf"(?<![\w,.])({INTEGER})\s+{HARDWARE}", text, re.I):
      n = integer(m[1])
      if n >= 128 and re.search(r"\b(?:total|with|comprising|has|consists?|includes?|contains?)\b", text, re.I):
        e.add("site_accelerators", n, "package", loc, text)
    for m in re.finditer(
      r"\b(?:each |the )(?:(?!CPU\b)\w+ ){0,3}(?:node|DGX [\w-]+ system)"
      r"(?:\s*\(\w\))?(?: is| also| of [\w-]+ system)*\s+(?:equipped with|contains|"
      r"has|consists of|includes|features|hosts|comprises)\b",
      text,
      re.I,
    ):
      tail = text[m.end() :].split(";", 1)[0]
      for k in re.finditer(CARD + HARDWARE, tail, re.I):
        n = integer(k[1])
        if 1 <= n <= 32 and not re.search(r"(?:per (?:CPU|socket)|\btiles?\b|virtual|logical)", k[0], re.I):
          e.add("accelerators", n, "package/node", loc, text)
    for m in re.finditer(rf"({INTEGER})\s+(?:(?:\w+ ){{0,3}})?(?:racks|cabinets)\b", text, re.I):
      if integer(m[1]) >= 2 and re.search(r"\b(?:system|it|has|with|total)\b", text, re.I):
        e.add("rack_count", integer(m[1]), "rack", loc, text)
    if re.search("GCDs|logical GPU|GPU tiles|visible devices", text, re.I):
      e.reject("logical_device_is_not_a_package")


def homogeneous_partition(node_count, packages, name, locator, e, raw, total=None):
  """Only quantities explicitly attached to one table or one named, count-balanced phase."""
  if not (1 <= node_count <= 100000 and 1 <= packages <= 32):
    e.reject("unsupported_partition_scale")
    return None
  if total is not None and node_count * packages != total:
    e.reject("partition_total_mismatch")
    return None
  record = dict(nodes=node_count, packages_per_node=packages, aggregate_packages=packages * node_count, scope=name)
  if total is not None:
    record["reconciled_total"] = total
  e.add("partition", record, "node,package/node", locator, raw)
  return record


def partition_tables(doc, e):
  output = []
  for i, table in enumerate(doc.select("table")):
    rows = [
      [clean(" ".join(c.stripped_strings)) for c in t.find_all(["th", "td"], recursive=False)]
      for t in table.select("tr")
    ]
    if not rows or not all(len(row) == 2 for row in rows):
      continue
    counts = [v for k, v in rows if re.fullmatch(r"(?:Number of |# of |Compute )?nodes", k, re.I)]
    cards = [v for k, v in rows if re.fullmatch(r"(?:Accelerators?|GPUs?|APUs?)\s*(?:/|per)\s*node", k, re.I)]
    label = roles.identity(table, rows)
    totals = roles.totals(rows)
    if not cards:
      continue
    if (
      len(cards) != 1
      or len(counts) != 1
      or not re.fullmatch(INTEGER, counts[0])
      or not label
      or re.search(r"CPU[ -]only", label, re.I)
      or roles.UNRELATED_SECTION.search(roles.headings(table))
      or roles.AMBIGUOUS.search(cards[0])
      or roles.RESTRICTED.search(cards[0])
      or re.search(r"(?:[+=]|\d\s*[-–/]\s*\d|\b(?:or|plus|additional|extra)\b)", cards[0], re.I)
      or len(totals) > 1
      or totals
      and not re.fullmatch(INTEGER, totals[0])
    ):
      e.reject("unresolved_table_partition")
      continue
    match = re.match(CARD, cards[0])
    if not match and re.fullmatch(r"\d+", cards[0]):
      n = int(cards[0])
    elif match:
      n = integer(match[1])
    else:
      e.reject("unresolved_package_quantity")
      continue
    partition = homogeneous_partition(
      integer(counts[0]),
      n,
      "table " + str(i) + " · " + label[:100],
      f"table[{i}]",
      e,
      str(rows),
      integer(totals[0]) if totals else None,
    )
    if partition:
      output.append(partition)
  return output


def named_phases(blocks, e):
  groups = {}
  for loc, text in blocks:
    match = re.search(
      r"(?:^|[.]\s+)([\wÀ-ž-]+(?:\s+[\w-]+){0,2}\s+(?:phase|stage|partition|section)\s+"
      r"[\w.-]+)\s+(?:consists of|contains|has|comprises)\s+(" + INTEGER + r")\s+(?:compute )?nodes\b",
      text,
      re.I,
    )
    if not match or re.search(r"\b(?:planned|up to|future|previously)\b", text, re.I):
      continue
    scope = match[1]
    if re.search(r"\b(?:phase|stage|partition|section)\s+\w+", text[match.end() :], re.I):
      e.reject("multiple_scopes_in_one_block")
      continue
    n = integer(match[2])
    local = Evidence()
    units = [(loc, s) for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)]
    compute(units, local)
    per = local.one("accelerators")
    total = local.one("site_accelerators")
    if not per or not total:
      e.reject("phase_missing_independent_total")
      continue
    item = homogeneous_partition(n, per, scope, loc, e, text, total)
    if not item:
      continue
    if scope in groups and groups[scope] != item:
      e.reject("conflicting_same_phase")
      return []
    groups[scope] = item
  return list(groups.values())


def html(path, e):
  doc = BeautifulSoup(path.read_bytes(), "lxml", from_encoding="utf-8")
  for node in doc.select("nav,aside,script,style,header,footer,.wy-nav-side,pre,code"):
    node.decompose()
  units = []
  blocks = []
  for i, node in enumerate(doc.select("p,li,dd")):
    if node.find(["p", "ul", "ol", "table", "dd"]):
      continue
    s = clean(" ".join(node.stripped_strings))
    if not 15 < len(s) < 8000:
      continue
    blocks.append((f"block[{i}]", s))
    for j, chunk in enumerate(re.split(r"(?<=[.!?])\s+(?=[A-Z])", s)):
      units.append((f"block[{i}]/sentence[{j}]", chunk))
  # Do not sum project phases or bind CPU-only rows to a GPU partition.
  scoped = partition_tables(doc, e) + named_phases(blocks, e)
  if scoped:
    e.reject("independent_scopes_not_a_site_total")
    return {"compute_pool": scoped}
  tables(doc, e)
  roles.aggregate_axes(doc, e)
  compute(units, e)
  count = e.one("nodes")
  per = e.one("accelerators")
  total = e.one("site_accelerators")
  racks = e.one("rack_count")
  density = e.one("nodes_per_rack")
  if density and racks and density * racks != count or "conflict_nodes_per_rack" in e.flags:
    e.reject("rack_node_inconsistent")
    return {}
  if not count or not per:
    e.reject("need_physical_node_and_package_cardinality")
    return {}
  if "conflict_site_accelerators" in e.flags or total and total != per * count:
    e.reject("site_package_total_mismatch")
    return {}
  if any("ambiguous_table" in v or "partition_detail" in v for v in e.flags):
    return {}
  if total is None and not (density and racks) and not e.fields.get("node_group"):
    e.reject("no_independent_inventory_check")
    return {}
  fields = ["nodes", "accelerators"]
  if total:
    fields.append("site_accelerators")
  elif density and racks:
    fields += ["rack_count", "nodes_per_rack"]
  if not roles.consistent(doc, e, fields):
    e.reject("mixed_section_claims")
    return {}
  obj = dict(nodes=count, packages_per_node=per, aggregate_packages=count * per)
  if total is not None:
    obj["reconciled_total"] = total
  if racks and count % racks == 0:
    obj["observed_racks"] = racks
    if density:
      obj["nodes_per_rack"] = density
  if e.fields.get("node_group"):
    obj["inventory"] = [row["value"] for row in e.fields["node_group"]]
  return {"compute_pool": obj}


def pdf_lines(path):
  with pdfplumber.open(path) as doc:
    for i, page in enumerate(doc.pages, 1):
      for j, line in enumerate(page.extract_text(x_tolerance=2, y_tolerance=3).splitlines(), 1):
        yield f"page[{i}]/line[{j}]", clean(line)


def study_columns(lines, e):
  """Associate parallel design options by repeated headings, not by a particular layout or file name."""
  headings = []
  for loc, line in lines:
    header = re.fullmatch(r"(?:OVERVIEW|FACILITY POWER|IT SPACE)\s+(.+?)\s+Unit", line, re.I)
    if header:
      headings.append(header[1].split())
  if len(headings) < 2 or len(headings[0]) < 2 or any(h != headings[0] for h in headings):
    return []
  names = headings[0]
  if len(set(names)) != len(names):
    e.reject("ambiguous_option_columns")
    return []
  size = len(names)
  fields = {}
  patterns = {
    "demand": r"(?:data cent(?:er|re) IT capacity|IT load)",
    "ups": r"IT space UPS capacity,?\s*per power\s*train",
    "quantity": r"Number of racks",
  }
  same_path = []
  for loc, line in lines:
    for role, label in patterns.items():
      units = "racks?" if role == "quantity" else "kW"
      values = re.fullmatch(
        label + r"\s+(" + INTEGER + r"(?:\s+" + INTEGER + r"){" + str(size - 1) + r"})\s+" + units, line, re.I
      )
      if values:
        seq = list(map(integer, values[1].split()))
        if role in fields and fields[role] != seq:
          e.reject("conflicting_column_values")
          return []
        fields[role] = seq
        e.add("option_" + role, dict(zip(names, seq, strict=True)), units, loc, line)
    power = re.fullmatch(r"IT power\s*path\s*(\d+)\s*(makes|\+)\s*(\d+)\s*-?", line, re.I)
    if power:
      left, right = int(power[1]), int(power[3])
      role = [right, left - right] if power[2].lower() == "makes" else [left, right]
      same_path.append(role)
      e.add("shared_power_columns", role, "working,standby", loc, line)
  if (
    fields.keys() != patterns.keys()
    or not same_path
    or any(p != same_path[0] for p in same_path)
    or same_path[0][1] != 1
  ):
    e.reject("unresolved_column_boundaries")
    return []
  result = []
  index = defaultdict(list)
  for block in e.fields.get("rack_type", []):
    index[block["locator"].split("/")[0]].append(block["value"])
  used = set()
  for j, name in enumerate(names):
    demand = fields["demand"][j]
    qty = fields["quantity"][j]
    matches = [
      key
      for key, rows in index.items()
      if sum(row["kw"] * row["count"] for row in rows) == demand and sum(row["count"] for row in rows) == qty
    ]
    if len(matches) != 1 or matches[0] in used:
      e.reject("ambiguous_option_inventory")
      return []
    page = matches[0]
    direct = [r["value"] for r in e.fields["it"] if r["locator"].split("/")[0] == page]
    if direct != [demand]:
      e.reject("option_load_not_reconciled")
      return []
    used.add(page)
    result.append(
      dict(
        distribution=index[page],
        active=same_path[0][0],
        reserve=same_path[0][1],
        it_kw=demand,
        ups_kw=fields["ups"][j],
        scope=name + " · " + page,
      )
    )
  if used != index.keys():
    e.reject("unassigned_option_schedule")
    return []
  return result


def plant(lines, e):
  lines = list(lines)
  blocks = []
  for line_no, (loc, line) in enumerate(lines):
    if not line:
      continue
    if roles.unsupported_power_rows(line):
      e.reject("unresolved_rack_limit")
    load = re.search(
      rf"(?<!rack )\b(?:data cent(?:er|re) IT capacity|(?:total )?IT load)\s*:?\s*{POWER}(?!\s*/)", line, re.I
    )
    if load:
      e.add("it", kw(*load.groups()), "kW", loc, line)
    interval = re.search(rf"\b(?:data center IT capacity|IT load)\s*({NUMBER})\s*[-–—]\s*{POWER}", line, re.I)
    if interval and not re.search(r"rack IT load", line, re.I):
      e.add("operating_range", [kw(interval[1], interval[3]), kw(interval[2], interval[3])], "kW", loc, line)
    feed = re.search(r"IT power\s*path\s*(\d+)\s*\+\s*(\d+)", line, re.I)
    if feed:
      e.add("feeds", [integer(feed[1]), integer(feed[2])], "working,standby", loc, line)
    ups = re.search(rf"IT space UPS capacity,?\s*per power\s*train\s*{POWER}", line, re.I)
    if ups:
      e.add("ups", kw(*ups.groups()), "kW/train", loc, line)
    if re.search(r"UPS [^\n]{0,38}\bkVA\b", line, re.I):
      e.reject("apparent_power_separate")
    for m in re.finditer(rf"Number of {POWER}\s+(.{{1,46}}?)\s+racks?\s+({INTEGER})\s+racks?\b", line, re.I):
      rack(blocks, e, m[4], m[1], m[2], m[3], loc, line)
    if re.search(r"racks? (?:at|@)", line, re.I):
      for m in re.finditer(rf"({INTEGER}) racks? (?:at|@) {POWER}", line, re.I):
        rack(blocks, e, m[1], m[2], m[3], "rated", loc, line)
    count = re.search(rf"Number of racks ({INTEGER}) racks?\b", line, re.I)
    if count:
      e.add("rack_count", integer(count[1]), "rack", loc, line)
    for m in re.finditer(r"(?<![\d.])(\d{1,3})\s*%\s+(air|liquid)\b", line, re.I):
      region = lines[max(0, line_no - 2) : line_no + 3]
      if any(
        pos.split("/")[0] == loc.split("/")[0] and re.search("cooling topology|heat removal|cooling split", s, re.I)
        for pos, s in region
      ):
        e.add("share_" + m[2].lower(), integer(m[1]), "%", loc, line)
  if "unresolved_rack_limit" in e.flags:
    return {}
  variants = study_columns(lines, e) if "fractional_rack_rating" not in e.flags else []
  if variants:
    e.reject("independent_scopes_not_a_site_total")
    return {"plant": variants}
  obj = {}
  feed, ups = e.one("feeds"), e.one("ups")
  demand = e.one("it")
  ranged = e.one("operating_range")
  mix = sum(b["count"] * b["w"] for b in blocks)
  count = e.one("rack_count")
  inventory = sum(b["count"] for b in blocks)
  if ranged or "conflict_operating_range" in e.flags:
    e.reject("multiple_operating_states")
    return {}
  if not demand:
    e.reject("need_single_it_load")
    return {}
  if blocks:
    e.add("rack_schedule_w", mix, "W", "rack_type + rack_rating", str(blocks))
  if blocks and mix != demand * 1000:
    e.reject("rack_nameplate_sum_differs_from_it")
  if count and inventory != count:
    e.reject("rack_count_mismatch")
  if (
    blocks
    and "fractional_rack_rating" not in e.flags
    and mix == demand * 1000
    and count == inventory
    and feed
    and ups
    and feed[1] == 1
    and 2 <= feed[0] <= 12
    and 1 <= inventory <= 2048
    and all(r["count"] > 0 for r in blocks)
    and ups * feed[0] >= demand
  ):
    schedule = [dict(count=b["count"], kw=b["w"] // 1000, type=b["type"]) for b in blocks]
    obj["plant"] = dict(it_kw=demand, distribution=schedule, active=feed[0], reserve=feed[1], ups_kw=ups)
  else:
    e.reject("need_reconciled_rack_and_feed_schedule")
  air, liquid = e.one("share_air"), e.one("share_liquid")
  if (
    air
    and liquid
    and air + liquid == 100
    and mix in (0, demand * 1000)
    and len({r["locator"].split("/")[0] for field in ("it", "share_air", "share_liquid") for r in e.fields[field]}) == 1
  ):
    obj["heat_split"] = dict(it_kw=demand, air_pct=air, liquid_pct=liquid)
  return obj


def extract(corpus, item, proposal=None):
  path: Path = corpus / item["path"]
  if file_sha(path) != item["seal"]:
    raise ValueError("document_drift")
  e = Evidence()
  facts = html(path, e) if item["source"] == "html" else plant(pdf_lines(path), e)
  model = {}
  if proposal is not None:
    from ground import resolve

    if item["source"] != "html":
      raise ValueError("locator requires an HTML document")
    facts, model = resolve(path, item["seal"], proposal, e, facts)
  return facts, dict(
    claims=dict(e.fields), warnings=sorted(e.flags), semantic_digest=digest(encode(facts)), model=model
  )
