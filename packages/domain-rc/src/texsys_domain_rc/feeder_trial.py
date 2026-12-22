"""Explicit AC load-flow design for greenfield candidates. Does not certify protection or ride-through."""


def greenfield_feeders(spec: dict, racks: list[dict], models: dict, refs: dict) -> dict:
  """Select one regulated UPS terminal per group and full-length busway runs, 35 °C / 50 Hz / PF 1."""
  busway, ups = models["busway"], models["ups"]
  if busway.liberty is None or not racks:
    raise ValueError("A locked AC busway table and nonempty rack list are required.")
  props = busway.specification["properties"]
  rating = busway.liberty.operating_envelope["rated_current_a"]
  if "400V 3-phase 500 kW" not in ups.specification["interfaces"]["ac_critical_out"]["spec"]:
    raise ValueError("UPS terminal is not the selected 400 V, 500 kW source.")
  length = busway.specification["envelope_m"][0]
  # Design choice: one incoming section, then enough whole sections to span the hall.
  sections = spec["sections"]
  if type(sections) is not int or sections <= 0:
    raise ValueError("Missing whole busway sections.")
  r = length * props["r1_35c_mohm_per_m"] / 1000
  x = length * props["x1_50hz_mohm_per_m"] / 1000
  buses, branches, sources, loads = [], [], [], []
  # Grouping is an input. A change in rack power must never silently add UPS units.
  count = spec["racks_per_ups"]
  if type(count) is not int or count < 1:
    raise ValueError("A rack exceeds the selected UPS terminal.")
  for i in range(0, len(racks), count):
    group = racks[i:i + count]
    start, end = f"UPS-{i}-OUT", f"ROW-{i}-END"
    buses.extend({"id": b, "kind": "ac-3ph", "base_kv": 0.4} for b in (start, end))
    sources.append({"id": f"UPS-{i}", "bus_id": start, "v_pu": 1.0, "r_thevenin_ohm": r, "x_thevenin_ohm": x,
                    "rated_kw": 500, "ref": refs["ups"]})
    branches.append({"id": f"KTC-{i}", "from_bus": start, "to_bus": end, "r_ohm": r * sections,
                     "x_ohm": x * sections, "ampacity_a": rating, "ref": refs["busway"], "length_m": length * sections})
    loads.extend({"id": rack["id"], "bus_id": end, "p_kw": rack["power_kw"], "pf": 1.0} for rack in group)
  return {"buses": buses, "branches": branches, "sources": sources, "loads": loads,
          "basis": "synthetic regulated UPS terminals, 35 degC, PF=1, 50 Hz. No upstream fault or standby qualification."}
