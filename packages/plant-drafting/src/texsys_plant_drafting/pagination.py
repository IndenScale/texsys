"""Split parallel branches at natural header boundaries without duplicating equipment.
The source/model and the editable order always use original sheet ids.
"""

from copy import deepcopy
from itertools import pairwise
from math import ceil

from .graph import PROCESS, Network, check_book, require, tag_of


def _ordered_runs(net, edits):
  runs = net.runs
  order = edits.get("order", [])
  by_key = {r[1]: r for r in runs}
  require(
    len(set(order)) == len(order) and set(order) <= set(by_key), "LAYOUT.PIN", net.sid, "unknown or duplicate branch"
  )
  return [by_key[t] for t in order] + [r for r in runs if r[1] not in order]


def _slice_sheet(net, runs, k, n):
  sheet = net.sheet
  sid = net.sid
  electric = net.profile == "SLD"
  starts = {p[1] for p in runs}
  spans = {edge for path in runs for edge in pairwise(path)}
  if electric:
    spans.update(pairwise(net.incoming))
    for branch in net.transfer:
      spans.update(pairwise(branch))
  part = deepcopy(sheet)
  part["id"] = sid if k == 1 else f"{sid}-{k}"
  part["section"] = {"id": sid, "number": k, "count": n, "headers": [net.bus] if electric else net.headers}
  part["links"] = [r for r in sheet["links"] if tuple(r[:2]) in spans]
  part["taps"] = [r for r in sheet.get("taps", []) if tuple(r[:2]) in spans]
  if "edge_basis" in sheet:
    visible = {a + ">" + b for a, b in spans} | {a + ":" + b + ">" + t for a, b, t in part["taps"]}
    part["edge_basis"] = {uid: sheet["edge_basis"][uid] for uid in visible}
  tags = tag_of(part)
  part["cross"] = {t: v for t, v in sheet.get("cross", {}).items() if t in tags}
  field = "feeders" if electric else "streams"
  part[field] = {t: v for t, v in sheet[field].items() if t in starts}
  if "trace" in sheet:
    trace = part["trace"] = [t for t in sheet["trace"] if set(pairwise(t["path"])) <= spans]
    origin = part["origin"]
    endpoints = {k for t in trace for k in t["endpoints"]}
    for name in ("alias", "tails"):
      origin[name] = {k: v for k, v in origin[name].items() if k in endpoints}
  part["title"] = sheet["title"] + f"   ({k}/{n})"
  key = "母线及进线" if electric else "总管"
  part["subtitle"] = (
    "同一" + key + "连续绘制    /    " + "  ·  ".join(part["section"]["headers"]) + "    /    共用部分不重复计量"
  )
  return part


def paginate(book, overlay=None):
  """Partition before placement. Every branch, manual change and trace must land on a sheet."""
  src = check_book(book)
  edits = overlay or {}
  require(isinstance(edits, dict) and set(edits) <= set(src), "LAYOUT.PIN", "book", "unknown sheet")
  grouped = {}
  new_overlay = {}
  for sid, sheet in src.items():
    cfg = edits.get(sid, {})
    group = grouped[sid] = [deepcopy(sheet)]
    prof = sheet["profile"]
    if prof not in PROCESS | {"SLD"}:
      if cfg:
        new_overlay[sid] = cfg
      continue
    require(
      isinstance(cfg, dict) and set(cfg) <= {"pins", "labels", "routes", "order"}, "LAYOUT.PIN", sid, "unsupported edit"
    )
    net = Network(book, sheet)
    runs = _ordered_runs(net, cfg)
    limit = 7 if prof == "SLD" else 5
    if any(port in {"high", "low"} for tag, port in net.takeoffs.values()):
      limit = 3  # Keep both pressure legs and their instrument above the branch.
    size = sheet.get("per_page", limit)
    require(type(size) is int and 1 <= size <= limit, "BOOK.SECTION", sid, "invalid section capacity")
    count = ceil(len(runs) / size)
    if count == 1:
      if cfg:
        new_overlay[sid] = cfg
      continue
    require(
      not sheet.get("closed") and not sheet.get("origin", {}).get("contract"),
      "BOOK.SECTION",
      sid,
      "a closed circuit or hidden series reduction needs explicit subsystem boundaries",
    )
    # Repeated modelled incoming connections require an explicit upstream sheet.
    if prof == "SLD" and "trace" in sheet:
      require(sheet["origin"]["incoming"] == net.incoming, "BOOK.SECTION", sid, "use an explicit shared bus interface")
    size = ceil(len(runs) / count)
    group.clear()
    matched = {k: set() for k in ("pins", "labels", "routes")}
    for ix in range(count):
      chunk = runs[ix * size : (ix + 1) * size]
      part = _slice_sheet(net, chunk, ix + 1, count)
      tags = tag_of(part)
      keys = {a + ">" + b for a, b, _ in part["links"]} | {a + ":" + b + ">" + t for a, b, t in part["taps"]}
      local = {}
      if cfg.get("order"):
        local["order"] = [r[1] for r in chunk]
      for field in matched:
        found = {k: v for k, v in cfg.get(field, {}).items() if k in (keys if field == "routes" else tags)}
        matched[field].update(found)
        if found:
          local[field] = found
      group.append(part)
      if local:
        new_overlay[part["id"]] = local
    for field in matched:
      require(matched[field] == set(cfg.get(field, {})), "LAYOUT.PIN", sid, "unused " + field)
  for group in grouped.values():
    for i, s in enumerate(group):
      extra = []
      if i > 0:
        extra.append(group[i - 1]["id"])
      if i + 1 < len(group):
        extra.append(group[i + 1]["id"])
      for tag, (ref, device) in s.get("members", {}).items():
        candidates = [p["id"] for p in grouped[ref] if device in tag_of(p)]
        require(candidates, "BOOK.REF", ref, device)
        s["members"][tag] = [candidates[0], device]
        if candidates[0] != ref:
          extra.append(candidates[0])
      for t, ref in s.get("cross", {}).items():
        peers = [p["id"] for p in grouped[ref] if t in tag_of(p)]
        require(len(peers) == 1, "BOOK.SECTION", ref, "shared interface needs an explicit page")
        s["cross"][t] = peers[0]
        if peers[0] != ref:
          extra.append(peers[0])
      if extra:
        s["refs"] = list(dict.fromkeys([*extra, *s.get("refs", [])]))
        require(len(s["refs"]) <= 6, "BOOK.REF", s["id"], "reserve footer space for continuations")
  final = {**book, "sheets": [part for group in grouped.values() for part in group]}
  check_book(final)
  return final, new_overlay
