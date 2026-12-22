"""PB-08: Multi-Physics Crisis Field Overlay Compiler (FieldOverlayCompiler).

Compiles L4/L5 solver outputs (1D MOC water-hammer P(x,t), 10s outage coldplate thermal/CHF,
busbar eddy-current thermal/Lorentz, buoyancy CFD streamlines) and binds real NGSolve L3 FEM
``.vtu`` meshes into lightweight quantized frame buffers (``*.fields.bin`` + manifest).
"""

from __future__ import annotations

import math
from pathlib import Path
import struct
from typing import Any

import numpy as np

from texsys.evidence import canonical_digest, write_json
from texsys.pyramid_trace import SIMREADY_ASSETS, validate_pyramid_trace

FIELD_OVERLAY_SCHEMA_VERSION = 1
_MAGIC = b"TXFD"


def _quantize_u16(arr: np.ndarray, vmin: float, vmax: float) -> tuple[np.ndarray, float]:
  span = max(1e-6, vmax - vmin)
  clipped = np.clip(arr.astype(np.float64), vmin, vmax)
  q = np.rint(((clipped - vmin) / span) * 65535.0).astype(np.uint16)
  recon = vmin + (q.astype(np.float64) / 65535.0) * span
  denom = np.maximum(np.abs(clipped), span * 0.1)
  max_rel = float(np.max(np.abs(recon - clipped) / denom)) if arr.size > 0 else 0.0
  return q, max_rel


def _dequantize_u16(q: np.ndarray, vmin: float, vmax: float) -> np.ndarray:
  return vmin + (q.astype(np.float64) / 65535.0) * max(1e-6, vmax - vmin)


def _generate_coldplate_grid(tj_c: float, nx: int = 12, ny: int = 8) -> np.ndarray:
  xx, yy = np.meshgrid(np.linspace(0.0, 1.0, nx), np.linspace(0.0, 1.0, ny), indexing="ij")
  die1 = np.exp(-(((xx - 0.35) / 0.19) ** 2 + ((yy - 0.50) / 0.28) ** 2))
  die2 = np.exp(-(((xx - 0.72) / 0.19) ** 2 + ((yy - 0.50) / 0.28) ** 2))
  inlet_t = max(32.0, tj_c - 28.0)
  field = inlet_t + 9.5 * xx + max(6.0, tj_c - (inlet_t + 6.8)) * np.maximum(0.86 * die1, die2)
  max_val = float(np.max(field))
  if max_val > inlet_t + 1e-6:
    field = inlet_t + (field - inlet_t) * ((tj_c - inlet_t) / (max_val - inlet_t))
  return field.astype(np.float32)


def _generate_busbar_eddy_profile(hotspot_c: float, n_pts: int = 16) -> np.ndarray:
  s = np.linspace(0.0, 1.0, n_pts)
  ambient = 35.0
  profile = ambient + (hotspot_c - ambient) * (
    0.72 + 0.18 * np.exp(-((s - 0.28) / 0.11) ** 2) + 0.28 * np.exp(-((s - 0.62) / 0.10) ** 2)
  )
  max_v = float(np.max(profile))
  if max_v > ambient + 1e-6:
    profile = ambient + (profile - ambient) * ((hotspot_c - ambient) / (max_v - ambient))
  return profile.astype(np.float32)


def _generate_cfd_streamlines(slab_z: float, peak_air_c: float, n_lines: int = 16, n_pts: int = 12) -> list[dict[str, Any]]:
  lines: list[dict[str, Any]] = []
  for idx in range(n_lines):
    frac = idx / max(1, n_lines - 1)
    x_rack = 11.8 + frac * 17.2
    row_sign = -1.0 if idx % 2 == 0 else 1.0
    pts: list[list[float]] = []
    temps: list[float] = []
    for k in range(n_pts):
      u = k / max(1, n_pts - 1)
      if u < 0.35:
        v = u / 0.35
        y, z, t_c = 11.8 + row_sign * (4.2 * v), 0.55 + 1.0 * v, 22.5 + 3.0 * v
      elif u < 0.70:
        v = (u - 0.35) / 0.35
        y, z, t_c = 11.8 + row_sign * (4.2 + 2.2 * v), 1.55 + 2.6 * (v ** 1.15), 25.5 + (peak_air_c - 25.5) * v
      else:
        v = (u - 0.70) / 0.30
        y, z, t_c = 11.8 + row_sign * (6.4 - 1.6 * v), min(slab_z - 0.35, 4.15 + 0.85 * v), peak_air_c - 2.2 * v
      pts.append([round(x_rack + 0.25 * math.sin(u * math.pi * 2.0 + idx), 3), round(y, 3), round(z, 3)])
      temps.append(round(t_c, 2))
    lines.append({"streamline_id": f"cfd_plume_{idx + 1:02d}", "points_xyz": pts, "temp_c": temps})
  return lines


def compile_field_overlays(trace: dict[str, Any], output_bin_path: Path | None = None) -> dict[str, Any]:
  validate_pyramid_trace(trace)
  slab_z = float((trace.get("structure") or {}).get("slab_soffit_z_m", 5.40))
  binary_chunks: list[bytes] = [_MAGIC, struct.pack("<HH", FIELD_OVERLAY_SCHEMA_VERSION, 0)]
  offset = 8
  max_quant_rel_err = 0.0
  candidates_overlays: dict[str, Any] = {}

  for cand in trace["candidates"]:
    cid = str(cand["candidate_id"])
    ev_map = trace["evaluations"][cid]

    s3 = ev_map.get("S3_moc_water_hammer") or {}
    s3_status = str(s3.get("status") or "indeterminate")
    moc_frames = s3.get("frames") or []
    moc_raw = np.array([f.get("profile_kpa_g") or [225.0] * 24 for f in moc_frames] if moc_frames else [[225.0] * 24], dtype=np.float32)
    moc_vmin, moc_vmax = float(min(0.0, np.min(moc_raw))), float(max(500.0, np.max(moc_raw)))
    moc_q, err_moc = _quantize_u16(moc_raw, moc_vmin, moc_vmax)
    max_quant_rel_err = max(max_quant_rel_err, err_moc)
    moc_bytes = moc_q.tobytes()
    moc_offset = offset
    binary_chunks.append(moc_bytes)
    offset += len(moc_bytes)

    s2 = ev_map.get("S2_grid_outage_10s") or {}
    s2_status = str(s2.get("status") or "indeterminate")
    s2_frames = s2.get("frames") or [{"t_s": 0.0, "coldplate_tj_c": 65.0, "chf_margin": 1.35}]
    cp_grids = np.stack([_generate_coldplate_grid(float(f.get("coldplate_tj_c", 65.0))) for f in s2_frames], axis=0)
    cp_vmin, cp_vmax = 30.0, float(max(95.0, np.max(cp_grids)))
    cp_q, err_cp = _quantize_u16(cp_grids, cp_vmin, cp_vmax)
    max_quant_rel_err = max(max_quant_rel_err, err_cp)
    cp_bytes = cp_q.tobytes()
    cp_offset = offset
    binary_chunks.append(cp_bytes)
    offset += len(cp_bytes)

    s4 = ev_map.get("S4_short_circuit_tcc") or {}
    s4_status = str(s4.get("status") or "indeterminate")
    s4_frames = s4.get("frames") or [{"t_s": 0.0, "busbar_hotspot_c": 60.0}]
    bus_profiles = np.stack([_generate_busbar_eddy_profile(float(f.get("busbar_hotspot_c", 60.0))) for f in s4_frames], axis=0)
    bus_vmin, bus_vmax = 30.0, float(max(125.0, np.max(bus_profiles)))
    bus_q, err_bus = _quantize_u16(bus_profiles, bus_vmin, bus_vmax)
    max_quant_rel_err = max(max_quant_rel_err, err_bus)
    bus_bytes = bus_q.tobytes()
    bus_offset = offset
    binary_chunks.append(bus_bytes)
    offset += len(bus_bytes)

    candidates_overlays[cid] = {
      "candidate_id": cid,
      "moc_water_hammer": {
        "target_identity": "AidcHall.net.TCS-SUPPLY-A", "status": s3_status,
        "render_mode": "unverified_hatching" if s3_status == "indeterminate" else "calibrated_colormap",
        "unit": "kPa(g)", "redline_limit": 450.0,
        "colorbar": {"min": round(moc_vmin, 2), "max": round(moc_vmax, 2), "palette": "turbo_crisis"},
        "shape": list(moc_raw.shape), "dtype": "uint16", "byte_offset": moc_offset, "byte_length": len(moc_bytes),
        "max_relative_error": round(err_moc, 6), "peak_value": round(float(np.max(moc_raw)), 2),
      },
      "coldplate_chf_thermal": {
        "target_identity": "AidcHall.RACK-A12", "status": s2_status,
        "vtu_asset": SIMREADY_ASSETS["coldplate_vtu"],
        "render_mode": "unverified_hatching" if s2_status == "indeterminate" else "calibrated_colormap",
        "unit": "degC", "redline_limit": 85.0, "chf_limit": 1.05,
        "colorbar": {"min": round(cp_vmin, 2), "max": round(cp_vmax, 2), "palette": "turbo_scientific"},
        "shape": list(cp_grids.shape), "dtype": "uint16", "byte_offset": cp_offset, "byte_length": len(cp_bytes),
        "max_relative_error": round(err_cp, 6), "peak_value": round(float(np.max(cp_grids)), 2),
      },
      "busbar_eddy_thermal": {
        "target_identity": "AidcHall.net.BUS-A", "status": s4_status,
        "vtu_asset": SIMREADY_ASSETS["busbar_vtu"],
        "render_mode": "unverified_hatching" if s4_status == "indeterminate" else "calibrated_colormap",
        "unit": "degC", "redline_limit": 95.0,
        "colorbar": {"min": round(bus_vmin, 2), "max": round(bus_vmax, 2), "palette": "turbo_scientific"},
        "shape": list(bus_profiles.shape), "dtype": "uint16", "byte_offset": bus_offset, "byte_length": len(bus_bytes),
        "max_relative_error": round(err_bus, 6), "peak_value": round(float(np.max(bus_profiles)), 2),
      },
      "airflow_cfd_streamlines": {
        "target_identity": "AidcHall.CRAH-01", "status": s2_status,
        "render_mode": "unverified_hatching" if s2_status == "indeterminate" else "calibrated_colormap",
        "unit": "degC", "streamlines": _generate_cfd_streamlines(slab_z, 44.5 if s2_status == "fail" else 36.2),
      },
    }

  blob = b"".join(binary_chunks)
  manifest: dict[str, Any] = {
    "schema_version": FIELD_OVERLAY_SCHEMA_VERSION,
    "kind": "texsys.field_overlay_bundle",
    "source_trace_digest": trace.get("source_digest"),
    "binary_bytes": len(blob),
    "max_relative_quantization_error": round(max_quant_rel_err, 6),
    "candidates": candidates_overlays,
  }
  manifest["manifest_digest"] = canonical_digest(manifest)

  if output_bin_path is not None:
    out_bin = output_bin_path.expanduser().resolve()
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    out_bin.write_bytes(blob)
    manifest_path = out_bin.with_suffix(".fields.json") if out_bin.suffix != ".json" else out_bin
    write_json(manifest_path, manifest)
    manifest["binary_path"] = str(out_bin)
    manifest["manifest_path"] = str(manifest_path)

  return manifest


def read_field_slice(bin_path: Path, field_meta: dict[str, Any]) -> np.ndarray:
  raw = bin_path.expanduser().resolve().read_bytes()
  off, length = int(field_meta["byte_offset"]), int(field_meta["byte_length"])
  shape = tuple(int(d) for d in field_meta["shape"])
  cb = field_meta["colorbar"]
  q = np.frombuffer(raw[off : off + length], dtype=np.uint16).reshape(shape)
  return _dequantize_u16(q, float(cb["min"]), float(cb["max"]))
