"""Independent drawing and quantity observations with printed and internal line IDs kept separate."""

from collections import defaultdict
from texsys.formal import _check_schema, _check_semantics
from texsys.sdl_text import parse_sdl_text, json_to_sdl_text
from probe import rows

DRAWING = "https://www.cime.es/documents/documents/868docpub.pdf#page="
BILL = "https://www.cime.es/documents/documents/879docpub.pdf#page="
PANEL_UNITS = {
  "panel_w": "W",
  "nominal_w": "W",
  "multiplier": "1",
  "panel_mm2": "mm2",
  "tube_mm": "mm",
  "breaker_a": "A",
  "breaking_ka": "kA",
  "rcd_a": "A",
  "rcd_ma": "mA",
  "bill_m": "m",
  "bill_units": "1",
  "drawing_breaking_ka": "kA",
  "drawing_mm2": "mm2",
  "contactor_a": "A",
  "drawing_limit": "1",
  "drawing_a": "A",
  "drawing_u_ll": "V",
  "drawing_u_ln": "V",
  "drawing_pf": "1",
  "drawing_cores": "1",
  "bill_cores": "1",
  "bill_mm2": "mm2",
  "bill_w": "W",
}


def drawing_rows():
  segments = []
  for path in rows("drawings"):
    start = path["origin"]
    for n, item in enumerate(path["destinations_and_metres"].split(), int(path["first_line"])):
      end, m = item.split(":")
      segments.append(
        {"net": path["net"], "sheet": path["page"], "start": start, "end": end, "length_m": float(m), "printed": n}
      )
      start = end
  return segments


def _q(value, unit, ref):
  return dict(value=float(value), unit=unit, state="known", source=ref)


def _label(net, tag):
  return net + "_N" + tag.replace(".", "_")


def is_chamber(tag):
  return tag in {"R1", "R2", "13", "Junction"}


def references(panel, route, wire, lamps):
  out = {name: panel for name in PANEL_UNITS}
  for name in PANEL_UNITS:
    if name.startswith("drawing_") or name in {"nominal_w", "multiplier"}:
      out[name] = route
    if name.startswith("bill_"):
      out[name] = lamps if name in {"bill_units", "bill_w"} else wire
  return out


def encode(schedule, segments):
  """Model source conflicts in a separate document. Never overwrite the calculated design."""
  port = {"kind": "ac-power", "direction": "inout", "max_connections": 32}
  graph = {"instances": {}, "connections": [], "nets": {}}
  parts = {
    "Record": graph,
    "Board": {"ports": {"out": port}},
    "Tap": {"ports": {"p": port}},
    "Chamber": {"ports": {"p": port}},
    "CuRVK": {},
    "RZ1": {},
    "CarandiniL114": {},
  }
  for kind in ("BreakerBC", "ResidualAC", "Contactor"):
    parts[kind] = {
      "ports": {"input": {"kind": "ac-power", "direction": "in"}, "output": {"kind": "ac-power", "direction": "out"}}
    }
  instances = graph["instances"]
  instances.update(
    {
      "GG31450V": {"component": "RZ1"},
      "MEJ_EL_0060": {"component": "CarandiniL114"},
      "CableSpec": {"component": "CuRVK"},
    }
  )
  for s in schedule:
    key = s["net"]
    ref = DRAWING + s["panel_page"]
    sheet = next(r["sheet"] for r in segments if r["net"] == key)
    refs = references(ref, DRAWING + sheet, BILL + s["bill_page_m"], BILL + s["bill_page_units"])
    if (s["bill_wire"], s["bill_luminaire"], s["bill_cable"], s["panel_curves"]) != (
      "GG31450V",
      "MEJ.EL.0060",
      "RZ1",
      "B,C",
    ):
      raise ValueError("Unsupported bill item or panel curve")
    if s["drawing_curves"] not in {"B,C", "B", ""}:
      raise ValueError("Unsupported drawing curve")
    curve = "Valid" + (s["drawing_curves"].replace(",", "") or "Unspecified")
    parts[curve] = {}
    instances[curve] = {"component": curve}
    board = "CM" + key[1]
    instances[board] = {"component": "Board"}
    net = {
      "kind": "ac-power",
      "connections": [],
      "parameters": {k: _q(s[k], unit, refs.get(k, ref)) for k, unit in PANEL_UNITS.items()},
      "bindings": {"bill_cable": s["bill_wire"], "bill_lamps": s["bill_luminaire"].replace(".", "_"), "valid": curve},
    }
    graph["nets"][key] = net
    src = board + ".out"
    for kind in ("BreakerBC", "ResidualAC", "Contactor"):
      name = key + "_" + kind
      instances[name] = {"component": kind}
      net["connections"].append(name)
      graph["connections"].append({"id": name, "from": src, "to": name + ".input"})
      src = name + ".output"
  for row in segments:
    key = row["net"]
    net = graph["nets"][key]
    start, end = row["start"], row["end"]
    dest = _label(key, end)
    if dest in instances:
      raise ValueError(f"Duplicate receiving node: {dest}")
    instances[dest] = {"component": "Chamber" if is_chamber(end) else "Tap"}
    # The actual receiving node disambiguates repeated printed callouts.
    ident = "To_" + dest
    net["connections"].append(ident)
    src = key + "_Contactor.output" if start == "CM" else _label(key, start) + ".p"
    ref = DRAWING + row["sheet"]
    graph["connections"].append(
      {
        "id": ident,
        "from": src,
        "to": dest + ".p",
        "bindings": {"wire": "CableSpec"},
        "parameters": {"length": _q(row["length_m"], "m", ref), "callout": _q(row["printed"], "1", ref)},
      }
    )
  return {"schema_version": 2, "root": "Record", "components": parts}


def decode(doc):
  """Read only the SDL document. Check the protection sequence and preserve source distinctions."""
  errors = _check_schema(doc, "record") or _check_semantics(doc, "record")
  if errors:
    raise ValueError(errors[0])
  graph = doc["components"][doc["root"]]
  instances = graph["instances"]
  links = {b["id"]: b for b in graph["connections"]}
  reconstructed, segments = [], []
  drawn = defaultdict(list)
  used = set()
  if len(links) != len(graph["connections"]):
    raise ValueError("Repeated internal wire identity")
  for key, net in graph["nets"].items():
    valid = net["bindings"].get("valid")
    if valid not in {"ValidB", "ValidBC", "ValidUnspecified"} or instances[valid]["component"] != valid:
      raise ValueError("Unrecognized curve set")
    if net["kind"] != "ac-power" or net["bindings"] != {
      "bill_cable": "GG31450V",
      "bill_lamps": "MEJ_EL_0060",
      "valid": valid,
    }:
      raise ValueError("Bill identity changed")
    params = net["parameters"]
    used.update(net["bindings"].values())
    if {role: instances[v]["component"] for role, v in net["bindings"].items()} != {
      "bill_cable": "RZ1",
      "bill_lamps": "CarandiniL114",
      "valid": valid,
    }:
      raise ValueError("Unknown bill item")
    if {k: b["unit"] for k, b in params.items()} != PANEL_UNITS:
      raise ValueError("Schedule units changed")
    if any(p["state"] != "known" for p in params.values()):
      raise ValueError("Unresolved schedule quantity")
    rec = {"net": key, **{k: b["value"] for k, b in params.items()}}
    rec["panel_page"] = params["panel_w"]["source"].removeprefix(DRAWING)
    rec["bill_page_m"] = params["bill_m"]["source"].removeprefix(BILL)
    rec["bill_page_units"] = params["bill_units"]["source"].removeprefix(BILL)
    rec.update(
      bill_wire=net["bindings"]["bill_cable"],
      bill_luminaire=net["bindings"]["bill_lamps"].replace("_", "."),
      bill_cable=instances[net["bindings"]["bill_cable"]]["component"],
      panel_curves=",".join(instances[key + "_BreakerBC"]["component"].removeprefix("Breaker")),
      drawing_curves="" if valid == "ValidUnspecified" else ",".join(valid.removeprefix("Valid")),
    )
    route = params["drawing_mm2"]["source"]
    refs = references(DRAWING + rec["panel_page"], route, BILL + rec["bill_page_m"], BILL + rec["bill_page_units"])
    if any(params[name]["source"] != ref for name, ref in refs.items()):
      raise ValueError("Mixed schedule provenance")
    reconstructed.append(rec)
    members = set(net["connections"])
    board = "CM" + key[1]
    if instances[board]["component"] != "Board":
      raise ValueError("Missing board")
    used.add(board)
    start = board + ".out"
    for kind in ("BreakerBC", "ResidualAC", "Contactor"):
      name = key + "_" + kind
      used.add(name)
      members.remove(name)
      link = links.pop(name)
      if instances[name]["component"] != kind or link["from"] != start or link["to"] != name + ".input":
        raise ValueError(f"{key}: missing or reordered protective device")
      start = name + ".output"
    for cid in sorted(members):
      link = links.pop(cid)
      if link.get("bindings") != {"wire": "CableSpec"} or instances["CableSpec"]["component"] != "CuRVK":
        raise ValueError(f"{cid}: wrong conductor")
      used.add("CableSpec")
      p = link["parameters"]
      if p.keys() != {"length", "callout"} or any(x["state"] != "known" for x in p.values()):
        raise ValueError("Incomplete drawing quantities")
      if p["length"]["source"] != p["callout"]["source"] or p["length"]["source"] != route:
        raise ValueError("Mixed drawing provenance")
      if p["length"]["unit"] != "m" or p["callout"]["unit"] != "1":
        raise ValueError("Drawing units changed")

      def terminal(endpoint):
        if not endpoint.startswith(key + "_N") or not endpoint.endswith(".p"):
          raise ValueError("Cross-circuit drawing endpoint")
        return endpoint[len(key) + 2 : -2].replace("_", ".")

      frm = "CM" if link["from"] == start else terminal(link["from"])
      to = terminal(link["to"])
      tag = _label(key, to)
      used.add(tag)
      if cid != "To_" + tag or instances[tag]["component"] != ("Chamber" if is_chamber(to) else "Tap"):
        raise ValueError(f"{cid}: inconsistent receiving device")
      m = p["length"]["value"]
      n = p["callout"]["value"]
      if m <= 0 or n <= 0 or int(n) != n:
        raise ValueError("Invalid drawing dimension or callout")
      drawn[key].append((frm, to, m, str(int(n))))
      segments.append(
        dict(net=key, start=frm, end=to, length_m=m, printed=n, sheet=p["length"]["source"].removeprefix(DRAWING))
      )
    parents = {end: origin for origin, end, *_ in drawn[key]}
    if len(parents) != len(drawn[key]) or list(parents.values()).count("CM") != 1:
      raise ValueError(f"{key}: invalid radial tree")
    for node in parents:
      seen = set()
      while node != "CM":
        if node in seen or node not in parents:
          raise ValueError(f"{key}: unreachable receiving device")
        seen.add(node)
        node = parents[node]
  if links or used != instances.keys():
    raise ValueError("Unassigned drawing circuit")
  return reconstructed, segments, drawn


def round_trip():
  doc = encode(rows("schedules"), drawing_rows())
  restored = parse_sdl_text(json_to_sdl_text(doc))
  if restored != doc:
    raise ValueError("Drawing transport changed facts")
  return restored, decode(restored)
