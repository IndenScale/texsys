"""PB-06: Standard White-Background Engineering CAD Sheet Projector (SVG)."""

from __future__ import annotations

from html import escape
import math
from pathlib import Path
from typing import Any

from texsys.cross_layer_identity import svg_element_id
from texsys.pyramid_trace import project_trace, select_candidate, validate_pyramid_trace

VALID_SHEET_KINDS = ("mep-plan", "sld", "pid")

_DISCIPLINE_STYLE: dict[str, tuple[str, float, str]] = {
  "tcs": ("#0284c7", 3.0, "none"),
  "fws": ("#0f766e", 2.8, "none"),
  "electrical": ("#d97706", 2.6, "none"),
  "hvac": ("#16a34a", 3.4, "none"),
  "drainage": ("#7c3aed", 2.0, "6,3"),
  "fire": ("#dc2626", 2.2, "none"),
}


def _revision_cloud_path(cx: float, cy: float, rx: float, ry: float, lobes: int = 10) -> str:
  parts: list[str] = []
  for i in range(lobes):
    a0, a1 = (2.0 * math.pi * i) / lobes, (2.0 * math.pi * (i + 1)) / lobes
    x0, y0 = cx + rx * math.cos(a0), cy + ry * math.sin(a0)
    x1, y1 = cx + rx * math.cos(a1), cy + ry * math.sin(a1)
    if i == 0:
      parts.append(f"M {x0:.1f} {y0:.1f}")
    rad = max(8.0, 0.36 * math.hypot(x1 - x0, y1 - y0))
    parts.append(f"A {rad:.1f} {rad:.1f} 0 0 1 {x1:.1f} {y1:.1f}")
  parts.append("Z")
  return " ".join(parts)


def _render_title_block(
  *,
  width: int,
  height: int,
  project_name: str,
  sheet_kind: str,
  candidate_label: str,
  snapshot_digest: str,
  engineering_status: str,
  bus_current: float,
  open_issues: int,
  clash_count: int,
) -> str:
  tb_x, tb_y, tb_w, tb_h = width - 380, 32, 352, height - 64
  stamp_text = "NOT FOR CONSTRUCTION / " + engineering_status.upper()
  stamp_color, stamp_bg = "#b91c1c", "#fef2f2"

  legend_items = [
    ("TCS Liquid Header (PG25)", "#0284c7", "3.0", "none"),
    (f"415V Overhead Busway ({bus_current:g}A)", "#d97706", "2.6", "none"),
    ("CRAH Supply Duct (Morphed)", "#16a34a", "3.4", "none"),
    ("Gravity Drain (1% required)", "#7c3aed", "2.0", "6,3"),
    ("Primary/Sec Steel H-Beams", "#334155", "1.6", "8,4"),
    ("2h Fire Partition Wall", "#b91c1c", "2.6", "none"),
  ]
  legend_svg = []
  for idx, (lbl, col, sw, dash) in enumerate(legend_items):
    ly = tb_y + 188 + idx * 24
    dash_attr = f' stroke-dasharray="{dash}"' if dash != "none" else ""
    legend_svg.append(
      f'<line x1="{tb_x + 16}" y1="{ly}" x2="{tb_x + 56}" y2="{ly}" stroke="{col}" stroke-width="{sw}"{dash_attr}/>'
      f'<text x="{tb_x + 66}" y="{ly + 4}" font-size="11" fill="#1e293b">{escape(lbl)}</text>'
    )

  nx, ny = tb_x + tb_w - 42, tb_y + 52
  north_svg = (
    f'<g transform="translate({nx},{ny})">'
    f'<circle cx="0" cy="0" r="22" fill="#ffffff" stroke="#0f172a" stroke-width="1.4"/>'
    f'<polygon points="0,-16 7,10 0,4 -7,10" fill="#0f172a"/>'
    f'<text x="0" y="-25" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">N</text></g>'
  )

  return f"""
  <g id="cad-title-block">
    <rect x="{tb_x}" y="{tb_y}" width="{tb_w}" height="{tb_h}" fill="#ffffff" stroke="#0f172a" stroke-width="2"/>
    <rect x="{tb_x}" y="{tb_y}" width="{tb_w}" height="106" fill="#f8fafc" stroke="#0f172a" stroke-width="1.2"/>
    <text x="{tb_x + 14}" y="{tb_y + 26}" font-size="11" font-weight="700" fill="#475569" letter-spacing="1">TEXSYS · CONCEPT STUDY</text>
    <text x="{tb_x + 14}" y="{tb_y + 52}" font-size="16" font-weight="800" fill="#0f172a">{escape(project_name)}</text>
    <text x="{tb_x + 14}" y="{tb_y + 74}" font-size="11.5" font-weight="600" fill="#334155">SHEET: {escape(sheet_kind.upper())} · 36×24m HALL · NTS</text>
    <text x="{tb_x + 14}" y="{tb_y + 94}" font-size="10.5" fill="#475569">{escape(candidate_label)}</text>
    {north_svg}
    <line x1="{tb_x}" y1="{tb_y + 158}" x2="{tb_x + tb_w}" y2="{tb_y + 158}" stroke="#0f172a" stroke-width="1"/>
    <text x="{tb_x + 14}" y="{tb_y + 128}" font-size="11" font-weight="700" fill="#0f172a">COORDINATED DIAGNOSTIC SUMMARY</text>
    <rect x="{tb_x + 14}" y="{tb_y + 136}" width="152" height="18" rx="3" fill="#eff6ff" stroke="#93c5fd"/>
    <text x="{tb_x + 22}" y="{tb_y + 149}" font-size="10.5" font-weight="700" fill="#1d4ed8">GEO CLASHES: {clash_count}</text>
    <rect x="{tb_x + 176}" y="{tb_y + 136}" width="160" height="18" rx="3" fill="{'#fef2f2' if open_issues else '#f0fdf4'}" stroke="{'#fca5a5' if open_issues else '#86efac'}"/>
    <text x="{tb_x + 184}" y="{tb_y + 149}" font-size="10.5" font-weight="700" fill="{'#b91c1c' if open_issues else '#15803d'}">L5 OPEN ISSUES: {open_issues}</text>
    <text x="{tb_x + 14}" y="{tb_y + 175}" font-size="11" font-weight="700" fill="#0f172a">DISCIPLINE &amp; STRUCTURAL LEGEND</text>
    {''.join(legend_svg)}
    <line x1="{tb_x}" y1="{tb_y + tb_h - 148}" x2="{tb_x + tb_w}" y2="{tb_y + tb_h - 148}" stroke="#0f172a" stroke-width="1.2"/>
    <rect x="{tb_x + 14}" y="{tb_y + tb_h - 134}" width="{tb_w - 28}" height="44" rx="4" fill="{stamp_bg}" stroke="{stamp_color}" stroke-width="2.2"/>
    <text x="{tb_x + tb_w // 2}" y="{tb_y + tb_h - 107}" text-anchor="middle" font-size="12" font-weight="800" fill="{stamp_color}">{stamp_text}</text>
    <text x="{tb_x + 14}" y="{tb_y + tb_h - 68}" font-size="10" font-weight="700" fill="#475569">SNAPSHOT PROVENANCE DIGEST</text>
    <text x="{tb_x + 14}" y="{tb_y + tb_h - 50}" font-size="9.5" font-family="monospace" fill="#0f172a">{escape(snapshot_digest[:44])}...</text>
    <text x="{tb_x + 14}" y="{tb_y + tb_h - 28}" font-size="9.5" fill="#64748b">Reference calculations · No construction approval</text>
  </g>
  """


def project_cad_sheet_svg(
  trace: dict[str, Any],
  *,
  kind: str = "mep-plan",
  candidate_id: str | None = None,
  width: int = 1920,
  height: int = 1080,
) -> str:
  if kind not in VALID_SHEET_KINDS:
    raise ValueError(f"Unsupported CAD sheet kind {kind!r}; expected one of {VALID_SHEET_KINDS}.")

  validate_pyramid_trace(trace)
  cand = select_candidate(trace, candidate_id)
  cid = str(cand["candidate_id"])
  ev_map = trace["evaluations"][cid]
  all_diags: list[dict[str, Any]] = []
  for ev in ev_map.values():
    all_diags.extend(ev.get("diagnostics") or [])
  steady = ev_map["S0_steady"]["solver_evidence"]["load_bounds"]
  buses = {r["net_id"]: r for r in cand["routes"] if r["discipline"] == "electrical"}
  current = buses["BUS-A"]["rated_current_a"]
  duration = next(s["stimulus"]["outage_duration_s"] for s in trace["scenarios"] if s["scenario_id"] == "S2_grid_outage_10s")

  structure = trace["structure"]
  equipment = [eq for eq in trace["equipment"] if not eq.get("exterior")]
  hl, hw = float(structure["hall_length_m"]), float(structure["hall_width_m"])

  vp_x, vp_y, vp_w, vp_h = 84.0, 78.0, float(width - 510), float(height - 156)
  scale = min(vp_w / hl, vp_h / hw)
  ox = vp_x + 0.5 * (vp_w - hl * scale)
  oy = vp_y + 0.5 * (vp_h - hw * scale)

  def sx(xm: float) -> float:
    return ox + xm * scale

  def sy(ym: float) -> float:
    return oy + (hw - ym) * scale

  parts: list[str] = [
    f'<svg xmlns="http://www.w3.org/2000/svg" data-input-digest="{cand["input_digest"]}" data-trace-digest="{trace["trace_digest"]}" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="Inter, PingFang SC, Helvetica, Arial, sans-serif">',
    f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
    f'<rect x="18" y="18" width="{width - 36}" height="{height - 36}" fill="none" stroke="#0f172a" stroke-width="2.5"/>',
    f'<rect x="26" y="26" width="{width - 52}" height="{height - 52}" fill="none" stroke="#0f172a" stroke-width="1"/>',
    '<defs><pattern id="colHatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
    '<line x1="0" y1="0" x2="0" y2="6" stroke="#334155" stroke-width="1.5"/></pattern></defs>',
  ]

  if kind == "mep-plan":
    grid_x = [("A", 0.0), ("B", 6.0), ("C", 12.0), ("D", 18.0), ("E", 24.0), ("F", 30.0), ("G", 36.0)]
    grid_y = [("1", 0.0), ("2", 6.0), ("3", 12.0), ("4", 18.0), ("5", 24.0)]
    parts.append('<g id="layer-grid" stroke="#cbd5e1" stroke-width="0.9">')
    for lbl, gx in grid_x:
      px = sx(gx)
      parts.append(f'<line x1="{px:.1f}" y1="{sy(0) + 18:.1f}" x2="{px:.1f}" y2="{sy(hw) - 18:.1f}" stroke-dasharray="4,4"/>')
      parts.append(f'<circle cx="{px:.1f}" cy="{sy(hw) - 30:.1f}" r="12" fill="#ffffff" stroke="#0f172a" stroke-width="1.3"/>')
      parts.append(f'<text x="{px:.1f}" y="{sy(hw) - 26:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a" stroke="none">{lbl}</text>')
    for lbl, gy in grid_y:
      py = sy(gy)
      parts.append(f'<line x1="{sx(0) - 18:.1f}" y1="{py:.1f}" x2="{sx(hl) + 18:.1f}" y2="{py:.1f}" stroke-dasharray="4,4"/>')
      parts.append(f'<circle cx="{sx(0) - 30:.1f}" cy="{py:.1f}" r="12" fill="#ffffff" stroke="#0f172a" stroke-width="1.3"/>')
      parts.append(f'<text x="{sx(0) - 30:.1f}" y="{py + 4:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a" stroke="none">{lbl}</text>')
    parts.append(f'<line x1="{sx(0):.1f}" y1="{sy(0) + 32:.1f}" x2="{sx(hl):.1f}" y2="{sy(0) + 32:.1f}" stroke="#0f172a" stroke-width="1.2"/>')
    parts.append(f'<text x="{sx(hl * 0.5):.1f}" y="{sy(0) + 48:.1f}" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a" stroke="none">36,000 mm (6 × 6,000 mm PORTAL BAYS · aidc-steel-hall-36x24x9)</text>')
    parts.append("</g>")

    parts.append(f'<rect x="{sx(0):.1f}" y="{sy(hw):.1f}" width="{hl * scale:.1f}" height="{hw * scale:.1f}" fill="#f8fafc" stroke="#0f172a" stroke-width="2.2"/>')

    parts.append('<g id="layer-beams">')
    for b in structure["beams"]:
      ident = f"AidcHall.structure.{b['id']}"
      soffit = float(b["top_z_m"]) - float(b["depth_m"])
      bw_px = float(b["width_m"]) * scale
      if b["axis"] == "y":
        bx, by = sx(float(b["coord_m"])) - 0.5 * bw_px, sy(float(b["end_m"]))
        bh = (float(b["end_m"]) - float(b["start_m"])) * scale
        parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{bx:.1f}" y="{by:.1f}" width="{bw_px:.1f}" height="{bh:.1f}" fill="#e2e8f0" fill-opacity="0.55" stroke="#334155" stroke-width="1.8" stroke-dasharray="8,4"/>')
        parts.append(f'<text x="{sx(float(b["coord_m"])) + 12:.1f}" y="{sy(22.2):.1f}" font-size="10.5" font-weight="700" fill="#1e293b">{escape(b["id"])} SOFFIT +{soffit:.2f}m</text>')
      else:
        bx, by = sx(float(b["start_m"])), sy(float(b["coord_m"])) - 0.5 * bw_px
        blen = (float(b["end_m"]) - float(b["start_m"])) * scale
        parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{bx:.1f}" y="{by:.1f}" width="{blen:.1f}" height="{bw_px:.1f}" fill="#e2e8f0" fill-opacity="0.28" stroke="#64748b" stroke-width="1.2" stroke-dasharray="6,4"/>')
    parts.append("</g>")

    parts.append('<g id="layer-fire-walls">')
    for w in structure["fire_walls"]:
      ident = f"AidcHall.structure.{w['id']}"
      wt = float(w["thickness_m"]) * scale
      wx, wy = sx(float(w["coord_m"])) - 0.5 * wt, sy(float(w["end_m"]))
      wh = (float(w["end_m"]) - float(w["start_m"])) * scale
      parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{wx:.1f}" y="{wy:.1f}" width="{wt:.1f}" height="{wh:.1f}" fill="#fecaca" stroke="#b91c1c" stroke-width="2.0"/>')
      parts.append(f'<text x="{sx(float(w["coord_m"])) - 8:.1f}" y="{sy(1.8):.1f}" text-anchor="end" font-size="10.5" font-weight="700" fill="#991b1b">2h FIRE PARTITION WALL</text>')
    parts.append("</g>")

    parts.append('<g id="layer-columns">')
    for c in structure["columns"]:
      ident = f"AidcHall.structure.{c['id']}"
      cw, cd = max(9.0, float(c["w"]) * scale), max(9.0, float(c["d"]) * scale)
      parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{sx(float(c["x"])) - 0.5 * cw:.1f}" y="{sy(float(c["y"])) - 0.5 * cd:.1f}" width="{cw:.1f}" height="{cd:.1f}" fill="url(#colHatch)" stroke="#0f172a" stroke-width="1.8"/>')
    parts.append("</g>")

    parts.append('<g id="layer-equipment">')
    for eq in equipment:
      ident = f"AidcHall.{eq['id']}"
      ew, ed = float(eq["w"]) * scale, float(eq["d"]) * scale
      ex, ey = sx(float(eq["x"])) - 0.5 * ew, sy(float(eq["y"])) - 0.5 * ed
      fill = "#dbeafe" if eq["kind"] == "liquid-rack" else ("#ccfbf1" if eq["kind"] in ("cdu", "buffer-tank") else ("#fef3c7" if eq["kind"] == "switchgear" else "#dcfce7"))
      stroke = "#1e3a8a" if eq["kind"] == "liquid-rack" else "#0f172a"
      parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{ex:.1f}" y="{ey:.1f}" width="{ew:.1f}" height="{ed:.1f}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>')
      parts.append(f'<text x="{sx(float(eq["x"])):.1f}" y="{sy(float(eq["y"])) + 3:.1f}" text-anchor="middle" font-size="8" font-weight="700" fill="#0f172a">{escape(eq["id"])}</text>')
    parts.append("</g>")

    parts.append('<g id="layer-routes">')
    for rt in cand["routes"]:
      ident = f"AidcHall.net.{rt['net_id']}"
      col, sw, dash = _DISCIPLINE_STYLE.get(rt["discipline"], ("#0284c7", 2.5, "none"))
      pts_str = " ".join(f"{sx(float(p[0])):.1f},{sy(float(p[1])):.1f}" for p in rt["waypoints"])
      dash_attr = f' stroke-dasharray="{dash}"' if dash != "none" else ""
      parts.append(f'<polyline id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" points="{pts_str}" fill="none" stroke="{col}" stroke-width="{sw}" stroke-linejoin="round"{dash_attr}/>')
      for comp in rt.get("compromises") or []:
        cx, cy = sx(float(comp["coord_xyz"][0])), sy(float(comp["coord_xyz"][1]))
        if comp["action"] == "beam_web_sleeve":
          parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6.5" fill="#ffffff" stroke="#0284c7" stroke-width="2"/>')
        elif comp["action"] == "under_beam_ubend":
          parts.append(f'<rect x="{cx - 6:.1f}" y="{cy - 6:.1f}" width="12" height="12" fill="#fff7ed" stroke="#ea580c" stroke-width="1.8"/>')
        elif comp["action"] == "firewall_penetration":
          parts.append(f'<rect x="{cx - 5.5:.1f}" y="{cy - 5.5:.1f}" width="11" height="11" fill="#fee2e2" stroke="#b91c1c" stroke-width="1.6"/>')
    parts.append("</g>")

    if all_diags:
      eq_pos = {eq["id"]: (float(eq["x"]), float(eq["y"])) for eq in equipment}
      rt_pos = {rt["net_id"]: (float(rt["waypoints"][len(rt["waypoints"]) // 2][0]), float(rt["waypoints"][len(rt["waypoints"]) // 2][1])) for rt in cand["routes"] if rt.get("waypoints")}
      parts.append('<g id="layer-revision-clouds">')
      for idx, diag in enumerate(all_diags[:6], 1):
        tgt = str(diag.get("target") or "")
        tx, ty = eq_pos.get(tgt, rt_pos.get(tgt, (18.0, 7.2)))
        px, py = sx(tx), sy(ty)
        parts.append(f'<path d="{_revision_cloud_path(px, py, 44.0, 30.0)}" fill="#fee2e2" fill-opacity="0.32" stroke="#dc2626" stroke-width="2.0"/>')
        parts.append(f'<circle cx="{px + 38:.1f}" cy="{py - 26:.1f}" r="11" fill="#dc2626"/>')
        parts.append(f'<text x="{px + 38:.1f}" y="{py - 22:.1f}" text-anchor="middle" font-size="10.5" font-weight="800" fill="#ffffff">{idx}</text>')
        parts.append(f'<text x="{px:.1f}" y="{py + 42:.1f}" text-anchor="middle" font-size="9.5" font-weight="800" fill="#b91c1c">{escape(str(diag.get("code", "")))}</text>')
      parts.append("</g>")

  elif kind == "sld":
    nodes = []
    parts.append('<g id="layer-sld">')
    for i, row in enumerate("AB", 1):
      y = 120 + i*185
      load = steady["rows"][row]
      nodes.extend([
        (f"AidcHall.SWG-0{i}", f"415V SWG-0{i}", 185, y, "#fef3c7", "#d97706"),
        (f"AidcHall.net.BUS-{row}", f"BUS-{row} · {current:g} A", 530, y, "#ffedd5", "#ea580c"),
        (f"AidcHall.RACK-{row}12", f"ROW {row} · {len(load['racks'])} racks · {load['it_kw']:g} kW", 896, y, "#dbeafe", "#1d4ed8"),
      ])
      parts.append(f'<line x1="360" y1="{y}" x2="920" y2="{y}" stroke="#d97706" stroke-width="2.8"/>')
      parts.append(f'<text x="530" y="{y+52}" font-size="13" fill="#9f1239">Unity PF · upper bound {load["unity_pf_upper_bound_kw"]:.1f} kW · margin {load["margin_kw"]:+.1f} kW</text>')
    for ident, lbl, nx, ny, fill, stroke in nodes:
      parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{nx}" y="{ny - 28}" width="230" height="56" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
      parts.append(f'<text x="{nx + 115}" y="{ny + 4}" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">{escape(lbl)}</text>')
    s4 = ev_map.get("S4_short_circuit_tcc", {}).get("solver_evidence", {})
    parts.append(f'<text x="220" y="720" font-size="13" font-weight="700" fill="#0f172a">Screening estimate · Ik3={s4.get("ik3_ka")} kA · TCC dt={s4.get("tcc_delta_s")} s · Eddy Hotspot={s4.get("hotspot_temp_c")} C</text></g>')

  else:
    nodes = [("AidcHall.BUF-01", f"BUFFER ({cand['params']['buffer_tank_m3']} m3)", 160, 420, "#ccfbf1", "#0f766e")]
    parts.append('<g id="layer-pid">')
    for i, row in enumerate("AB", 1):
      y = 120 + 200*i
      cdu = f"CDU-0{i}"
      nodes.extend([
        ("AidcHall."+cdu, f"{cdu} · {steady['active_cdu_kw'][cdu]:g} kW", 460, y, "#dbeafe", "#0284c7"),
        (f"AidcHall.net.TCS-SUPPLY-{row}", f"TCS-{row} DN{cand['params']['tcs_header_dn_mm']}", 760, y, "#e0f2fe", "#0369a1"),
        (f"AidcHall.RACK-{row}12", "ROW "+row+" · representative rack", 1040, y, "#e2e8f0", "#0f172a"),
      ])
      parts.append(f'<path d="M370 420 H410 V{y} H1040" stroke="#0284c7" fill="none" stroke-width="3"/>')
      parts.append(f'<path data-texsys-id="AidcHall.net.TCS-RETURN-{row}" d="M1145 {y+26} V{y+65} H565 V{y+26}" stroke="#0f766e" fill="none" stroke-width="2"/>')
    parts.append(f'<text x="160" y="670" font-size="14" fill="#9f1239">CDU group · liquid duty {steady["liquid_kw"]:.1f} kW · margin {steady["liquid_margin_kw"]:+.1f} kW</text>')
    for ident, lbl, nx, ny, fill, stroke in nodes:
      parts.append(f'<rect id="{svg_element_id(ident)}" data-texsys-id="{escape(ident)}" x="{nx}" y="{ny - 26}" width="210" height="52" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
      parts.append(f'<text x="{nx + 105}" y="{ny + 4}" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">{escape(lbl)}</text>')
    s3 = ev_map.get("S3_moc_water_hammer", {}).get("solver_evidence", {})
    s2 = ev_map.get("S2_grid_outage_10s", {}).get("solver_evidence", {})
    parts.append(f'<text x="160" y="720" font-size="13" font-weight="700" fill="#0f172a">MOC Surge={s3.get("peak_pressure_kpa_g")} kPa(g) · {duration:g}s Outage Tj={s2.get("peak_coldplate_tj_c")} C · CHF={s2.get("min_chf_margin")}</text></g>')

  parts.append(
    _render_title_block(
      width=width, height=height, project_name=str(trace.get("project_name") or "AIDC-HALL"),
      sheet_kind=kind, candidate_label=str(cand.get("label") or cid),
      snapshot_digest=str(cand.get("input_digest") or trace.get("source_digest") or ""),
      engineering_status=cand["engineering_status"], bus_current=current, open_issues=len(all_diags),
      clash_count=int(cand.get("pnr_summary", {}).get("clash_count", 0)),
    )
  )
  parts.append("</svg>\n")
  return "\n".join(parts)


def export_project_cad_sheet(
  project_root: Path,
  *,
  kind: str = "mep-plan",
  output_path: Path,
  candidate_id: str | None = None,
) -> dict[str, Any]:
  root = project_root.expanduser().resolve()
  trace = project_trace(root)
  svg = project_cad_sheet_svg(trace, kind=kind, candidate_id=candidate_id)
  out = output_path.expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  out.write_text(svg, encoding="utf-8")
  return {
    "schema_version": 1, "kind": kind, "output_path": str(out), "bytes": out.stat().st_size,
    "data_texsys_id_count": svg.count("data-texsys-id="),
    "not_for_construction_stamp": "NOT FOR CONSTRUCTION /" in svg,
    "engineering_valid": False, "engineering_status": select_candidate(trace, candidate_id)["engineering_status"],
    "source_digest": trace["source_digest"], "trace_digest": trace["trace_digest"],
  }
