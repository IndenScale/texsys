"""Find exact, supported address-to-rectangle correspondences without assuming every layout toggle can coexist."""

from __future__ import annotations

from collections import Counter, defaultdict
from math import isfinite, prod
import re

UNIT = 10000
BUDGET = 50000


class Missing(ValueError):
  """At least one of the three representations does not support the claim."""


def require(ok, why):
  if not ok:
    raise Missing(why)


def coord(number):
  require(type(number) in (int, float) and -256 <= number <= 256 and isfinite(number), "unsupported_coordinate")
  precise = number * UNIT
  require(abs(round(precise) - precise) <= 1e-6, "unresolved_precision")
  return round(precise)


def pair(value):
  match = re.fullmatch(r"\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*", value) if type(value) is str else None
  require(match, "layout_legend")
  return int(match[1]), int(match[2])


def slot(address, size):
  require(
    type(address) in (list, tuple)
    and len(address) == 2
    and all(type(n) is int and 0 <= n < lim for n, lim in zip(address, size, strict=True)),
    "matrix_address",
  )
  return tuple(address)


def rectangular(key, kind):
  raw = kind == "kle"
  if kind == "via":
    require("ei" not in key, "encoder_scope")
  if raw:
    fields = key["labels"]
    require(
      not key.get("stepped") and (len(fields) <= 4 or not (fields[4] or "").lower().startswith("e")), "special_profile"
    )
  require(coord(key.get("rotation_angle" if raw else "r", 0)) == 0, "rotated_key")
  w = coord(key.get("width" if raw else "w", 1))
  h = coord(key.get("height" if raw else "h", 1))
  require(UNIT // 2 <= w <= 20 * UNIT and UNIT // 2 <= h <= 6 * UNIT, "key_size")
  require(
    coord(key.get("width2" if raw else "w2", w / UNIT)) == w
    and coord(key.get("height2" if raw else "h2", h / UNIT)) == h
    and coord(key.get("x2", 0)) == coord(key.get("y2", 0)) == 0,
    "nonrectangular_key",
  )
  return coord(key["x"]), coord(key["y"]), w, h


def normalize(keys):
  require(1 <= len(keys) <= 256, "key_count")
  ox = min(k[2] for k in keys)
  oy = min(k[3] for k in keys)
  return tuple(sorted((r, c, x - ox, y - oy, w, h) for r, c, x, y, w, h in keys))


def clear(keys):
  active = []
  for _, _, x, y, w, h in sorted(keys, key=lambda item: item[2]):
    active = [entry for entry in active if entry[0] > x]
    require(not any(y < end and low < y + h for _, low, end in active), "overlapping_keys")
    active.append((x + w, y, y + h))


def macro_data(group, size):
  require(type(group) is dict and type(group.get("layout")) is list, "undecoded_firmware_layout")
  keys = group["layout"]
  ids = [slot(k.get("matrix"), size) for k in keys]
  require(len(set(ids)) == len(ids), "nonunique_firmware_address")
  rect = normalize([(*adr, *rectangular(k, "qmk")) for adr, k in zip(ids, keys, strict=True)])
  clear(rect)
  return rect


def option_groups(layout):
  labels = layout.get("labels", [])
  options = layout.get("optionKeys", {})
  require(
    type(labels) is list
    and type(options) is dict
    and len(labels) <= 32
    and set(options) == {str(i) for i in range(len(labels))},
    "option_groups",
  )
  counts = []
  for i, title in enumerate(labels):
    require(type(title) is str or type(title) is list and len(title) > 1, "option_label")
    count = 2 if isinstance(title, str) else len(title) - 1
    require(1 <= count <= 64 and set(options[str(i)]) == {str(j) for j in range(count)}, "option_variants")
    counts.append(count)
  return counts


def regions(layout, size):
  counts = option_groups(layout)

  def region(keys):
    require(type(keys) is list and len(keys) <= 512, "invalid_region")
    act = [k for k in keys if not k.get("d")]
    ids = [slot([key["row"], key["col"]], size) for key in act]
    return dict(keys=keys, active=act, ids=frozenset(ids), unique=len(set(ids)) == len(act))

  shared = region(layout["keys"])
  groups = [[region(layout["optionKeys"][str(i)][str(j)]) for j in range(n)] for i, n in enumerate(counts)]
  return shared, groups, counts


def fits(target, base, groups, budget):
  """Exact-cover search on firmware addresses. Enumerate all supporting options, including repeated aliases."""
  left = frozenset(site[:2] for site in target)
  if not base["unique"] or not base["ids"] <= left:
    return
  remaining = left - base["ids"]
  allowed = []
  for i, members in enumerate(groups):
    compatible = [
      (n, region["ids"]) for n, region in enumerate(members) if region["unique"] and region["ids"] <= remaining
    ]
    if not compatible:
      return
    allowed.append((len(compatible), i, compatible))
  allowed.sort()
  suffix = [frozenset() for _ in range(len(groups) + 1)]
  for j in reversed(range(len(groups))):
    suffix[j] = suffix[j + 1].union(*(ids for _, ids in allowed[j][2]))
  choices = [0] * len(groups)

  def walk(pos, left):
    budget[0] -= 1
    require(budget[0] >= 0, "configuration_budget")
    if not left <= suffix[pos]:
      return
    if pos == len(groups):
      yield tuple(choices)
      return
    _, idx, variants = allowed[pos]
    for option, addresses in variants:
      if addresses <= left:
        choices[idx] = option
        yield from walk(pos + 1, left - addresses)

  yield from walk(0, remaining)


def via_shape(pick, base, groups):
  parts = [base] + [variants[n] for n, variants in zip(pick, groups, strict=True)]
  return normalize([(key["row"], key["col"], *rectangular(key, "via")) for piece in parts for key in piece["active"]])


def kle_index(decoded, counts):
  require("value" in decoded, "kle_decode")
  result = defaultdict(list)
  for key in decoded["value"]:
    fields = key["labels"]
    tag = fields[8] if len(fields) > 8 else None
    choice = pair(tag) if tag else (-1, 0)
    if tag:
      g, v = choice
      require(g < len(counts) and v < counts[g], "kle_option")
    result[choice].append(key)
  return result


def pivot(region):
  require(region, "empty_option")
  first = min(region, key=lambda k: (coord(k["y"]), coord(k["x"])))
  require(coord(first["rotation_angle"]) == 0, "rotated_pivot")
  x = coord(first["x"])
  y = coord(first["y"])
  dx = coord(first["x2"])
  dy = coord(first["y2"])
  return min((y, x), (y + dy, x + dx))


def kle_shape(table, choices, size):
  """Reconstruct placement independently from the KLE library's unshifted rectangles and the option-zero pivot."""
  result = []
  for group, choice in [(-1, 0), *enumerate(choices)]:
    rows = table.get((group, choice), [])
    dy = dx = 0
    if choice:
      y0, x0 = pivot(table.get((group, 0), []))
      y1, x1 = pivot(rows)
      dy, dx = y0 - y1, x0 - x1
    for key in rows:
      if key["decal"]:
        continue
      fields = key["labels"]
      require(fields, "missing_kle_label")
      r, c = slot(pair(fields[0]), size)
      x, y, w, h = rectangular(key, "kle")
      result.append((r, c, x + dx, y + dy, w, h))
  return normalize(result)


def same(first, second):
  if first == second:
    return
  if sorted(x[2:] for x in first) == sorted(x[2:] for x in second):
    raise Missing("address_position_swap")
  if [x[4:] for x in first] != [x[4:] for x in second]:
    raise Missing("size_difference")
  raise Missing("position_difference")


def reconcile(layout, firmwares):
  audit = dict(paired=len(firmwares), macros=0, logical=0, geometric=0, confirmed=0)
  try:
    return join(layout, firmwares, audit)
  except Missing as exc:
    return dict(audit, blocker=str(exc)), []


def join(layout, firmwares, audit):
  require("error" not in layout and "metadata" in layout, "invalid_layout")
  raw = layout["metadata"]
  usb = layout.get("key")
  require(type(usb) is int and 0 < usb < 2**32 and usb >> 16 not in (0, 0xFEED, 0xFFFF), "unresolved_usb")
  require("value" in raw["via"] and raw["address"].get("value") == usb, "via_decode")
  via = raw["via"]["value"]
  require(via["vendorProductId"] == usb, "via_identity")
  require(firmwares, "missing_firmware")
  require(len(firmwares) == 1, "multiple_firmware")
  firmware = firmwares[0]
  require("error" not in firmware and "metadata" in firmware, "qmk_decode")
  info = firmware["metadata"]
  require(firmware.get("key") == usb, "firmware_identity")
  require(not info["parse_errors"], "qmk_errors")
  matrix = via["matrix"]
  size = (matrix["rows"], matrix["cols"])
  require(all(type(n) is int and 1 <= n <= 128 for n in size), "matrix_bound")
  require(info.get("matrix_size") == matrix, "matrix_dimensions")
  audit["dimensions"] = list(size)
  names = info.get("layouts", {})
  require(1 <= len(names) <= 512, "missing_layout")
  audit["macros"] = len(names)
  main, options, counts = regions(via["layouts"], size)
  audit.update(choices=prod(counts), groups=len(counts))
  distinct = {}
  errors = Counter()
  table = kle_index(raw["kle"], counts)
  ledger = {}
  supported = defaultdict(list)
  budget = [BUDGET]
  for name, macro in sorted(names.items()):
    entry = ledger[name] = dict(sites=0, hits=0, valid=0, conflicts={})
    try:
      expected = macro_data(macro, size)
    except Missing as exc:
      entry["error"] = str(exc)
      errors[str(exc)] += 1
      continue
    entry["sites"] = len(expected)
    failures = Counter()
    for selection in fits(expected, main, options, budget):
      entry["hits"] += 1
      audit["logical"] += 1
      try:
        via_view = via_shape(selection, main, options)
        same(expected, via_view)
        audit["geometric"] += 1
        independent = kle_shape(table, selection, size)
        require(independent == expected, "kle_disagrees")
      except Missing as exc:
        failures[str(exc)] += 1
        continue
      entry["valid"] += 1
      index = distinct.setdefault(expected, len(distinct))
      supported[str(index)].append(dict(macro=name, options=list(selection)))
    if not entry["hits"]:
      failures["no_common_address_set"] += 1
    if failures:
      errors.update(failures)
      entry["conflicts"] = dict(failures)
  audit.update(
    search_nodes=BUDGET - budget[0],
    ledger=ledger,
    bindings=dict(supported),
    conflicts=dict(errors),
    confirmed=len(distinct),
  )
  if not distinct:
    if audit["geometric"]:
      raise Missing("independent_layout_disagrees")
    if audit["logical"]:
      raise Missing("same_addresses_unconfirmed_geometry")
    raise Missing("no_supported_address_set")
  return audit, [[list(v) for v in variant] for variant in distinct]
