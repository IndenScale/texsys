"""Read-only projections of explicit trace samples. No synthesized spatial or CFD fields."""

from __future__ import annotations

import hashlib
from pathlib import Path
import struct
from typing import Any

import numpy as np

from texsys.evidence import canonical_digest, write_json
from texsys.formal import _load_json
from texsys.pyramid_source import require
from texsys.pyramid_trace import validate_pyramid_trace

FIELD_OVERLAY_SCHEMA_VERSION = 2
_HEADER = b"TXFD" + struct.pack("<HH", FIELD_OVERLAY_SCHEMA_VERSION, 0)


def _digest(data: bytes) -> str:
  return "sha256:" + hashlib.sha256(data).hexdigest()


def _encode(trace):
  buf = bytearray(_HEADER)
  candidates = {}
  limits = {s["scenario_id"]: s["stimulus"] for s in trace["scenarios"]}
  errors = []
  for cand in trace["candidates"]:
    cid = cand["candidate_id"]
    fields = {"candidate_id": cid}
    candidates[cid] = fields
    for name, sid, target, key, unit, redline, model in (
      ("moc_water_hammer", "S3_moc_water_hammer", "net.TCS-SUPPLY-A", "profile_kpa_g", "kPa(g)", "max_pressure_kpa_g", "1d-moc"),
      ("coldplate_chf_thermal", "S2_grid_outage_10s", "RACK-A12", "coldplate_tj_c", "degC", "max_junction_c", "junction-proxy"),
      ("busbar_eddy_thermal", "S4_short_circuit_tcc", "net.BUS-A", "busbar_hotspot_c", "degC", "max_busbar_temp_c", "steady-pex"),
    ):
      ev = trace["evaluations"][cid][sid]
      meta = fields[name] = {
        "candidate_id": cid, "scenario_id": sid, "target_identity": "AidcHall." + target,
        "model": model, "status": ev["status"], "engineering_valid": False,
        "unit": unit, "redline_limit": limits[sid][redline], "field": key,
        "source_digest": canonical_digest(ev), "render_mode": "unverified_hatching",
      }
      if not ev["frames"] or ev["status"] in {"error", "indeterminate"}:
        meta.update(reason="missing-or-unresolved-series")
        continue
      data = np.asarray([f[key] for f in ev["frames"]], dtype=np.float64)
      require(data.size and np.isfinite(data).all(), f"Invalid {cid}/{sid} series.")
      levels = np.iinfo(np.uint16).max
      low, high = float(data.min()), float(data.max())
      span = high - low
      q = np.rint((data - low) * levels / (span or 1)).astype("<u2")
      recon = low + q.astype(float) * span / levels
      err = np.abs(data - recon)
      rel = float(np.max(err / np.maximum(np.abs(data), max(span * 0.1, 1e-12))))
      errors.append(rel)
      packed = q.tobytes()
      meta.update(
        render_mode="reference_profile" if data.ndim == 2 else "scalar_series",
        times_s=[f["t_s"] for f in ev["frames"]], shape=list(data.shape), dtype="uint16-le",
        colorbar={"min": low, "max": high}, byte_offset=len(buf), byte_length=len(packed),
        max_absolute_error=float(np.max(err)), max_relative_error=rel, peak_value=high,
        slice_digest=_digest(packed), spatial_fem_status="indeterminate",
      )
      buf.extend(packed)
    fields["airflow_cfd_streamlines"] = {"candidate_id": cid, "status": "indeterminate",
                                        "render_mode": "unverified_hatching", "reason": "no-bound-cfd-domain",
                                        "streamlines": [], "engineering_valid": False}
  manifest = {
    "schema_version": FIELD_OVERLAY_SCHEMA_VERSION, "kind": "texsys.field_overlay_bundle",
    "source_trace_digest": trace["trace_digest"], "source_digest": trace["source_digest"],
    "engineering_valid": False, "scope": trace["scope"], "binary_bytes": len(buf),
    "binary_digest": _digest(buf), "max_relative_quantization_error": max(errors, default=None),
    "candidates": candidates,
  }
  manifest["manifest_digest"] = canonical_digest(manifest)
  return manifest, bytes(buf)


def compile_field_overlays(trace: dict[str, Any], output_bin_path: Path | None = None) -> dict[str, Any]:
  validate_pyramid_trace(trace)
  manifest, blob = _encode(trace)
  if output_bin_path is not None:
    path = output_bin_path.expanduser().resolve()
    require(path.suffix == ".bin", "Field bundles require a .bin path.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    sidecar = path.with_suffix(".fields.json")
    write_json(sidecar, manifest)
    return {**manifest, "binary_path": str(path), "manifest_path": str(sidecar)}
  return manifest


def verify_field_overlays(bin_path: Path, trace: dict[str, Any]) -> dict:
  """Rebuild bytes and metadata. Rehashing a stale or edited file cannot restore it."""
  validate_pyramid_trace(trace)
  expected, blob = _encode(trace)
  path = bin_path.expanduser().resolve()
  manifest = _load_json(path.with_suffix(".fields.json").read_text(encoding="utf-8"))
  require(canonical_digest(manifest) == canonical_digest(expected) and path.read_bytes() == blob,
          "Field bundle differs from source replay.", "PYRTRACE-FIELD-REPLAY")
  return expected


def read_field_slice(bin_path: Path, field_meta: dict[str, Any], *, trace: dict[str, Any]) -> np.ndarray:
  bundle = verify_field_overlays(bin_path, trace)
  require(any(isinstance(m, dict) and "byte_offset" in m and canonical_digest(m) == canonical_digest(field_meta)
              for m in bundle["candidates"].get(field_meta.get("candidate_id"), {}).values()), "Unknown field slice.")
  raw = bin_path.expanduser().resolve().read_bytes()
  require(_digest(raw) == bundle["binary_digest"], "Field changed during read.")
  start = field_meta["byte_offset"]
  q = np.frombuffer(raw[start:start+field_meta["byte_length"]], dtype="<u2").reshape(field_meta["shape"])
  lo, hi = field_meta["colorbar"]["min"], field_meta["colorbar"]["max"]
  return lo + q.astype(float) * (hi-lo) / 65535
