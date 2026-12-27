"""Open studies project typed terminal contracts, even where a complete solver model is unavailable.

The profile is deliberately distinct from the checked two-header, radial and dual-rack sheets.
A type specimen never participates in a network. An omitted port needs a reason, not a fake line.
"""

from collections import defaultdict
from graphlib import TopologicalSorter, CycleError
from .catalog import ACTUATED, NON_RETURN, CATALOG
from .graph import Invalid, tag_of

MEDIA_KINDS = {
  "CHWS": "water",
  "CHWR": "water",
  "CW": "water",
  "CWR": "water",
  "W": "water",
  "FH": "water",
  "FWS-S": "fws",
  "FWS-R": "fws",
  "TCS-S": "tcs",
  "TCS-R": "tcs",
  "AIR": "air",
  "FLOW": "function",
  "ENERGY": "function",
  "HEAT": "heat",
  "SENSE": "sense",
  "SIG": "signal",
  "ALM": "alarm",
  "STATE": "status",
  "AC": "ac",
  "RES": "reserve",
}
FUNCTIONAL = {"ENERGY", "HEAT", "FLOW"}
DISCIPLINES = {
  "BFD": FUNCTIONAL,
  "PFD": FUNCTIONAL | {"CW", "CWR", "CHWS", "CHWR", "W", "TCS-S", "TCS-R", "FWS-S", "FWS-R", "AIR"},
  "PID": {"CW", "CWR", "W", "CHWS", "CHWR", "SIG", "SENSE", "HEAT", "TCS-S", "TCS-R", "FWS-S", "FWS-R"},
  "FIRE": {"FH", "ALM", "SENSE", "SIG", "STATE"},
  "SLD": {"AC", "RES", "ENERGY"},
  "CTRL": {"SIG", "STATE", "ALM", "SENSE"},
}
# Match the side and direction of an interface even if the two pins carry the same fluid.
FIXED = {
  "paired-header": {"s_in": "CHWS", "s_out": "CHWS", "r_in": "CHWR", "r_out": "CHWR"},
  "supply-return": {"supply": "CHWS", "return": "CHWR"},
  "return-supply": {"supply": "CHWS", "return": "CHWR"},
  "service-hub": {"cold": "CHWS", "facility": "FWS-S", "service": "FLOW"},
  "condenser": {"in": "CW", "out": "CWR"},
  "fire-main": {"in": "FH", "out": "FH"},
  "tower": {"in": "CWR", "out": "CW"},
  "evaporator": {"in": "CHWR", "out": "CHWS"},
  "tap-high": {"in": "CHWS", "out": "CHWS"},
  "tap-low": {"in": "CHWR", "out": "CHWR"},
  "facility-supply": {"out": "FWS-S"},
  "facility-return": {"in": "FWS-R"},
  "facility-valve": {"in": "FWS-S", "out": "FWS-S"},
  "facility-hx": {"in": "FWS-S", "out": "FWS-R", "q": "HEAT"},
  "coolant-hx": {"in": "TCS-R", "out": "TCS-S", "q": "HEAT"},
  "coolant-pump": {"in": "TCS-S", "out": "TCS-S"},
  "coolant-filter": {"in": "TCS-S", "out": "TCS-S"},
  "manifold-s": {"in": "TCS-S", "out": "TCS-S"},
  "manifold-r": {"in": "TCS-R", "out": "TCS-R"},
  "cold-plate": {"in": "TCS-S", "out": "TCS-R"},
  "cdu": {"facility_in": "FWS-S", "facility_out": "FWS-R", "tcs_supply": "TCS-S", "tcs_return": "TCS-R"},
  "status-pump": {"in": "FH", "out": "FH"},
  "hydrant-end": {"in": "FH"},
}
# Representations with an explicit change of abstraction, not interchangeable physical equipment.
VIEWS = {
  "coil": {"air-terminal"},
  "cold-plate": {"plate-load"},
  "return-supply": {"service-hub", "facility-supply"},
  "paired-header": {"supply-return"},
  "speed-pump": {"pump"},
  "water-supply": {"function"},
}


def expected_kind(kind, medium):
  if medium == "HEAT" and kind in {"function", "heat-transfer"}:
    return "function"
  return MEDIA_KINDS[medium]


def non_cyclic(net, edges, rule):
  sorter = TopologicalSorter()
  for a, b in edges:
    sorter.add(b, a)
  try:
    sorter.prepare()
  except CycleError as exc:
    raise Invalid(rule, net.sid, f"cycle {exc.args[1]}") from exc


def validate_interfaces(net):
  s = net.sheet
  discipline = s.get("discipline")
  plan = s.get("contracts", {})
  edges = {a + ">" + b for a, b in net.links}
  net.ok(
    discipline in DISCIPLINES
    and not s.get("taps")
    and not s.get("trace")
    and isinstance(plan, dict)
    and set(plan) == edges
    and "edge_basis" in s,
    "MAP.CUT",
    "unassigned discipline, source or port pair",
  )
  views = s.get("views", {})
  types = s.get("specimens", [])
  facts = s.get("fact_tags", [])
  net.ok(
    isinstance(facts, list)
    and len(set(facts)) == len(facts)
    and all(
      t in net.kinds and net.objects[t].get("detail") and net.objects[t].get("detail_basis", "?") != "?" for t in facts
    ),
    "BOOK.SOURCE",
    "fact tags must cite an explicit detail source",
  )
  net.ok(isinstance(views, dict) and set(views) <= net.nodes, "MAP.CUT", "unbound view")
  for tag, view in views.items():
    original = net.kinds[tag]
    net.ok(
      view in VIEWS.get(original, set()) or (view == "function" and discipline == "BFD"),
      "MAP.CUT",
      f"{tag} incompatible projection",
    )
    net.kinds[tag] = view
  net.ok(
    isinstance(types, list)
    and len(set(types)) == len(types)
    and not (set(types) & net.nodes)
    and all(net.kinds[tag] in {net.kinds[t] for t in net.nodes} and net.kinds[tag] != "function" for tag in types),
    "MAP.CUT",
    "type references must have a separate, connected instance",
  )
  net.ok(all(k in CATALOG for k in net.kinds.values()) and set(net.kinds) == tag_of(s), "LINK.PORT", "implicit symbol")
  groups = s.get("groups", {})
  net.ok(
    isinstance(groups, dict)
    and 1 <= len(groups) <= 5
    and all(isinstance(g, str) and g and isinstance(t, str) and t.strip() for g, t in groups.items()),
    "MAP.CUT",
    "one to five groups with limitations",
  )
  open_pins = s.get("open", {})
  net.ok(
    isinstance(open_pins, dict) and all(isinstance(reason, str) and reason.strip() for reason in open_pins.values()),
    "MAP.CUT",
    "missing reason for open ports",
  )
  required = set()
  occupied = {}
  poles = set()
  origins = defaultdict(dict)
  used_groups = set()
  for t in net.nodes:
    for name, spec in CATALOG[net.kinds[t]]["ports"].items():
      if not spec["optional"]:
        required.add(t + "." + name)
  for (a, b), m in sorted(net.links.items()):
    uid = a + ">" + b
    spec = plan[uid]
    net.ok(
      isinstance(spec, dict)
      and set(spec) == {"ports", "group", "flow"}
      and isinstance(spec["flow"], str)
      and spec["flow"].strip()
      and spec["group"] in groups
      and isinstance(spec["ports"], list)
      and len(spec["ports"]) == 2
      and all(isinstance(v, str) for v in spec["ports"]),
      "MAP.CUT",
      uid + " invalid contract",
    )
    used_groups.add(spec["group"])
    net.ok(m in DISCIPLINES[discipline], "LINK.MEDIA", uid + " wrong discipline")
    for t, pid, direction in zip([a, b], spec["ports"], ["out", "in"], strict=True):
      kind = net.kinds[t]
      ref = t + "." + pid
      port = CATALOG[kind]["ports"].get(pid)
      rule = (
        "MAP.ALARM"
        if discipline == "FIRE"
        else "MAP.RESERVE"
        if m == "RES"
        else "MAP.HEAT"
        if m == "HEAT" or kind in {"facility-hx", "coolant-hx"}
        else "LINK.PORT"
      )
      net.ok(
        port and port["direction"] == direction and port["kind"] == expected_kind(kind, m),
        rule,
        uid + " " + ref + " type/direction",
      )
      point = (t, port["x"], port["y"])
      net.ok(ref not in occupied and point not in poles, "LINK.PORT", f"{ref} used twice")
      net.ok(FIXED.get(kind, {}).get(pid, m) == m, rule, uid + " " + ref + " side")
      occupied[ref] = m
      origins[t][pid] = b if t == a else a
      poles.add(point)
    if m == "HEAT":
      net.ok(
        (net.kinds[a] == "coolant-hx" and net.kinds[b] == "facility-hx")
        or (net.kinds[a] in {"function", "heat-transfer"} and net.kinds[b] in {"function", "heat-transfer"}),
        "MAP.HEAT",
        uid,
      )
    if m == "SENSE":
      if net.kinds[b] in {"differential", "PDT"}:
        net.ok(
          net.kinds[a] == {"high": "tap-high", "low": "tap-low"}.get(spec["ports"][1]),
          "MAP.SENSE",
          uid + " reversed polarity",
        )
      elif net.kinds[a] in {"tap-low", "tap-high"}:
        net.ok(False, "MAP.SENSE", uid + " requires a twin-tap transmitter")
      elif net.kinds[a] in {"tap-water", "fire-main", "manifold-s"}:
        net.ok(
          net.kinds[b] == {"tap-water": "PT", "fire-main": "PT", "manifold-s": "TT"}[net.kinds[a]],
          "MAP.SENSE",
          uid + " sensor kind",
        )
    if m == "SIG" and discipline == "FIRE":
      net.ok(net.kinds[b] == "read-only" and net.kinds[a] == "PT", "MAP.ALARM", uid + " unproven automatic action")
  net.ok(used_groups == set(groups), "MAP.CUT", "empty section")
  missing = required - set(occupied)
  net.ok(set(open_pins) == missing, "MAP.CUT", f"open pin declarations differ from {sorted(missing)}")
  for key, reason in sorted(open_pins.items()):
    net.pending("MAP.CUT", key + "  " + reason)
  for t in sorted(net.nodes):
    kind = net.kinds[t]
    connected = origins[t]
    if kind in {"differential", "PDT"}:
      net.ok(set(connected) == {"high", "low", "signal"} and connected["high"] != connected["low"], "MAP.SENSE", t)
    if kind in {"facility-hx", "coolant-hx"}:
      net.ok(set(connected) == {"q", "in", "out"}, "MAP.HEAT", t + " incomplete side")
    if kind in {"PIC", "TIC"}:
      sensor = "TT" if kind == "TIC" else ("PT", "differential", "PDT")
      net.ok(
        "in" in connected and net.kinds[connected["in"]] in ((sensor,) if isinstance(sensor, str) else sensor),
        "MAP.SENSE",
        t + " input",
      )
    if kind in {
      "gate",
      *ACTUATED,
      "strainer",
      *NON_RETURN,
      "pump",
      "status-pump",
      "speed-pump",
      "tap-water",
      "filter",
    }:
      net.ok(
        len({occupied[t + "." + k] for k in ["in", "out"] if k in connected}) <= 1, "LINK.MEDIA", t + " changes circuit"
      )
    if kind in ACTUATED and "cmd" not in connected:
      net.pending("PID.ACT", t + "  调节与反馈未接入")
    if kind in {"bus-section", "reserve-out", "reserve-gen", "mains"}:
      net.ok(not any(key.startswith(t + ".") for key in open_pins), "MAP.RESERVE", t + " missing power connection")
  non_cyclic(net, [e for e, m in net.links.items() if m in FUNCTIONAL], "BFD.FLOW")
  if discipline == "SLD":
    non_cyclic(net, [e for e, m in net.links.items() if m in {"AC", "RES"}], "SLD.RADIAL")
    net.ok(any(m == "AC" for m in net.links.values()), "SLD.RADIAL", "normal supply missing")
    selectors = {t for t in net.nodes if net.kinds[t] == "reserve-out"}
    net.ok(
      s.get("alternatives", {}) == {t: "unresolved" for t in selectors},
      "MAP.RESERVE",
      "no simultaneous feed assumption",
    )
    for t in selectors:
      net.ok(
        net.kinds[origins[t]["in"]] == "reserve-gen"
        and len(net.outs[t]) == 2
        and all(net.kinds[k] == "bus-section" and "normal" in origins[k] for k in net.outs[t]),
        "MAP.RESERVE",
        t,
      )
      net.pending("MAP.RESERVE", t + "  仅列备选去向，转换、互锁及可用性未决")
    net.pending("SLD.PROTECT", "保护、电缆与运行方式缺证")
  if discipline == "FIRE":
    non_cyclic(net, net.links, "MAP.ALARM")
    net.pending("MAP.ALARM", "水力条件、消防联动及因果矩阵待核")
  net.pending("MAP.CUT", "本页仅核接口与图面。缺失参数与假设接法不作签发依据。")
