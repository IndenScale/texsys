"""Deterministic EEO-RC (Scale-Up / Scale-Out / Scale-Across) interconnect verifier."""

from __future__ import annotations

import math
from typing import Any

from texsys.derivation import audit_self_reported_fields
from texsys.evidence import canonical_digest

from .netlist import _text

C_KM_PER_US = 0.299792458
DEFAULT_QUARTZ_GROUP_INDEX = 1.4682
COPPER_MEDIA_TYPES = ("dac", "acc", "aec", "backplane")


def _number(value: Any, name: str, *, positive: bool = False, signed: bool = False) -> float | None:
  if value is None:
    return None
  if type(value) not in (int, float) or not math.isfinite(value):
    raise ValueError(f"Invalid numeric field {name}: {value!r}.")
  if positive and value <= 0:
    raise ValueError(f"{name} must be positive.")
  if not signed and value < 0:
    raise ValueError(f"{name} must be non-negative.")
  return float(value)


def _int_value(value: Any, name: str, *, positive: bool = False) -> int | None:
  if value is None:
    return None
  if type(value) is not int:
    raise ValueError(f"Invalid integer field {name}: {value!r}.")
  if positive and value <= 0:
    raise ValueError(f"{name} must be positive.")
  if value < 0:
    raise ValueError(f"{name} must be non-negative.")
  return value


def _validate_header(doc: Any, kind: str) -> tuple[str, str]:
  if not isinstance(doc, dict) or doc.get("schema_version") != 1 or doc.get("kind") != kind:
    raise ValueError(f"Expected schema_version=1 kind={kind!r}.")
  if doc.get("domain") != "eeo":
    raise ValueError(f"{kind} requires domain='eeo'.")
  return _text(doc.get("frame")), _text(doc.get("baseline"))


def _add_violation(
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]] | None,
  rule: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  entry = {"rule": rule, "domain": "EEO-RC", "target": target, "message": message, **extra}
  violations.append(entry)
  if link_violations is not None:
    link_violations.append(entry)


def _add_unresolved(
  unresolved: list[dict[str, Any]],
  link_unresolved: list[dict[str, Any]] | None,
  reason: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  entry = {"reason": reason, "target": target, "message": message, **extra}
  unresolved.append(entry)
  if link_unresolved is not None:
    link_unresolved.append(entry)


def _lookup_copper_profile(catalog: dict[str, Any], link: dict[str, Any]) -> dict[str, Any] | None:
  profiles = catalog.get("copper_profiles", [])
  media = str(link.get("media_type", ""))
  rate = link.get("lane_rate_gbps")
  awg = link.get("awg")
  for prof in profiles:
    if (
      prof.get("media_type") == media
      and prof.get("lane_rate_gbps") == rate
      and prof.get("awg") == awg
    ):
      return prof
  return None


def _check_endpoint(
  link_id: str,
  side: str,
  endpoint: dict[str, Any],
  ports: dict[str, dict[str, Any]],
  transceivers: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_unresolved: list[dict[str, Any]],
  trc_power_w: dict[str, float],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
  port_id = endpoint.get("port_id")
  port_spec = ports.get(port_id) if isinstance(port_id, str) else None
  if port_spec is None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-port-spec", link_id,
      f"{link_id}.{side}: missing host port spec {port_id!r}.", side=side, port_id=port_id,
    )
    return None, None

  tx_model_id = endpoint.get("transceiver_id")
  tx_spec = transceivers.get(tx_model_id) if isinstance(tx_model_id, str) else None
  if tx_model_id is not None and tx_spec is None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-transceiver-spec", link_id,
      f"{link_id}.{side}: missing transceiver model {tx_model_id!r} in catalog.",
      side=side, transceiver_id=tx_model_id,
    )
    return port_spec, None

  if tx_spec is not None:
    cage = tx_spec.get("form_factor")
    allowed = port_spec.get("allowed_cages", [])
    if cage and allowed and cage not in allowed:
      _add_violation(
        violations, link_violations, "EEO-CAGE-MISMATCH", link_id,
        f"{link_id}.{side}: transceiver form_factor {cage!r} not in allowed_cages {allowed}.",
        side=side, form_factor=cage, allowed_cages=allowed,
      )
    power_w = _number(tx_spec.get("power_w"), f"{tx_model_id}.power_w")
    max_power_w = _number(port_spec.get("max_port_power_w"), f"{port_id}.max_port_power_w")
    if power_w is not None and max_power_w is not None and power_w > max_power_w + 1e-9:
      _add_violation(
        violations, link_violations, "EEO-PORT-POWER-CAP", link_id,
        f"{link_id}.{side}: transceiver power {power_w:.2f}W > port cap {max_power_w:.2f}W.",
        side=side, power_w=power_w, max_port_power_w=max_power_w,
      )
    device_id = endpoint.get("device_id") or port_spec.get("device_id")
    if isinstance(device_id, str) and device_id and power_w is not None:
      trc_power_w[device_id] = round(trc_power_w.get(device_id, 0.0) + power_w, 4)

  return port_spec, tx_spec


def _record_pathway_bundle(
  link: dict[str, Any],
  od_mm: float | None,
  min_bend_radius_m: float | None,
  grc_bundles: dict[str, dict[str, Any]],
) -> None:
  tray_ids = link.get("tray_ids") or []
  if not tray_ids or od_mm is None:
    return
  area_mm2 = math.pi * (od_mm * 0.5) ** 2
  for tray_id in tray_ids:
    bucket = grc_bundles.setdefault(
      tray_id,
      {"cable_count": 0, "total_area_mm2": 0.0, "min_bend_radius_m": 0.0},
    )
    bucket["cable_count"] += 1
    bucket["total_area_mm2"] = round(bucket["total_area_mm2"] + area_mm2, 4)
    if min_bend_radius_m is not None:
      bucket["min_bend_radius_m"] = max(bucket["min_bend_radius_m"], min_bend_radius_m)


def _evaluate_scale_up(
  link: dict[str, Any],
  catalog: dict[str, Any],
  src_ep: dict[str, Any],
  dst_ep: dict[str, Any],
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_unresolved: list[dict[str, Any]],
  trc_power_w: dict[str, float],
  grc_bundles: dict[str, dict[str, Any]],
  skew_groups: dict[str, list[tuple[str, float]]],
) -> dict[str, Any]:
  link_id = link["id"]
  media = str(link.get("media_type", ""))
  if media not in COPPER_MEDIA_TYPES:
    _add_unresolved(
      unresolved, link_unresolved, "unsupported-scaleup-media", link_id,
      f"{link_id}: unsupported scale-up media_type {media!r}.",
    )
    return {"effective_length_m": None}

  routed_m = _number(link.get("routed_length_m"), f"{link_id}.routed_length_m")
  loop_m = _number(link.get("service_loop_m"), f"{link_id}.service_loop_m")
  if routed_m is None or loop_m is None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-copper-length", link_id,
      f"{link_id}: routed_length_m and service_loop_m are required without defaulting.",
    )
    return {"effective_length_m": None}

  effective_m = round(routed_m + 2.0 * loop_m, 6)
  profile = _lookup_copper_profile(catalog, link)
  if profile is None:
    _add_unresolved(
      unresolved, link_unresolved, "uncalibrated-copper-profile", link_id,
      f"{link_id}: uncalibrated profile media={media!r}, lane_rate_gbps={link.get('lane_rate_gbps')!r}, awg={link.get('awg')!r}.",
    )
    return {"effective_length_m": effective_m}

  max_reach_m = _number(profile.get("max_reach_m"), "profile.max_reach_m", positive=True)
  il_db_per_m = _number(profile.get("il_db_per_m"), "profile.il_db_per_m")
  conn_il_db = _number(profile.get("connector_il_db", 0.0), "profile.connector_il_db") or 0.0
  max_il_db = _number(profile.get("max_channel_il_db"), "profile.max_channel_il_db", positive=True)
  end_power_w = _number(profile.get("end_power_w", 0.0), "profile.end_power_w") or 0.0
  od_mm = _number(profile.get("outer_diameter_mm"), "profile.outer_diameter_mm")
  min_bend_m = _number(profile.get("min_bend_radius_m"), "profile.min_bend_radius_m")
  base_lat_ns = _number(profile.get("latency_ns", 0.0), "profile.latency_ns") or 0.0
  prop_ns_per_m = _number(profile.get("prop_ns_per_m", 5.0), "profile.prop_ns_per_m") or 5.0

  if max_reach_m is not None and effective_m > max_reach_m + 1e-9:
    _add_violation(
      violations, link_violations, "EEO-COPPER-REACH-CLIFF", link_id,
      f"{link_id}: effective length {effective_m:.3f}m > max reach {max_reach_m:.3f}m for {media}.",
      effective_length_m=effective_m, max_reach_m=max_reach_m,
    )

  channel_il_db = None
  if il_db_per_m is not None and max_il_db is not None:
    channel_il_db = round(effective_m * il_db_per_m + conn_il_db, 4)
    if channel_il_db > max_il_db + 1e-9:
      _add_violation(
        violations, link_violations, "EEO-SERDES-IL-BUDGET", link_id,
        f"{link_id}: channel IL {channel_il_db:.2f}dB > SerDes budget {max_il_db:.2f}dB.",
        channel_il_db=channel_il_db, max_channel_il_db=max_il_db,
      )

  if end_power_w > 0:
    for ep in (src_ep, dst_ep):
      dev = ep.get("device_id")
      if isinstance(dev, str) and dev:
        trc_power_w[dev] = round(trc_power_w.get(dev, 0.0) + end_power_w, 4)

  _record_pathway_bundle(link, od_mm, min_bend_m, grc_bundles)
  total_delay_ns = round(base_lat_ns + effective_m * prop_ns_per_m, 4)
  skew_group = link.get("skew_group")
  if isinstance(skew_group, str) and skew_group:
    skew_groups.setdefault(skew_group, []).append((link_id, total_delay_ns))

  return {
    "effective_length_m": effective_m,
    "channel_il_db": channel_il_db,
    "total_delay_ns": total_delay_ns,
  }


def _evaluate_optical_segments(
  link: dict[str, Any],
  src_tx: dict[str, Any] | None,
  dst_tx: dict[str, Any] | None,
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_unresolved: list[dict[str, Any]],
  grc_bundles: dict[str, dict[str, Any]],
) -> dict[str, Any]:
  link_id = link["id"]
  segments = link.get("segments")
  if not isinstance(segments, list) or not segments:
    _add_unresolved(
      unresolved, link_unresolved, "missing-optical-segments", link_id,
      f"{link_id}: optical link requires non-empty physical segments.",
    )
    return {}

  req_media = None
  if src_tx and dst_tx and src_tx.get("fiber_media") != dst_tx.get("fiber_media"):
    _add_violation(
      violations, link_violations, "EEO-FIBER-MEDIA-MISMATCH", link_id,
      f"{link_id}: endpoint transceiver media mismatch ({src_tx.get('fiber_media')} vs {dst_tx.get('fiber_media')}).",
    )
  if src_tx:
    req_media = src_tx.get("fiber_media")
  elif dst_tx:
    req_media = dst_tx.get("fiber_media")

  total_length_km = 0.0
  total_fiber_db = 0.0
  total_conn_db = 0.0
  total_splice_db = 0.0
  total_ocs_db = 0.0
  ocs_reconfig_max_ms = 0.0
  has_ocs = False
  polarity_flips = 0
  prev_polish = src_tx.get("polish") if src_tx else None
  span_osnrs: list[float] = []
  cd_comp_ps_nm = 0.0
  extra_pmd_sq = 0.0
  roadm_delay_us = 0.0

  for idx, seg in enumerate(segments):
    seg_kind = seg.get("kind", "fiber")
    seg_media = seg.get("fiber_media")
    if req_media and seg_media and seg_media != req_media:
      _add_violation(
        violations, link_violations, "EEO-FIBER-MEDIA-MISMATCH", link_id,
        f"{link_id}.segments[{idx}]: segment media {seg_media!r} mismatches transceiver requirement {req_media!r}.",
        segment_index=idx, expected_media=req_media, actual_media=seg_media,
      )

    seg_polish_in = seg.get("polish_in", seg.get("polish"))
    seg_polish_out = seg.get("polish_out", seg.get("polish"))
    if prev_polish and seg_polish_in and prev_polish != seg_polish_in:
      _add_violation(
        violations, link_violations, "EEO-CONNECTOR-POLISH-MISMATCH", link_id,
        f"{link_id}.segments[{idx}]: connector polish mismatch ({prev_polish} mated to {seg_polish_in}).",
        segment_index=idx, left_polish=prev_polish, right_polish=seg_polish_in,
      )
    if seg_polish_out:
      prev_polish = seg_polish_out

    if bool(seg.get("polarity_flip", False)):
      polarity_flips += 1

    length_m = _number(seg.get("length_m", 0.0), f"{link_id}.segments[{idx}].length_m") or 0.0
    length_km = length_m / 1000.0
    total_length_km += length_km
    atten = _number(seg.get("attenuation_db_per_km", 0.0), f"{link_id}.segments[{idx}].attenuation_db_per_km") or 0.0
    total_fiber_db += length_km * atten
    conn_loss = _number(seg.get("connector_loss_db", 0.0), f"{link_id}.segments[{idx}].connector_loss_db") or 0.0
    splice_loss = _number(seg.get("splice_loss_db", 0.0), f"{link_id}.segments[{idx}].splice_loss_db") or 0.0
    total_conn_db += conn_loss
    total_splice_db += splice_loss

    if seg_kind == "ocs":
      has_ocs = True
      ocs_il = _number(seg.get("insertion_loss_db"), f"{link_id}.segments[{idx}].insertion_loss_db")
      if ocs_il is None:
        _add_unresolved(
          unresolved, link_unresolved, "missing-ocs-loss", link_id,
          f"{link_id}.segments[{idx}]: OCS segment missing insertion_loss_db.",
        )
      else:
        total_ocs_db += ocs_il
      reconfig_ms = _number(seg.get("reconfig_ms"), f"{link_id}.segments[{idx}].reconfig_ms")
      if reconfig_ms is not None:
        ocs_reconfig_max_ms = max(ocs_reconfig_max_ms, reconfig_ms)

    if seg.get("span_osnr_db") is not None:
      span_osnrs.append(float(_number(seg["span_osnr_db"], f"{link_id}.segments[{idx}].span_osnr_db")))
    cd_comp_ps_nm += _number(seg.get("cd_compensation_ps_nm", 0.0), "cd_compensation_ps_nm", signed=True) or 0.0
    extra_pmd = _number(seg.get("pmd_ps", 0.0), "pmd_ps") or 0.0
    extra_pmd_sq += extra_pmd ** 2
    roadm_delay_us += _number(seg.get("processing_delay_us", 0.0), "processing_delay_us") or 0.0

    seg_od = _number(seg.get("outer_diameter_mm"), "outer_diameter_mm")
    seg_bend = _number(seg.get("min_bend_radius_m"), "min_bend_radius_m")
    if seg.get("tray_ids") and seg_od is not None:
      _record_pathway_bundle(
        {"tray_ids": seg["tray_ids"]},
        seg_od,
        seg_bend,
        grc_bundles,
      )

  if prev_polish and dst_tx and dst_tx.get("polish") and prev_polish != dst_tx.get("polish"):
    _add_violation(
      violations, link_violations, "EEO-CONNECTOR-POLISH-MISMATCH", link_id,
      f"{link_id}: far-end polish mismatch ({prev_polish} mated to {dst_tx.get('polish')}).",
      left_polish=prev_polish, right_polish=dst_tx.get("polish"),
    )

  if bool(link.get("check_polarity", False)) and (polarity_flips % 2 == 0):
    _add_violation(
      violations, link_violations, "EEO-OPTICAL-POLARITY-REVERSED", link_id,
      f"{link_id}: end-to-end polarity inversion count {polarity_flips} is even (Tx maps to Tx).",
      polarity_flips=polarity_flips,
    )

  max_reconfig_ms = _number(link.get("max_reconfig_ms"), f"{link_id}.max_reconfig_ms")
  if has_ocs and max_reconfig_ms is not None and ocs_reconfig_max_ms > max_reconfig_ms + 1e-9:
    _add_violation(
      violations, link_violations, "EEO-OCS-RECONFIG-SLOW", link_id,
      f"{link_id}: OCS reconfig time {ocs_reconfig_max_ms:.2f}ms > limit {max_reconfig_ms:.2f}ms.",
      reconfig_ms=ocs_reconfig_max_ms, max_reconfig_ms=max_reconfig_ms,
    )

  aging_db = _number(link.get("aging_margin_db", 0.0), f"{link_id}.aging_margin_db") or 0.0
  total_loss_db = round(total_fiber_db + total_conn_db + total_splice_db + total_ocs_db + aging_db, 4)
  min_passive_loss_db = round(total_fiber_db + total_conn_db + total_splice_db + total_ocs_db, 4)

  rx_min_dbm = None
  rx_max_dbm = None
  if src_tx and dst_tx:
    tx_min = _number(src_tx.get("tx_min_dbm"), "tx_min_dbm", signed=True)
    tx_max = _number(src_tx.get("tx_max_dbm"), "tx_max_dbm", signed=True)
    rx_sens = _number(dst_tx.get("rx_sensitivity_dbm"), "rx_sensitivity_dbm", signed=True)
    rx_ovl = _number(dst_tx.get("rx_overload_dbm"), "rx_overload_dbm", signed=True)
    min_margin = _number(dst_tx.get("min_rx_margin_db", 0.0), "min_rx_margin_db") or 0.0
    ovl_guard = _number(dst_tx.get("overload_guard_db", 0.0), "overload_guard_db") or 0.0

    if tx_min is not None and rx_sens is not None:
      rx_min_dbm = round(tx_min - total_loss_db, 4)
      if rx_min_dbm < rx_sens + min_margin - 1e-9:
        _add_violation(
          violations, link_violations, "EEO-OPTICAL-MARGIN-LOW", link_id,
          f"{link_id}: Rx min {rx_min_dbm:.2f}dBm < sensitivity+margin {rx_sens + min_margin:.2f}dBm (loss={total_loss_db:.2f}dB).",
          rx_min_dbm=rx_min_dbm, required_dbm=round(rx_sens + min_margin, 4), total_loss_db=total_loss_db,
        )
    if tx_max is not None and rx_ovl is not None:
      rx_max_dbm = round(tx_max - min_passive_loss_db, 4)
      if rx_max_dbm > rx_ovl - ovl_guard + 1e-9:
        _add_violation(
          violations, link_violations, "EEO-OPTICAL-RX-OVERLOAD", link_id,
          f"{link_id}: Rx max {rx_max_dbm:.2f}dBm > overload limit {rx_ovl - ovl_guard:.2f}dBm.",
          rx_max_dbm=rx_max_dbm, overload_limit_dbm=round(rx_ovl - ovl_guard, 4),
        )

  return {
    "total_length_km": round(total_length_km, 6),
    "total_loss_db": total_loss_db,
    "rx_min_dbm": rx_min_dbm,
    "rx_max_dbm": rx_max_dbm,
    "polarity_flips": polarity_flips,
    "span_osnrs": span_osnrs,
    "cd_comp_ps_nm": cd_comp_ps_nm,
    "extra_pmd_sq": extra_pmd_sq,
    "roadm_delay_us": roadm_delay_us,
  }


def _check_scale_out_lpo(
  link: dict[str, Any],
  src_ep: dict[str, Any],
  dst_ep: dict[str, Any],
  src_port: dict[str, Any] | None,
  dst_port: dict[str, Any] | None,
  src_tx: dict[str, Any] | None,
  dst_tx: dict[str, Any] | None,
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]],
) -> None:
  link_id = link["id"]
  for side, ep, port, tx in (("src", src_ep, src_port, src_tx), ("dst", dst_ep, dst_port, dst_tx)):
    if not tx or tx.get("dsp_mode") != "lpo" or not port:
      continue
    if not bool(port.get("lpo_capable", False)):
      _add_violation(
        violations, link_violations, "EEO-LPO-HOST-INCOMPATIBLE", link_id,
        f"{link_id}.{side}: LPO module requires host port lpo_capable=true.",
        side=side, port_id=ep.get("port_id"),
      )
      continue
    host_il = _number(port.get("host_pcb_il_db"), f"{ep.get('port_id')}.host_pcb_il_db")
    max_host_il = _number(tx.get("max_lpo_host_il_db"), "max_lpo_host_il_db")
    if host_il is not None and max_host_il is not None and host_il > max_host_il + 1e-9:
      _add_violation(
        violations, link_violations, "EEO-LPO-HOST-INCOMPATIBLE", link_id,
        f"{link_id}.{side}: LPO host PCB IL {host_il:.2f}dB > max {max_host_il:.2f}dB.",
        side=side, host_pcb_il_db=host_il, max_lpo_host_il_db=max_host_il,
      )


def _evaluate_scale_across(
  link: dict[str, Any],
  src_tx: dict[str, Any] | None,
  dst_tx: dict[str, Any] | None,
  optical_info: dict[str, Any],
  violations: list[dict[str, Any]],
  link_violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_unresolved: list[dict[str, Any]],
  dwdm_allocs: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
  link_id = link["id"]
  length_km = float(optical_info.get("total_length_km", 0.0))

  # 1. DWDM channel registration
  fiber_id = link.get("shared_fiber_id")
  freq_thz = _number(link.get("channel_freq_thz"), f"{link_id}.channel_freq_thz", positive=True)
  slot_ghz = _number(link.get("slot_width_ghz"), f"{link_id}.slot_width_ghz", positive=True)
  if isinstance(fiber_id, str) and fiber_id and freq_thz is not None and slot_ghz is not None:
    dwdm_allocs.setdefault(fiber_id, []).append(
      {"link_id": link_id, "freq_thz": freq_thz, "slot_ghz": slot_ghz}
    )

  # 2. Chromatic dispersion & PMD (bind receiver tolerance to receiving transceiver)
  cd_raw = _number(link.get("cd_ps_nm_km"), f"{link_id}.cd_ps_nm_km")
  cd_coef = 17.0 if cd_raw is None else cd_raw
  residual_cd = abs(length_km * cd_coef - float(optical_info.get("cd_comp_ps_nm", 0.0)))
  rx_cd_tol = _number(dst_tx.get("max_cd_tolerance_ps_nm") if dst_tx else link.get("max_cd_tolerance_ps_nm"), "max_cd_tolerance_ps_nm")
  if rx_cd_tol is None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-receiver-cd-limit", link_id,
      f"{link_id}: missing receiver max_cd_tolerance_ps_nm.",
    )
  elif residual_cd > rx_cd_tol + 1e-9:
    _add_violation(
      violations, link_violations, "EEO-CD-EXCEEDED", link_id,
      f"{link_id}: residual CD {residual_cd:.1f}ps/nm > Rx limit {rx_cd_tol:.1f}ps/nm.",
      residual_cd_ps_nm=round(residual_cd, 2), max_cd_tolerance_ps_nm=rx_cd_tol,
    )
  if bool(link.get("bidirectional", False)) and src_tx:
    rev_cd_tol = _number(src_tx.get("max_cd_tolerance_ps_nm"), "src.max_cd_tolerance_ps_nm")
    if rev_cd_tol is None:
      _add_unresolved(
        unresolved, link_unresolved, "missing-receiver-cd-limit", link_id,
        f"{link_id} (reverse): missing src receiver max_cd_tolerance_ps_nm.",
      )
    elif residual_cd > rev_cd_tol + 1e-9:
      _add_violation(
        violations, link_violations, "EEO-CD-EXCEEDED", link_id,
        f"{link_id} (reverse): residual CD {residual_cd:.1f}ps/nm > src Rx limit {rev_cd_tol:.1f}ps/nm.",
        residual_cd_ps_nm=round(residual_cd, 2), max_cd_tolerance_ps_nm=rev_cd_tol,
      )

  pmd_raw = _number(link.get("pmd_ps_sqrt_km"), f"{link_id}.pmd_ps_sqrt_km")
  pmd_coef = 0.1 if pmd_raw is None else pmd_raw
  total_pmd = math.sqrt((pmd_coef ** 2) * length_km + float(optical_info.get("extra_pmd_sq", 0.0)))
  rx_pmd_tol = _number(dst_tx.get("max_pmd_ps") if dst_tx else link.get("max_pmd_ps"), "max_pmd_ps")
  if rx_pmd_tol is None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-receiver-pmd-limit", link_id,
      f"{link_id}: missing receiver max_pmd_ps.",
    )
  elif total_pmd > rx_pmd_tol + 1e-9:
    _add_violation(
      violations, link_violations, "EEO-PMD-EXCEEDED", link_id,
      f"{link_id}: total PMD {total_pmd:.2f}ps > Rx limit {rx_pmd_tol:.2f}ps.",
      total_pmd_ps=round(total_pmd, 3), max_pmd_ps=rx_pmd_tol,
    )
  if bool(link.get("bidirectional", False)) and src_tx:
    rev_pmd_tol = _number(src_tx.get("max_pmd_ps"), "src.max_pmd_ps")
    if rev_pmd_tol is None:
      _add_unresolved(
        unresolved, link_unresolved, "missing-receiver-pmd-limit", link_id,
        f"{link_id} (reverse): missing src receiver max_pmd_ps.",
      )
    elif total_pmd > rev_pmd_tol + 1e-9:
      _add_violation(
        violations, link_violations, "EEO-PMD-EXCEEDED", link_id,
        f"{link_id} (reverse): total PMD {total_pmd:.2f}ps > src Rx limit {rev_pmd_tol:.2f}ps.",
        total_pmd_ps=round(total_pmd, 3), max_pmd_ps=rev_pmd_tol,
      )

  # 3. Cascaded EDFA OSNR
  span_osnrs = optical_info.get("span_osnrs") or []
  osnr_db = None
  min_osnr = _number(dst_tx.get("min_osnr_db") if dst_tx else link.get("min_osnr_db"), "min_osnr_db")
  if span_osnrs:
    inv_sum = sum(10.0 ** (-val / 10.0) for val in span_osnrs)
    osnr_db = round(-10.0 * math.log10(inv_sum), 3)
  elif link.get("osnr_db") is not None:
    osnr_db = _number(link.get("osnr_db"), f"{link_id}.osnr_db")
  elif min_osnr is not None:
    _add_unresolved(
      unresolved, link_unresolved, "missing-osnr-budget", link_id,
      f"{link_id}: requires span_osnr_db segments or osnr_db when min_osnr_db is set.",
    )
  if osnr_db is not None and min_osnr is not None and osnr_db < min_osnr - 1e-9:
    _add_violation(
      violations, link_violations, "EEO-OSNR-LOW", link_id,
      f"{link_id}: cascaded OSNR {osnr_db:.2f}dB < required {min_osnr:.2f}dB.",
      osnr_db=osnr_db, min_osnr_db=min_osnr,
    )

  # 4. Speed-of-light propagation + DSP/oFEC RTT
  group_n = _number(link.get("group_index", DEFAULT_QUARTZ_GROUP_INDEX), "group_index", positive=True) or DEFAULT_QUARTZ_GROUP_INDEX
  fiber_one_way_us = length_km * group_n / C_KM_PER_US
  src_dsp_us = _number(src_tx.get("dsp_latency_us", 0.0) if src_tx else 0.0, "src.dsp_latency_us") or 0.0
  dst_dsp_us = _number(dst_tx.get("dsp_latency_us", 0.0) if dst_tx else 0.0, "dst.dsp_latency_us") or 0.0
  one_way_us = fiber_one_way_us + src_dsp_us + dst_dsp_us + float(optical_info.get("roadm_delay_us", 0.0))
  rtt_us = round(2.0 * one_way_us, 3)
  max_rtt_us = _number(link.get("max_rtt_us"), f"{link_id}.max_rtt_us")
  if max_rtt_us is not None and rtt_us > max_rtt_us + 1e-9:
    _add_violation(
      violations, link_violations, "EEO-LATENCY-RTT-EXCEEDED", link_id,
      f"{link_id}: RTT {rtt_us:.2f}us > distributed training window {max_rtt_us:.2f}us.",
      rtt_us=rtt_us, max_rtt_us=max_rtt_us,
    )

  return {
    "residual_cd_ps_nm": round(residual_cd, 2),
    "total_pmd_ps": round(total_pmd, 3),
    "osnr_db": osnr_db,
    "rtt_us": rtt_us,
  }


def _evaluate_cpo_link(
  link: dict[str, Any],
  src_ep: dict[str, Any],
  dst_ep: dict[str, Any],
  src_tx: dict[str, Any] | None,
  dst_tx: dict[str, Any] | None,
  violations: list[dict[str, Any]],
  link_v: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_u: list[dict[str, Any]],
  trc_power_w: dict[str, float],
  grc_bundles: dict[str, dict[str, Any]],
  seen_cpo_engines: set[str],
  seen_els_sources: set[str],
  els_failure_groups: dict[str, set[str]],
) -> dict[str, Any]:
  link_id = link["id"]
  cpo = link.get("cpo_engine") or {}
  host_il = _number(cpo.get("host_electrical_il_db"), f"{link_id}.cpo_engine.host_electrical_il_db")
  max_host_il = _number(cpo.get("max_host_electrical_il_db"), f"{link_id}.cpo_engine.max_host_electrical_il_db", positive=True)
  if host_il is not None and max_host_il is not None and host_il > max_host_il + 1e-9:
    _add_violation(
      violations, link_v, "EEO-SERDES-IL-BUDGET", link_id,
      f"{link_id}: CPO host electrical trace IL {host_il:.2f}dB > limit {max_host_il:.2f}dB.",
      host_electrical_il_db=host_il, max_host_electrical_il_db=max_host_il,
    )

  # Deduplicate physical optical engine & external laser source (ELS) power ownership
  eng_id = cpo.get("optical_engine_id")
  eng_power = _number(cpo.get("engine_power_w"), f"{link_id}.cpo_engine.engine_power_w")
  eng_owner = cpo.get("power_owner_device_id") or src_ep.get("device_id")
  if isinstance(eng_id, str) and eng_id and eng_power is not None and isinstance(eng_owner, str) and eng_owner:
    if eng_id not in seen_cpo_engines:
      seen_cpo_engines.add(eng_id)
      trc_power_w[eng_owner] = round(trc_power_w.get(eng_owner, 0.0) + eng_power, 4)

  els_id = cpo.get("els_id")
  els_power = _number(cpo.get("els_power_w"), f"{link_id}.cpo_engine.els_power_w")
  els_owner = cpo.get("els_owner_device_id") or eng_owner
  if isinstance(els_id, str) and els_id:
    els_failure_groups.setdefault(els_id, set()).add(link_id)
    if els_power is not None and isinstance(els_owner, str) and els_owner and els_id not in seen_els_sources:
      seen_els_sources.add(els_id)
      trc_power_w[els_owner] = round(trc_power_w.get(els_owner, 0.0) + els_power, 4)

  opt_metrics: dict[str, Any] = {}
  if link.get("segments"):
    opt_metrics = _evaluate_optical_segments(
      link, src_tx, dst_tx, violations, link_v, unresolved, link_u, grc_bundles,
    )
  return {"cpo_engine_id": eng_id, "els_id": els_id, **opt_metrics}


def _check_laser_safety_and_ber(
  link: dict[str, Any],
  violations: list[dict[str, Any]],
  link_v: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  link_u: list[dict[str, Any]],
) -> dict[str, Any]:
  link_id = link["id"]
  out: dict[str, Any] = {}

  ls = link.get("laser_safety")
  if isinstance(ls, dict):
    l_class = str(ls.get("laser_class", "")).strip()
    accessible = bool(ls.get("accessible_location", False))
    open_conn = bool(ls.get("open_connector_state", False))
    apr = ls.get("apr_enabled")
    p_mw = _number(ls.get("max_accessible_power_mw"), f"{link_id}.laser_safety.max_accessible_power_mw")
    post_apr_mw = _number(ls.get("post_apr_accessible_power_mw"), f"{link_id}.laser_safety.post_apr_accessible_power_mw")
    ael_mw = _number(ls.get("ael_mw"), f"{link_id}.laser_safety.ael_mw", positive=True)
    if not l_class or p_mw is None or ael_mw is None:
      _add_unresolved(
        unresolved, link_u, "missing-laser-safety-basis", link_id,
        f"{link_id}: laser_safety requires laser_class, max_accessible_power_mw, and ael_mw.",
      )
    elif accessible and open_conn:
      if apr is True:
        if post_apr_mw is not None:
          if post_apr_mw > ael_mw + 1e-9:
            _add_violation(
              violations, link_v, "EEO-OPT-SAFETY-001", link_id,
              f"{link_id}: IEC 60825-1/-2 post-APR accessible emission {post_apr_mw:.2f} mW > AEL {ael_mw:.2f} mW.",
              post_apr_accessible_power_mw=post_apr_mw, ael_mw=ael_mw, laser_class=l_class,
            )
        elif p_mw > ael_mw + 1e-9:
          _add_unresolved(
            unresolved, link_u, "unverified-post-apr-emission", link_id,
            f"{link_id}: apr_enabled=true cannot certify open-connector safety while pre-APR power {p_mw:.2f} mW > AEL {ael_mw:.2f} mW without post_apr_accessible_power_mw.",
            max_accessible_power_mw=p_mw, ael_mw=ael_mw, laser_class=l_class,
          )
      elif p_mw > ael_mw + 1e-9:
        _add_violation(
          violations, link_v, "EEO-OPT-SAFETY-001", link_id,
          f"{link_id}: IEC 60825-1/-2 accessible power {p_mw:.2f} mW > AEL {ael_mw:.2f} mW on open connector without APR.",
          max_accessible_power_mw=p_mw, ael_mw=ael_mw, laser_class=l_class,
        )
    elif not accessible and p_mw > ael_mw + 1e-9 and l_class.upper() not in {"1", "1M"} and ls.get("interlocked_enclosure") is not True:
      _add_violation(
        violations, link_v, "EEO-OPT-SAFETY-001", link_id,
        f"{link_id}: Class {l_class} optical circuit exceeds AEL without interlocked_enclosure=true.",
      )
    out["laser_class"] = l_class

  ber = link.get("ber_test")
  if isinstance(ber, dict):
    fec_thr = _number(ber.get("fec_threshold"), f"{link_id}.ber_test.fec_threshold", positive=True)
    n_bits = _number(ber.get("tested_bits_n"), f"{link_id}.ber_test.tested_bits_n", positive=True)
    raw_err = ber.get("errors_observed")
    errors_obs = _int_value(raw_err, f"{link_id}.ber_test.errors_observed")
    meas_ber = _number(ber.get("measured_pre_fec_ber"), f"{link_id}.ber_test.measured_pre_fec_ber")
    burst = bool(ber.get("correlated_burst_detected", False))

    if burst:
      _add_violation(
        violations, link_v, "EEO-PREFEC-BER-001", link_id,
        f"{link_id}: correlated error bursts invalidate independent-bit Pre-FEC BER qualification.",
      )
    elif fec_thr is None or n_bits is None or (errors_obs is None and meas_ber is None):
      _add_unresolved(
        unresolved, link_u, "missing-ber-test-basis", link_id,
        f"{link_id}: ber_test requires fec_threshold, tested_bits_n, and integer errors_observed (or measured_pre_fec_ber).",
      )
    else:
      if errors_obs is not None and errors_obs > n_bits:
        raise ValueError(f"{link_id}.ber_test.errors_observed ({errors_obs}) cannot exceed tested_bits_n ({n_bits}).")
      if errors_obs == 0:
        ber_95_ucb = -math.expm1(math.log(0.05) / n_bits)
        out["ber_95_ucb"] = ber_95_ucb
        if ber_95_ucb > fec_thr + 1e-18:
          _add_unresolved(
            unresolved, link_u, "insufficient-ber-test-exposure", link_id,
            f"{link_id}: zero errors in N={n_bits:.2e} bits gives 95% UCB {ber_95_ucb:.3e} > FEC threshold {fec_thr:.3e}.",
            ber_95_ucb=ber_95_ucb, fec_threshold=fec_thr,
          )
      eff_ber = meas_ber if meas_ber is not None else ((errors_obs / n_bits) if errors_obs is not None else None)
      if eff_ber is not None and eff_ber > fec_thr + 1e-18:
        _add_violation(
          violations, link_v, "EEO-PREFEC-BER-001", link_id,
          f"{link_id}: Pre-FEC BER {eff_ber:.3e} > FEC threshold {fec_thr:.3e}.",
          measured_pre_fec_ber=eff_ber, fec_threshold=fec_thr,
        )
  return out


_EEO_IC_PROTECTED_FIELDS = (
  "length_m",
  "insertion_loss_db",
  "measured_pre_fec_ber",
)


def eeo_interconnect_study(
  catalog: dict[str, Any],
  topology: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Verify Scale-Up, Scale-Out and Scale-Across EEO-RC rules and compute TRC/GRC exports."""
  frame, baseline = _validate_header(catalog, "eeo-interconnect-catalog")
  topo_frame, topo_baseline = _validate_header(topology, "eeo-interconnect-topology")
  if topo_frame != frame or topo_baseline != baseline:
    raise ValueError("Catalog and topology must share the same frame and baseline.")
  if type(topology.get("complete")) is not bool:
    raise ValueError("eeo-interconnect-topology requires boolean 'complete'.")

  scope = _text(topology.get("scope"))
  ports = catalog.get("ports", {})
  transceivers = catalog.get("transceivers", {})
  links = topology.get("links", [])
  if not isinstance(ports, dict) or not isinstance(transceivers, dict) or not isinstance(links, list):
    raise ValueError("Invalid catalog ports/transceivers or topology links container.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  if strict_derived:
    trust_audit = audit_self_reported_fields(
      topology,
      _EEO_IC_PROTECTED_FIELDS,
      derivation_manifest,
      strict=True,
    )
    violations.extend(trust_audit["violations"])
    unresolved.extend(trust_audit["unresolved"])
  trc_power_w: dict[str, float] = {}
  grc_bundles: dict[str, dict[str, Any]] = {}
  skew_groups: dict[str, list[tuple[str, float]]] = {}
  dwdm_allocs: dict[str, list[dict[str, Any]]] = {}
  seen_cpo_engines: set[str] = set()
  seen_els_sources: set[str] = set()
  els_failure_groups: dict[str, set[str]] = {}
  link_reports: dict[str, dict[str, Any]] = {}
  link_by_id: dict[str, dict[str, Any]] = {}

  for link in sorted(links, key=lambda item: str(item.get("id", ""))):
    link_id = _text(link.get("id"))
    if link_id in link_by_id:
      raise ValueError(f"Duplicate link id: {link_id}")
    link_by_id[link_id] = link
    tier = _text(link.get("tier"))
    src_ep = link.get("src") or {}
    dst_ep = link.get("dst") or {}
    link_v: list[dict[str, Any]] = []
    link_u: list[dict[str, Any]] = []

    src_port, src_tx = _check_endpoint(
      link_id, "src", src_ep, ports, transceivers,
      violations, link_v, unresolved, link_u, trc_power_w,
    )
    dst_port, dst_tx = _check_endpoint(
      link_id, "dst", dst_ep, ports, transceivers,
      violations, link_v, unresolved, link_u, trc_power_w,
    )

    # Breakout lane & bandwidth conservation
    if link.get("breakout"):
      bo = link["breakout"]
      src_lanes = _int_value(bo.get("src_lanes"), f"{link_id}.breakout.src_lanes", positive=True)
      src_rate = _number(bo.get("src_lane_rate_gbps"), f"{link_id}.breakout.src_lane_rate_gbps", positive=True)
      branches = bo.get("branches") or []
      branch_lanes = sum(int(b.get("lanes", 0)) for b in branches)
      if src_lanes is not None and src_rate is not None:
        if branch_lanes != src_lanes or any(b.get("lane_rate_gbps") != src_rate for b in branches):
          _add_violation(
            violations, link_v, "EEO-BREAKOUT-MISMATCH", link_id,
            f"{link_id}: breakout lanes/rate mismatch (src={src_lanes}x{src_rate}G, branches={branches}).",
          )

    metrics: dict[str, Any] = {}
    if tier == "scale-up":
      if link.get("media_type") == "cpo" or link.get("cpo_engine"):
        metrics = _evaluate_cpo_link(
          link, src_ep, dst_ep, src_tx, dst_tx,
          violations, link_v, unresolved, link_u,
          trc_power_w, grc_bundles, seen_cpo_engines, seen_els_sources, els_failure_groups,
        )
      else:
        metrics = _evaluate_scale_up(
          link, catalog, src_ep, dst_ep, violations, link_v, unresolved, link_u,
          trc_power_w, grc_bundles, skew_groups,
        )
    elif tier == "scale-out":
      _check_scale_out_lpo(link, src_ep, dst_ep, src_port, dst_port, src_tx, dst_tx, violations, link_v)
      if link.get("cpo_engine"):
        metrics = _evaluate_cpo_link(
          link, src_ep, dst_ep, src_tx, dst_tx,
          violations, link_v, unresolved, link_u,
          trc_power_w, grc_bundles, seen_cpo_engines, seen_els_sources, els_failure_groups,
        )
      else:
        metrics = _evaluate_optical_segments(
          link, src_tx, dst_tx, violations, link_v, unresolved, link_u, grc_bundles,
        )
    elif tier == "scale-across":
      optical_info = _evaluate_optical_segments(
        link, src_tx, dst_tx, violations, link_v, unresolved, link_u, grc_bundles,
      )
      across_info = _evaluate_scale_across(
        link, src_tx, dst_tx, optical_info, violations, link_v, unresolved, link_u, dwdm_allocs,
      )
      metrics = {**optical_info, **across_info}
    else:
      raise ValueError(f"{link_id}: unknown tier {tier!r}.")

    safety_ber = _check_laser_safety_and_ber(link, violations, link_v, unresolved, link_u)
    if safety_ber:
      metrics.update(safety_ber)

    link_status = "fail" if link_v else ("indeterminate" if link_u else "pass")
    link_reports[link_id] = {
      "tier": tier,
      "status": link_status,
      "metrics": metrics,
      "violations": link_v,
      "unresolved": link_u,
    }

  # Scale-Up skew group verification
  skew_limits = topology.get("skew_group_limits_ns", {})
  for group_id, entries in sorted(skew_groups.items()):
    limit_ns = _number(skew_limits.get(group_id), f"skew_group_limits_ns.{group_id}")
    if limit_ns is None or len(entries) < 2:
      continue
    delays = [d for _, d in entries]
    skew_ns = round(max(delays) - min(delays), 4)
    if skew_ns > limit_ns + 1e-9:
      _add_violation(
        violations, None, "EEO-SCALEUP-SKEW", group_id,
        f"Skew group {group_id}: delay spread {skew_ns:.3f}ns > limit {limit_ns:.3f}ns.",
        skew_ns=skew_ns, max_skew_ns=limit_ns, links=[lid for lid, _ in entries],
      )

  # Scale-Out rail tray isolation & shared ELS CCF
  link_to_els: dict[str, str] = {}
  for eid, lset in els_failure_groups.items():
    for lid in lset:
      link_to_els[lid] = eid

  for group in topology.get("rail_isolation_groups", []):
    gid = _text(group.get("id"))
    group_links = group.get("links", [])
    seen_trays: dict[str, str] = {}
    seen_els_in_group: dict[str, str] = {}
    for lid in group_links:
      lobj = link_by_id.get(lid)
      if not lobj:
        _add_unresolved(unresolved, None, "missing-rail-link", gid, f"{gid}: unknown link {lid!r}.")
        continue
      els_id = link_to_els.get(lid)
      if els_id:
        if els_id in seen_els_in_group and seen_els_in_group[els_id] != lid:
          _add_violation(
            violations, None, "EEO-ELS-SHARED-CCF", gid,
            f"Rail isolation {gid}: links {seen_els_in_group[els_id]} and {lid} share External Laser Source {els_id!r}.",
            els_id=els_id, links=[seen_els_in_group[els_id], lid],
          )
        seen_els_in_group[els_id] = lid
      trays = set(lobj.get("tray_ids") or [])
      for seg in lobj.get("segments") or []:
        trays.update(seg.get("tray_ids") or [])
      for tray in sorted(trays):
        if tray in seen_trays and seen_trays[tray] != lid:
          _add_violation(
            violations, None, "EEO-RAIL-SHARED-TRAY", gid,
            f"Rail isolation {gid}: links {seen_trays[tray]} and {lid} share tray {tray!r}.",
            tray_id=tray, links=[seen_trays[tray], lid],
          )
        seen_trays[tray] = lid

  # Scale-Across DWDM channel collision
  dwdm_reports: dict[str, dict[str, Any]] = {}
  for fiber_id, allocs in sorted(dwdm_allocs.items()):
    ordered = sorted(allocs, key=lambda x: x["freq_thz"])
    collisions = []
    for i in range(len(ordered) - 1):
      a, b = ordered[i], ordered[i + 1]
      gap_ghz = round((b["freq_thz"] - a["freq_thz"]) * 1000.0, 3)
      req_ghz = 0.5 * (a["slot_ghz"] + b["slot_ghz"])
      if gap_ghz < req_ghz - 1e-6:
        collisions.append({"links": [a["link_id"], b["link_id"]], "gap_ghz": gap_ghz, "required_ghz": req_ghz})
        _add_violation(
          violations, None, "EEO-DWDM-CHANNEL-COLLISION", fiber_id,
          f"Shared fiber {fiber_id}: {a['link_id']} & {b['link_id']} channel spacing {gap_ghz:.1f}GHz < {req_ghz:.1f}GHz.",
          links=[a["link_id"], b["link_id"]], gap_ghz=gap_ghz, required_ghz=req_ghz,
        )
    dwdm_reports[fiber_id] = {"channels": ordered, "collisions": collisions}

  # Scale-Across SRLG & shared ELS path diversity
  srlg_reports: dict[str, dict[str, Any]] = {}
  for pair in topology.get("srlg_diverse_pairs", []):
    pid = _text(pair.get("id"))
    la_id, lb_id = _text(pair.get("link_a")), _text(pair.get("link_b"))
    la, lb = link_by_id.get(la_id), link_by_id.get(lb_id)
    if not la or not lb:
      _add_unresolved(unresolved, None, "missing-srlg-link", pid, f"{pid}: missing link {la_id!r} or {lb_id!r}.")
      srlg_reports[pid] = {"status": "indeterminate", "shared_srlg": []}
      continue
    srlg_a = set(la.get("srlg_ids") or [])
    srlg_b = set(lb.get("srlg_ids") or [])
    if la_id in link_to_els:
      srlg_a.add(f"els:{link_to_els[la_id]}")
    if lb_id in link_to_els:
      srlg_b.add(f"els:{link_to_els[lb_id]}")
    shared = sorted(srlg_a & srlg_b)
    if shared:
      if any(item.startswith("els:") for item in shared):
        _add_violation(
          violations, None, "EEO-ELS-SHARED-CCF", pid,
          f"Diverse pair {pid}: {la_id} & {lb_id} share External Laser Source groups {[x for x in shared if x.startswith('els:')]}.",
          shared_srlg=shared, links=[la_id, lb_id],
        )
      if any(not item.startswith("els:") for item in shared):
        _add_violation(
          violations, None, "EEO-SRLG-VIOLATION", pid,
          f"SRLG pair {pid}: {la_id} & {lb_id} share physical risk groups {[x for x in shared if not x.startswith('els:')]}.",
          shared_srlg=shared, links=[la_id, lb_id],
        )
      srlg_reports[pid] = {"status": "fail", "shared_srlg": shared}
    elif not bool(la.get("srlg_complete", False)) or not bool(lb.get("srlg_complete", False)):
      _add_unresolved(
        unresolved, None, "incomplete-srlg-inventory", pid,
        f"SRLG pair {pid}: incomplete SRLG route survey prevents proving path diversity.",
        links=[la_id, lb_id],
      )
      srlg_reports[pid] = {"status": "indeterminate", "shared_srlg": []}
    else:
      srlg_reports[pid] = {"status": "pass", "shared_srlg": []}

  if not topology["complete"]:
    _add_unresolved(
      unresolved, None, "incomplete-topology-inventory", scope,
      "Topology inventory is marked complete=false.",
    )

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "eeo-interconnect-study",
    "domain": "eeo",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "catalog_digest": canonical_digest(catalog),
    "topology_digest": canonical_digest(topology),
    "links": link_reports,
    "dwdm_fibers": dwdm_reports,
    "srlg_groups": srlg_reports,
    "cross_domain_exports": {
      "trc_equipment_power_w": {k: trc_power_w[k] for k in sorted(trc_power_w)},
      "grc_pathway_bundles": {k: grc_bundles[k] for k in sorted(grc_bundles)},
    },
    "violations": violations,
    "unresolved": unresolved,
  }
