"""Materialize independent worker inputs from a sealed plan. No tool reads a user directory as Python code."""

from __future__ import annotations

from collections import defaultdict
from time import perf_counter
import sys

from runtime import BASE, LANES, check, fingerprint, lib, partition
from classify import alias, plan, LOG
import notice_text

sys.path.insert(0, str(BASE / "merit"))
import admit  # noqa:E402
from material import regular  # noqa:E402


def notice(path, role):
  original = regular(path)
  if role == "energy_page":
    text, record = notice_text.render(original)
  else:
    text = original
    record = dict(method="verbatim", source=lib.digest(original), output=lib.digest(text))
  report = admit.screen(text)
  record["review"] = fingerprint(report["admission"])
  record["claims"] = {k: fingerprint(v["observed"]) for k, v in report["claims"].items() if v["status"] == "pass"}
  blockers = [v["blocker"] for v in report["admission"]["review"].values() if v.get("blocker")]
  if blockers:
    raise lib.Outside(sorted(blockers)[0])
  return text, record


def lane_names(g, lane):
  slots = {}
  for item in g.jobs[lane]:
    name = item
    role = g.roles[item]
    if lane == "jig" and not item.lower().endswith("." + role):
      name = item + "." + role
    if name in slots:
      raise lib.Outside("drawing_name_collision")
    slots[name] = item
  return slots


def linked_lots(groups):
  # Suppression in the pre-filter cannot allow a copied primary to bypass
  # a missing or ambiguous observation association.
  refused = set()
  for g in groups.values():
    if not g.issues:
      continue
    for key in g.files:
      if key + LOG in g.files:
        refused.add(g.files[key]["seal"])
  for g in groups.values():
    if "declaration" in g.jobs and any(v["seal"] in refused for v in g.files.values()):
      g.jobs.pop("declaration")
      g.block("unresolved_sibling_evidence")


def prepare(source, work, only=None):
  check(not work.is_symlink() and not work.exists(), "Use a new materialization")
  work.mkdir()
  start = perf_counter()
  manifest, many, groups = plan(source)
  scan = perf_counter()
  linked_lots(groups)
  records = {}
  assigned = defaultdict(dict)
  for group, g in sorted(groups.items()):
    handle = alias(group)
    check(handle not in records, "Group identity collision")
    receipt = dict(source=group, inputs=fingerprint(g.files), roles=g.roles, issues=g.issues, lanes={}, projection={})
    records[handle] = receipt
    root = source / group if many else source
    for route in sorted(g.jobs):
      if only is not None and route not in only:
        continue
      check(route in LANES, "Invalid route")
      try:
        slots = lane_names(g, route)
        observed = {}
        if route == "notice":
          check(len(slots) == 1, "One printed declaration per notice")
          raw = next(iter(slots.values()))
          data, trace = notice(root / raw, g.roles[raw])
          check(trace["source"] == g.files[raw]["seal"], "Page changed during normalization")
          receipt["projection"][route] = trace
        for name, member in slots.items():
          path = work / route / handle / name
          if route == "notice":
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as h:
              h.write(data)
            meta = partition.stream(path)
            check(meta["seal"] == trace["output"], "Material view changed")
          else:
            meta = partition.stream(root / member, path)
            check(meta == g.files[member], "Input changed during staging")
          observed[name] = dict(original=member, **meta)
        receipt["lanes"][route] = observed
        assigned[route][handle] = observed
      except (notice_text.Ambiguous, lib.Outside) as exc:
        check(not (work / route / handle).exists(), "Partial projection leaked")
        g.block(str(exc))
    used = {v["original"] for members in receipt["lanes"].values() for v in members.values()}
    receipt["unused"] = sorted(g.files.keys() - used)
    if receipt["unused"] and not g.issues:
      g.block("additional_unscoped_material")
    if not receipt["lanes"] and not g.issues:
      g.block("unavailable_scope")
  views = {}
  for route, items in sorted(assigned.items()):
    entries = partition.inventory(work / route)["entries"]
    check(
      entries
      == {
        handle + "/" + name: dict(bytes=m["bytes"], seal=m["seal"])
        for handle, values in items.items()
        for name, m in values.items()
      },
      "Worker input changed",
    )
    views[route] = dict(groups=len(items), files=len(entries), signature=fingerprint(entries))
  data = dict(manifest=manifest, multiple=many, groups=records, views=views)
  return data, dict(scan_ms=round(1000 * (scan - start), 4), prepare_ms=round(1000 * (perf_counter() - scan), 4))


def validate_source(root, doc):
  check(partition.inventory(root) == doc["manifest"], "Change since material intake")
  if doc["multiple"]:
    check(
      sorted(p.name for p in root.iterdir()) == sorted(r["source"] for r in doc["groups"].values()), "Scopes changed"
    )
  else:
    check(all(p.is_file() for p in root.iterdir()), "New material group")


def verify_view(work, terms):
  check({p.name for p in work.iterdir()} == set(terms["views"]), "Unknown staged route")
  for route, v in terms["views"].items():
    snapshot = partition.inventory(work / route)
    check(fingerprint(snapshot["entries"]) == v["signature"], "Routing view changed")
