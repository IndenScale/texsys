"""Presentation rules whose inputs are engineering relationships rather than drawing positions."""

from itertools import pairwise
from .catalog import ACCENT, DARK, FINE, MEDIA, line
from .graph import finite, require
from .scene import MID, advance


def signal(sheet, book, tag):
  ref = sheet.get("cross", {}).get(tag)
  if not ref:
    return
  control = next(s for s in book["sheets"] if s["id"] == ref)
  if control["profile"] != "CTRL":
    return
  matches = [(a, b, m) for a, b, m in control["links"] if tag in (a, b)]
  if len(matches) != 1:
    return
  a, b, medium = matches[0]
  return dict(
    to=ref, peer=b if tag == a else a, output=tag == a, medium=medium, point=control["points"][a + ">" + b]["id"]
  )


def handoff(p, tag):
  """Terminate a single cross-sheet signal at its physical port. Multi-signal devices keep page references."""
  meta = signal(p.s, p.book, tag)
  if not meta:
    return False
  node = next(n for n in p.nodes if n["id"] == tag)
  terminals = [
    (name, v)
    for name, v in node["ports"].items()
    if v["kind"] == "signal" and v["direction"] == ("out" if meta["output"] else "in")
  ]
  require(len(terminals) == 1, "CTRL.IO", tag, "signal reference has no unique port")
  port, terminal = terminals[0]
  x, y = terminal["x"], terminal["y"]
  # Take off normal to the symbol before turning toward the off-sheet flag.
  dx = -1 if x < node["x"] else 1
  level = y - 6.2 if y < node["y"] else y
  run = [(x, y)]
  if y != level:
    run.append((x, level))
  x0 = x + dx * 6
  run.append((x0, level))
  medium = meta["medium"]
  _, color, w, dash = MEDIA[medium]
  stub = p.put(line(*run, w=w, c=color, dash=dash), medium, tag)
  stub["handoff"] = dict(**meta, port=port)
  text = meta["point"] + "   " + p.address(meta["to"], tag)
  length = max(26, advance(text) * 2.6 + 5)
  cx = x0 + dx * length / 2
  # The point is at the controller side for a measurement and at the field side for a command.
  sign = dx if meta["output"] else -dx
  back = cx - sign * length / 2
  tip = cx + sign * length / 2
  side = tip - 2.6 * sign
  p.put(
    line(
      (back, level - 3),
      (side, level - 3),
      (tip, level),
      (side, level + 3),
      (back, level + 3),
      (back, level - 3),
      w=0.28,
      c=color,
    ),
    "TAG",
    tag,
  )
  label = p.label(cx - 1.1 * sign, level + 0.97, text, 2.6, c=color, layer="TAG", owner=tag, limit=length - 4)
  p.reference(label, meta["to"], tag)
  p.label(cx, level - 4.3, meta["peer"], 2.65, c=DARK, layer="TAG", owner=tag, limit=length)
  return True


def on_headers(p, runs, elevations, headers):
  if not p.s.get("closed"):
    return
  streams = p.s["streams"]
  if any(not finite(st.get("flow")) for st in streams.values()):
    return
  # Cumulative algebraic flow across each cut of a closed manifold. Keep the two signs independent.
  for tag, x in headers.items():
    q = 0.0
    for (top, bot), r in zip(pairwise(elevations[tag]), runs):
      q += (1 if r[-1] == tag else -1) * streams[r[1]]["flow"]
      if abs(q) < 0.005:
        continue
      medium = p.net.links[r[0], r[1]] if tag == r[0] else p.net.links[r[-2], r[-1]]
      a, b = (top, bot) if q > 0 else (bot, top)
      p.arrow((x, a), (x, b), medium, tag)
      p.items[-1]["header_flow"] = dict(net_m3_h=round(q, 6), above=r[1])


def run_data(p, r, y, st):
  """Non-dimensional process view with clearly identified lumped resistances and calculated pressures."""
  eq = st.get("equivalent")
  if not eq:
    return
  require(
    eq.get("tag") in r[1:-1]
    and all(finite(eq.get(k)) and eq[k] > 0 for k in ("length_m", "inside_mm"))
    and finite(eq.get("velocity_m_s")),
    "PFD.VALUE",
    st["id"],
    "invalid equivalent segment",
  )
  cols = [
    (st["id"], st.get("title", p.net.objects[r[1]]["name"])),
    ("等效段", eq["tag"]),
    ("长度", f"{eq['length_m']:g} m"),
    ("内径", f"{eq['inside_mm']:g} mm"),
    ("流速", f"{abs(eq['velocity_m_s']):.2f} m/s"),
  ]
  x = 51
  widths = (94, 52, 59, 59, 59)
  if "route_data" in st:
    r = st["route_data"]
    widths = (70, 43, 53, 46, 47, 64)
    cols.append(("转弯 / K", f"{r['bends']}   /   {r['k_minor']:.2f}   [?]"))
  for (key, val), width in zip(cols, widths, strict=True):
    p.label(x + 2, y, key, 2.9, "start", ACCENT, "TAG", limit=20)
    p.label(x + 20, y, val, 3.0, "start", DARK, "TAG", limit=width - 24)
    if x > 51:
      p.put(line((x - 2, y - 3), (x - 2, y + 0.3), w=0.2, c=MID), "ZONE")
    x += width
  p.put(line((51, y + 1.9), (372, y + 1.9), w=0.18, c=MID), "ZONE")


def segment_name(p, a, b, st, medium, index):
  station = p.s.get("stations", {}).get(a + ">" + b)
  text = f"{st['id']}-{index:02d}   /   {medium}"
  if station:
    require(finite(station.get("kpag")) and station.get("node"), "PFD.VALUE", p.sid, "pressure station")
    text += f"    {station['node']}   {station['kpag']:.2f} kPa(g)"
  return text


def electrical_fields(sheet):
  fields = [
    ("有功  kW", "kw"),
    ("电流  A", "current"),
    ("线路限值  A", "limit"),
    ("载流率  %", "loading_pct"),
    ("线损  W", "loss_w"),
  ]
  if any("voltage_v" in v or "r_ohm" in v or "x_ohm" in v for v in sheet["feeders"].values()):
    fields += [("每相 R / X   mΩ", "impedance"), ("受端线电压  V", "voltage_v"), ("相对标称压降  %", "drop_pct")]
  if any("route_data" in v for v in sheet["feeders"].values()):
    fields += [("单程 m / 端子 mΩ   试算", "routing")]
  return fields


def bus_info(p):
  rows = p.s.get("inlet_notes", [])
  if not rows:
    return
  require(len(rows) <= 4, "SLD.TABLE", p.sid, "up to four input conditions")
  x = 153 if p.net.transfer else 119
  p.put(line((x, 35), (x, 76), w=0.25, c=MID), "ZONE")
  for i, (key, value) in enumerate(rows):
    p.label(x + 5, 41 + i * 9, key, 2.85, "start", FINE, "NOTE", limit=29)
    p.label(x + 37, 41 + i * 9, value, 3.1, "start", DARK, "NOTE", limit=228 - x)


def motor_link(p, tag, x, y, span):
  """A drive cross-reference is justified only for a motor descended from the same SDL load."""
  for s in p.book["sheets"]:
    if s["profile"] != "SLD" or s["id"] not in p.s.get("refs", []):
      continue
    for edge in s.get("trace", []):
      if edge["endpoints"][-1] != tag:
        continue
      motor = edge["path"][-1]
      if p.book["objects"][motor]["kind"] != "motor":
        continue
      fids = [v["id"] for k, v in s["feeders"].items() if k in edge["path"]]
      if len(fids) != 1:
        continue
      ref = s["id"]
      msg = f"{motor}   /   {fids[0]}   →   {p.address(ref, motor)}"
      if advance(msg) * 2.45 > span:
        continue
      printed = p.label_at(tag, x, y, msg, 2.7, ACCENT, span)
      p.reference(printed, ref, motor)
      return
