"""Compose a single-endpoint fault study from one qualified parent and its immutable source facts."""

from __future__ import annotations

import json
import re

from texsys.environments.contracts import Outside, compile_contract, require
from texsys.evidence import canonical_json_digest as fingerprint

FORMAT = "texsys.environment.composed/1"


def declared_lines(facts, observed, plan):
  """Only ordinary GPIO matrices. A split controller and a custom scanner need different fault models."""
  m = facts["matrix"]
  require(
    m["scan"] == "grid" and m.get("split") is False and m.get("direction") in ("COL2ROW", "ROW2COL"),
    "need_single_controller_pin_matrix",
  )
  pins = m.get("pins")
  require(
    isinstance(pins, dict) and not pins.get("direct") and not pins.get("custom") and not pins.get("custom_lite"),
    "unresolved_scanner",
  )
  lines = []
  for dim, ref in (("rows", "rows"), ("columns", "cols")):
    side = pins.get(ref)
    require(
      isinstance(side, list)
      and len(side) == m[dim]
      and all(
        isinstance(v, str)
        and re.fullmatch(r"[A-Za-z][\w.]{0,30}", v)
        and v.upper() not in {"NONE", "NO_PIN", "NC", "NULL"}
        for v in side
      ),
      "missing_gpio",
    )
    lines.extend(side)
  require(len({p.casefold() for p in lines}) == len(lines), "gpio_alias")
  active = sorted({i for r, c in m["sites"] for i in (r, m["rows"] + c)})
  index = {v: i for i, v in enumerate(active)}
  pairs = [[index[r], index[m["rows"] + c]] for r, c in m["sites"]]
  labels = ["row " + lines[i] if i < m["rows"] else "column " + lines[i] for i in active]
  evidence = dict(
    source="firmware",
    layout=observed["layout"],
    direction=m["direction"],
    processor=m.get("processor"),
    connected_pins=[lines[i] for i in active],
    other_pins=[p for i, p in enumerate(lines) if i not in index],
  )
  return (
    evidence,
    labels,
    pairs,
    dict(
      signal="contact continuity",
      index="logical contact in layout order",
      condition="single shared scan line open; otherwise ideal isolated switching",
    ),
  )


def spine_links(facts, observed, plan):
  idx = max(range(len(plan)), key=lambda i: plan[i][0] * plan[i][1])
  repeat, n, leaves, spines = plan[idx]
  labels = [f"leaf {i}" for i in range(leaves)] + [f"spine {i}" for i in range(spines)]
  pairs = [[leaf, leaves + spine] for leaf in range(leaves) for spine in range(spines)]
  return (
    dict(source="compute_pool", nodes=observed["nodes"], packages_per_node=observed["packages_per_node"]),
    labels,
    pairs,
    dict(
      signal="link up",
      index="leaf-major links in one representative pod",
      parent_type=idx,
      copies=repeat,
      nodes_in_pod=n,
      leaves=leaves,
      spines=spines,
      condition="one switch unavailable; other switches and cables healthy",
    ),
  )


def rack_feeds(facts, observed, plan):
  labels = [f"train {i}" for i in range(observed["active"] + observed["reserve"])]
  return (
    dict(
      source="plant",
      it_kw=observed["it_kw"],
      ups_kw=observed["ups_kw"],
      active=observed["active"],
      reserve=observed["reserve"],
    ),
    labels,
    plan,
    dict(
      signal="both feed inputs available",
      index="rack in allocation order",
      condition="one train unavailable; monitor upstream presence on both feeds, not served power",
    ),
  )


PROJECTORS = {"fixture": declared_lines, "fabric": spine_links, "transfer": rack_feeds}


def compose(variant, facts, source, answer):
  """Rebuild and re-evaluate the upstream design. A model-supplied verdict is never an input."""
  from texsys.environments.verify import evaluate

  parent = compile_contract(variant, facts, source)
  family = parent["recipe"]["family"]
  if family not in PROJECTORS:
    raise Outside("no_two_terminal_projection")
  raw = json.dumps(answer, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
  qualified = evaluate(parent, raw)
  require(qualified["status"] == "pass", "unqualified_parent")
  obj = parent["recipe"]["observed"]
  observed, names, probes, policy = PROJECTORS[family](facts, obj, answer["plan"])
  if "scope" in obj:
    observed["scope"] = obj["scope"]
  require(
    3 <= len(names) <= 256 and 3 <= len(probes) <= 4096 and len(set(names)) == len(names), "diagnostic_study_size"
  )
  table = [set() for _ in names]
  for idx, (a, b) in enumerate(probes):
    require(0 <= a < len(names) and 0 <= b < len(names) and a != b, "probe_incidence")
    table[a].add(idx)
    table[b].add(idx)
  require(all(table) and len(set(map(frozenset, table))) == len(names), "indistinguishable_full_instrumentation")
  policy.update(
    endpoints=names, probes=probes, scenario="healthy-or-one-endpoint-out", output="failed selected probe IDs"
  )
  recipe = dict(family="diagnose", field=parent["recipe"]["field"], observed=observed, study=policy)
  basis = dict(
    parent=variant,
    contract=parent["digest"],
    candidate=qualified["candidate"],
    score=qualified["digest"],
    facts=facts,
    design=answer,
  )
  payload = dict(
    format=FORMAT,
    variant="diagnose-" + variant,
    source=source,
    basis=basis,
    recipe=recipe,
    runtime=parent["runtime"],
    budget=parent["budget"],
  )
  return dict(payload, digest=fingerprint(payload))


def current(profile):
  b = profile["basis"]
  expected = compose(b["parent"], b["facts"], profile["source"], b["design"])
  require(expected["digest"] == profile["digest"], "composed study drift")
  return expected["recipe"]
