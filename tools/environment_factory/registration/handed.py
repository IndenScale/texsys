"""Distinct support for a star of direct keys, isolated switch matrices and declared split-hand test programs."""

from __future__ import annotations
from collections import defaultdict, Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import witness as v  # noqa:E402
from witness import check, Missing, Outside, require, fingerprint  # noqa:E402
from paired_input import compress  # noqa:E402

PITCHES = ((19050, 19050), (19000, 19000), (18000, 17000))


def one_per_pin(m, keys, hand):
  d = m.get("matrix_pins", {}).get("direct")
  rows = m["matrix_size"]["rows"]
  if hand != "full":
    rows //= 2
  cols = m["matrix_size"]["cols"]
  require(
    type(d) is list and len(d) == rows and all(type(a) is list and len(a) == cols for a in d), "unknown_direct_bank"
  )
  sites = {}
  for i, line in enumerate(d):
    for j, pin in enumerate(line):
      if pin is None or pin == "NO_PIN":
        continue
      require(type(pin) is str and pin.strip() == pin and pin, "invalid_pin")
      sites[i, j] = pin
  offset = rows if hand == "right" else 0
  require(
    {(a - offset, b) for a, b, *_ in keys} == sites.keys() and len(set(sites.values())) == len(keys),
    "direct_address_mismatch",
  )
  return sites


def common(data, sites):
  m = data["matrix"]
  require(m["ok"] and m["direct"] and not m["invalid"] and sorted(sites) == sorted(m["switches"]), "direct_index")
  require(data["export"]["code"] == 0 and data.get("ipc", {}).get("revision") == "C", "missing_exchange")
  ipc = data["ipc"]
  incidence = defaultdict(set)
  for i, part in enumerate(data["placement"]):
    for _, net in part["pads"]:
      if net:
        incidence[net].add(i)
  parts = {row["ref"]: row for row in data["placement"]}
  projected = Counter(k for k, side in ipc["components"])
  placements = set(map(tuple, ipc["components"]))
  terms = {}
  for k in sites:
    require(projected[k] == 1 and (k, parts[k]["side"]) in placements, "missing_direct_part")
    terminals = v.circuits.pair(parts[k], ipc)
    require(all(len(incidence[n]) >= 2 for n in terminals), "floating_direct")
    terms[k] = terminals
  bus = set.intersection(*terms.values())
  require(len(bus) == 1, "common_missing")
  values = {k: next(iter(n - bus)) for k, n in terms.items()}
  require(len(set(values.values())) == len(sites), "not_direct")
  # Dual names plus a checked terminal incidence multiset. The physical controller pin map remains unknown.
  counts = Counter(t for nets in terms.values() for t in nets)
  check(sorted(counts.values()) == [1] * len(sites) + [len(sites)], "Invalid star certificate")
  return dict(common=next(iter(bus)), independent=values)


def split_views(meta, layout):
  if (meta.get("split") or {}).get("enabled") is not True:
    return {"full": layout}
  rows = meta["matrix_size"]["rows"]
  require(rows % 2 == 0 and rows >= 2, "unbalanced_rows")
  left = [entry for entry in layout if entry[0] < rows // 2]
  right = [entry for entry in layout if entry[0] >= rows // 2]
  require(len(left) >= 3 and len(right) >= 3, "empty_half")
  require(
    max(2 * x + w for _, _, x, y, w, h in left) < min(2 * x + w for _, _, x, y, w, h in right), "hands_not_separated"
  )
  return {"left": v.qmk.normalize(left), "right": v.qmk.normalize(right)}


def transform(keys, board, pitch):
  # The same origin convention applies independently along each axis of a rectangular-pitch test mount.
  x0, y0 = pitch
  coords = [((2 * x + w) * x0, (2 * y + h) * y0) for _, _, x, y, w, h in keys]
  ids = sorted(board["sites"])
  destination = [board["sites"][k] for k in ids]
  matches = []
  for q in range(4):
    by_row = v.exact(coords, destination)
    by_distance = v.independent(coords, destination)
    check((by_row["order"] if by_row else None) == by_distance, "Different assignment")
    if by_row:
      refs = [ids[i] for i in by_row.pop("order")]
      ends = board["ends"]
      if ends:
        axes = v.same([k[:2] for k in keys], [ends[k] for k in refs])
        if not axes:
          coords = [(-y, x) for x, y in coords]
          continue
      else:
        axes = None
      matches.append(dict(rotation=q, refs=refs, axis=axes, **by_row))
    coords = [(-y, x) for x, y in coords]
  return matches


def support(meta, layout, boards):
  views = split_views(meta, layout)
  pins = meta.get("matrix_pins") or {}
  direct = bool(pins.get("direct"))
  if direct:
    require(not pins.get("rows") and not pins.get("cols"), "mixed_wiring")
  else:
    require(pins.get("rows") and pins.get("cols"), "undeclared_wiring")
  matches = {}
  for role, keys in views.items():
    if direct:
      one_per_pin(meta, keys, role)
    candidates = {}
    for k, obs in boards.items():
      if len(keys) != len(obs["sites"]):
        continue
      if (direct and not obs.get("star")) or (not direct and not obs.get("ends")):
        continue
      valid = []
      for pitch in PITCHES:
        trials = transform(keys, obs, pitch)
        if trials:
          valid.append(dict(pitch=list(pitch), frames=trials))
      if valid:
        candidates[k] = valid
    matches[role] = candidates
  return views, matches


def evidence(meta, options, boards):
  store = {}
  omitted = {}
  for layout, names in options.items():
    try:
      views, candidates = support(meta, layout, boards)
    except Missing as exc:
      omitted[fingerprint(layout)] = str(exc)
      continue
    for role, choices in candidates.items():
      for k, transforms in choices.items():
        key = (role, k, views[role])
        data = store.setdefault(key, dict(aliases=[], matches=transforms))
        check(transforms == data["matches"], "Different physical observation")
        data["aliases"].extend(names)
  return store, omitted


def admitted(meta, options, boards, dims):
  store, omitted = evidence(meta, options, boards)
  unique = {}
  phases = sorted({role for role, k, keys in store})
  ambiguous = []
  for role in phases:
    entries = [(k, keys, r) for (p, k, keys), r in store.items() if p == role]
    if len(entries) != 1:
      ambiguous.append(role)
      continue
    k, keys, r = entries[0]
    unique[role] = dict(
      source=k, keys=keys, proof=r, dimensions=dims, circuit="direct" if boards[k].get("star") else "matrix"
    )
  if {"left", "right"} <= unique.keys():
    if unique["left"]["source"] == unique["right"]["source"]:
      # Neither face or revision selection may be inferred from a single reversible board drawing.
      ambiguous.extend(["left", "right"])
      unique.clear()
  complete = "full" in unique or {"left", "right"} <= unique.keys()
  chosen = []
  for role, r in unique.items():
    chosen.append(
      dict(role=role, source=r["source"], circuit=r["circuit"], proof=r["proof"], facts=compress([r["keys"]], dims))
    )
  return dict(
    compatible=complete,
    items=chosen,
    withheld=ambiguous,
    omitted=omitted,
    matches=len(store),
    descriptions=fingerprint([dict(role=k[0], source=k[1], keys=k[2], evidence=v) for k, v in sorted(store.items())]),
  )


def attach(rows, read):
  result = {}
  for key, record in rows.items():
    if record["status"] != "pass":
      continue
    result[key] = dict(**record, star=None)
    if record["ends"] is None:
      try:
        result[key]["star"] = common(read(key), record["sites"])
      except (Missing, Outside) as exc:
        result[key]["direct_blocker"] = str(exc)
  return result
