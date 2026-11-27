from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from texsys_domain_rc.eeo_interconnect import eeo_interconnect_study


def _sample_inputs():
  header = {"schema_version": 1, "domain": "eeo", "baseline": "AIDC-R1", "frame": "Hall1"}
  catalog = {
    **header,
    "kind": "eeo-interconnect-catalog",
    "ports": {
      "gpu-port-up": {"device_id": "RACK-01", "allowed_cages": ["OSFP-FIN"], "max_port_power_w": 25.0},
      "sw-port-up": {"device_id": "SW-UP-01", "allowed_cages": ["OSFP-FIN"], "max_port_power_w": 25.0},
      "nic-port-out": {
        "device_id": "RACK-01", "allowed_cages": ["OSFP-FIN", "OSFP-FLAT"],
        "max_port_power_w": 22.0, "lpo_capable": True, "host_pcb_il_db": 4.5,
      },
      "leaf-port-out": {
        "device_id": "SW-LEAF-A", "allowed_cages": ["OSFP-FIN"],
        "max_port_power_w": 22.0, "lpo_capable": True, "host_pcb_il_db": 4.0,
      },
      "leaf-port-b": {
        "device_id": "SW-LEAF-B", "allowed_cages": ["OSFP-FIN"],
        "max_port_power_w": 22.0, "lpo_capable": False, "host_pcb_il_db": 9.0,
      },
      "dci-port-a": {"device_id": "DCI-01", "allowed_cages": ["QSFP-DD"], "max_port_power_w": 24.0},
      "dci-port-b": {"device_id": "DCI-02", "allowed_cages": ["QSFP-DD"], "max_port_power_w": 24.0},
    },
    "transceivers": {
      "800G-DR8": {
        "form_factor": "OSFP-FIN", "power_w": 16.0, "dsp_mode": "dsp", "fiber_media": "OS2",
        "polish": "APC", "tx_min_dbm": -2.0, "tx_max_dbm": 4.0, "rx_sensitivity_dbm": -7.5,
        "rx_overload_dbm": 3.5, "min_rx_margin_db": 1.0, "overload_guard_db": 0.5,
      },
      "800G-DR8-LPO": {
        "form_factor": "OSFP-FIN", "power_w": 8.0, "dsp_mode": "lpo", "max_lpo_host_il_db": 6.0,
        "fiber_media": "OS2", "polish": "APC", "tx_min_dbm": -2.5, "tx_max_dbm": 3.0,
        "rx_sensitivity_dbm": -7.0, "rx_overload_dbm": 3.5, "min_rx_margin_db": 1.0,
      },
      "400G-ZR-PLUS": {
        "form_factor": "QSFP-DD", "power_w": 20.0, "dsp_mode": "coherent", "fiber_media": "OS2",
        "polish": "APC", "tx_min_dbm": -1.0, "tx_max_dbm": 2.0, "rx_sensitivity_dbm": -18.0,
        "rx_overload_dbm": 0.0, "min_rx_margin_db": 1.5, "min_osnr_db": 21.0,
        "max_cd_tolerance_ps_nm": 2400.0, "max_pmd_ps": 12.0, "dsp_latency_us": 6.0,
      },
    },
    "copper_profiles": [
      {
        "media_type": "dac", "lane_rate_gbps": 224, "awg": 26, "max_reach_m": 2.0,
        "il_db_per_m": 8.5, "connector_il_db": 4.0, "max_channel_il_db": 22.0,
        "end_power_w": 0.0, "latency_ns": 1.0, "prop_ns_per_m": 5.0,
        "outer_diameter_mm": 12.0, "min_bend_radius_m": 0.12,
      },
      {
        "media_type": "aec", "lane_rate_gbps": 224, "awg": 28, "max_reach_m": 4.5,
        "il_db_per_m": 5.0, "connector_il_db": 3.0, "max_channel_il_db": 26.0,
        "end_power_w": 4.5, "latency_ns": 85.0, "prop_ns_per_m": 5.0,
        "outer_diameter_mm": 10.0, "min_bend_radius_m": 0.10,
      },
    ],
  }
  topology = {
    **header,
    "kind": "eeo-interconnect-topology",
    "scope": "pod-a-fabric",
    "complete": True,
    "skew_group_limits_ns": {"nvl-up": 2.0},
    "rail_isolation_groups": [{"id": "rail-ab", "links": ["out-a"]}],
    "srlg_diverse_pairs": [{"id": "dci-pair", "link_a": "across-a", "link_b": "across-b"}],
    "links": [
      {
        "id": "up-1", "tier": "scale-up",
        "src": {"device_id": "RACK-01", "port_id": "gpu-port-up", "transceiver_id": None},
        "dst": {"device_id": "SW-UP-01", "port_id": "sw-port-up", "transceiver_id": None},
        "media_type": "dac", "lane_rate_gbps": 224, "awg": 26,
        "routed_length_m": 1.4, "service_loop_m": 0.25, "skew_group": "nvl-up",
        "tray_ids": ["TRAY-UP-1"],
      },
      {
        "id": "up-2", "tier": "scale-up",
        "src": {"device_id": "RACK-01", "port_id": "gpu-port-up", "transceiver_id": None},
        "dst": {"device_id": "SW-UP-01", "port_id": "sw-port-up", "transceiver_id": None},
        "media_type": "dac", "lane_rate_gbps": 224, "awg": 26,
        "routed_length_m": 1.5, "service_loop_m": 0.25, "skew_group": "nvl-up",
        "tray_ids": ["TRAY-UP-1"],
      },
      {
        "id": "out-a", "tier": "scale-out",
        "src": {"device_id": "RACK-01", "port_id": "nic-port-out", "transceiver_id": "800G-DR8"},
        "dst": {"device_id": "SW-LEAF-A", "port_id": "leaf-port-out", "transceiver_id": "800G-DR8"},
        "check_polarity": True, "aging_margin_db": 0.5, "max_reconfig_ms": 15.0,
        "segments": [
          {"kind": "patch_cord", "fiber_media": "OS2", "polish": "APC", "polarity_flip": False,
           "length_m": 5.0, "attenuation_db_per_km": 0.35, "connector_loss_db": 0.25,
           "outer_diameter_mm": 3.0, "min_bend_radius_m": 0.04, "tray_ids": ["TRAY-A"]},
          {"kind": "trunk", "fiber_media": "OS2", "polish": "APC", "polarity_flip": True,
           "length_m": 60.0, "attenuation_db_per_km": 0.35, "connector_loss_db": 0.35,
           "outer_diameter_mm": 8.0, "min_bend_radius_m": 0.12, "tray_ids": ["TRAY-A"]},
          {"kind": "ocs", "fiber_media": "OS2", "polish": "APC", "polarity_flip": False,
           "insertion_loss_db": 1.8, "reconfig_ms": 8.0, "connector_loss_db": 0.3},
        ],
      },
      {
        "id": "across-a", "tier": "scale-across",
        "src": {"device_id": "DCI-01", "port_id": "dci-port-a", "transceiver_id": "400G-ZR-PLUS"},
        "dst": {"device_id": "DCI-02", "port_id": "dci-port-b", "transceiver_id": "400G-ZR-PLUS"},
        "shared_fiber_id": "DWDM-METRO-1", "channel_freq_thz": 193.1, "slot_width_ghz": 75.0,
        "max_rtt_us": 600.0, "srlg_ids": ["MMR-NORTH", "DUCT-N1"], "srlg_complete": True,
        "segments": [
          {"kind": "fiber", "fiber_media": "OS2", "polish": "APC", "length_m": 45000.0,
           "attenuation_db_per_km": 0.22, "span_osnr_db": 26.0, "cd_compensation_ps_nm": 0.0, "pmd_ps": 1.0},
          {"kind": "roadm", "fiber_media": "OS2", "polish": "APC", "connector_loss_db": 1.5,
           "span_osnr_db": 27.0, "processing_delay_us": 4.0},
        ],
      },
      {
        "id": "across-b", "tier": "scale-across",
        "src": {"device_id": "DCI-01", "port_id": "dci-port-a", "transceiver_id": "400G-ZR-PLUS"},
        "dst": {"device_id": "DCI-02", "port_id": "dci-port-b", "transceiver_id": "400G-ZR-PLUS"},
        "shared_fiber_id": "DWDM-METRO-1", "channel_freq_thz": 193.2, "slot_width_ghz": 75.0,
        "max_rtt_us": 600.0, "srlg_ids": ["MMR-SOUTH", "DUCT-S1"], "srlg_complete": True,
        "segments": [
          {"kind": "fiber", "fiber_media": "OS2", "polish": "APC", "length_m": 48000.0,
           "attenuation_db_per_km": 0.22, "span_osnr_db": 25.5, "cd_compensation_ps_nm": 0.0, "pmd_ps": 1.0},
        ],
      },
    ],
  }
  return catalog, topology


def test_pass_baseline_and_cross_domain_exports():
  catalog, topology = _sample_inputs()
  res = eeo_interconnect_study(catalog, topology)
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["unresolved"] == []
  assert res["srlg_groups"]["dci-pair"]["status"] == "pass"
  exports = res["cross_domain_exports"]
  assert exports["trc_equipment_power_w"] == {
    "DCI-01": 40.0, "DCI-02": 40.0, "RACK-01": 16.0, "SW-LEAF-A": 16.0,
  }
  up_bundle = exports["grc_pathway_bundles"]["TRAY-UP-1"]
  assert up_bundle["cable_count"] == 2
  assert math.isclose(up_bundle["total_area_mm2"], 2 * math.pi * 6.0 ** 2, rel_tol=1e-4)
  assert up_bundle["min_bend_radius_m"] == 0.12


def test_scale_up_reach_cliff_skew_and_uncalibrated_indeterminate():
  catalog, topology = _sample_inputs()
  bad_len = deepcopy(topology)
  bad_len["links"][0]["routed_length_m"] = 1.65
  bad_len["links"][0]["service_loop_m"] = 0.25
  res_len = eeo_interconnect_study(catalog, bad_len)
  assert res_len["status"] == "fail"
  assert {v["rule"] for v in res_len["violations"]} >= {"EEO-COPPER-REACH-CLIFF", "EEO-SERDES-IL-BUDGET"}

  bad_skew = deepcopy(topology)
  bad_skew["skew_group_limits_ns"]["nvl-up"] = 0.2
  res_skew = eeo_interconnect_study(catalog, bad_skew)
  assert res_skew["status"] == "fail"
  assert any(v["rule"] == "EEO-SCALEUP-SKEW" for v in res_skew["violations"])

  uncal = deepcopy(topology)
  uncal["links"][0]["awg"] = 30
  res_uncal = eeo_interconnect_study(catalog, uncal)
  assert res_uncal["status"] == "indeterminate"
  assert res_uncal["violations"] == []
  assert res_uncal["unresolved"][0]["reason"] == "uncalibrated-copper-profile"


def test_scale_out_optical_lvs_lpo_ocs_and_rail_ccf():
  catalog, topology = _sample_inputs()
  bad = deepcopy(topology)
  # 1) Polarity even flips + APC/UPC mismatch + MMF/SMF mismatch + OCS slow + overload/margin
  out_link = bad["links"][2]
  out_link["segments"][0]["fiber_media"] = "OM4"
  out_link["segments"][0]["polish"] = "UPC"
  out_link["segments"][1]["polarity_flip"] = False
  out_link["segments"][2]["insertion_loss_db"] = 5.0
  out_link["segments"][2]["reconfig_ms"] = 25.0
  # 2) LPO incompatible host + shared rail tray
  bad["links"].append({
    "id": "out-b", "tier": "scale-out",
    "src": {"device_id": "RACK-01", "port_id": "nic-port-out", "transceiver_id": "800G-DR8-LPO"},
    "dst": {"device_id": "SW-LEAF-B", "port_id": "leaf-port-b", "transceiver_id": "800G-DR8-LPO"},
    "segments": [
      {"kind": "patch_cord", "fiber_media": "OS2", "polish": "APC", "length_m": 2.0,
       "attenuation_db_per_km": 0.35, "tray_ids": ["TRAY-A"]},
    ],
  })
  bad["rail_isolation_groups"] = [{"id": "rail-ab", "links": ["out-a", "out-b"]}]
  res = eeo_interconnect_study(catalog, bad)
  rules = {v["rule"] for v in res["violations"]}
  assert res["status"] == "fail"
  assert {
    "EEO-FIBER-MEDIA-MISMATCH",
    "EEO-CONNECTOR-POLISH-MISMATCH",
    "EEO-OPTICAL-POLARITY-REVERSED",
    "EEO-OPTICAL-MARGIN-LOW",
    "EEO-OCS-RECONFIG-SLOW",
    "EEO-LPO-HOST-INCOMPATIBLE",
    "EEO-RAIL-SHARED-TRAY",
  } <= rules

  # Short zero-loss patch cord with high tx_max triggers Rx overload
  ovl_cat, ovl_topo = _sample_inputs()
  ovl_cat["transceivers"]["800G-DR8"]["tx_max_dbm"] = 4.0
  ovl_topo["links"][2]["segments"] = [
    {"kind": "patch_cord", "fiber_media": "OS2", "polish": "APC", "polarity_flip": True,
     "length_m": 1.0, "attenuation_db_per_km": 0.35, "connector_loss_db": 0.2}
  ]
  res_ovl = eeo_interconnect_study(ovl_cat, ovl_topo)
  assert res_ovl["status"] == "fail"
  assert any(v["rule"] == "EEO-OPTICAL-RX-OVERLOAD" for v in res_ovl["violations"])


def test_scale_across_dwdm_osnr_rtt_and_srlg():
  catalog, topology = _sample_inputs()
  bad = deepcopy(topology)
  bad["links"][4]["channel_freq_thz"] = 193.125
  bad["links"][4]["srlg_ids"] = ["MMR-SOUTH", "DUCT-N1"]
  bad["links"][4]["segments"][0]["span_osnr_db"] = 18.0
  bad["links"][4]["max_rtt_us"] = 300.0
  res = eeo_interconnect_study(catalog, bad)
  rules = {v["rule"] for v in res["violations"]}
  assert res["status"] == "fail"
  assert {
    "EEO-DWDM-CHANNEL-COLLISION",
    "EEO-OSNR-LOW",
    "EEO-LATENCY-RTT-EXCEEDED",
    "EEO-SRLG-VIOLATION",
  } <= rules

  ind = deepcopy(topology)
  ind["links"][4]["srlg_complete"] = False
  res_ind = eeo_interconnect_study(catalog, ind)
  assert res_ind["status"] == "indeterminate"
  assert res_ind["srlg_groups"]["dci-pair"]["status"] == "indeterminate"


def test_build_target_integration(tmp_path: Path):
  catalog, topology = _sample_inputs()
  repo_pkg = Path(__file__).resolve().parents[1]
  project = tmp_path / "eeo-proj"
  (project / "src").mkdir(parents=True)
  (project / "assets").mkdir()
  (project / "src" / "catalog.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")
  (project / "src" / "topology.json").write_text(json.dumps(topology, indent=2), encoding="utf-8")
  (project / "texsys.toml").write_text(
    f'schema_version = 1\n\n[project]\nname = "eeo-proj"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n\n'
    f'[dependencies.domain-rc]\npath = "{repo_pkg.as_posix()}"\n\n'
    f'[build]\ndefault_targets = ["eeo-check"]\n\n'
    f'[build.targets.eeo-check]\nusing = "domain-rc:eeo-interconnect-study"\n'
    f'scope = {{ catalog = "src/catalog.json", topology = "src/topology.json" }}\n'
    f'output = "build/rc/eeo.json"\n',
    encoding="utf-8",
  )

  def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
      [sys.executable, "-m", "texsys", *args, "-p", str(project)],
      capture_output=True, text=True, check=False,
    )

  assert _cli("lock").returncode == 0
  assert _cli("sync").returncode == 0
  assert _cli("build").returncode == 0
  report = json.loads((project / "build" / "rc" / "eeo.json").read_text(encoding="utf-8"))
  assert report["status"] == "pass"
  assert report["cross_domain_exports"]["trc_equipment_power_w"]["RACK-01"] == 16.0

  topology["links"][0]["awg"] = 30
  (project / "src" / "topology.json").write_text(json.dumps(topology, indent=2), encoding="utf-8")
  assert _cli("build").returncode == 3


def test_cpo_power_dedup_laser_safety_bidirectional_cd_and_large_n_ber():
  import math
  catalog, topology = _sample_inputs()
  catalog["ports"]["cpo-sw-port"] = {"device_id": "SW-CPO-01", "allowed_cages": ["CPO-OE"], "max_port_power_w": 55.0}
  catalog["ports"]["cpo-gpu-port"] = {"device_id": "GPU-CPO-01", "allowed_cages": ["CPO-OE"], "max_port_power_w": 55.0}
  catalog["transceivers"]["800G-CPO-OE"] = {
    "form_factor": "CPO-OE", "power_w": 0.0, "dsp_mode": "dsp",
    "fiber_media": "OS2", "polish": "APC",
    "tx_min_dbm": -1.5, "tx_max_dbm": 3.5, "rx_sensitivity_dbm": -7.5, "rx_overload_dbm": 3.5, "min_rx_margin_db": 1.0,
  }
  # Asymmetric dst transceiver with tight CD limit (500 ps/nm) catches receiver-bound CD on across-a
  catalog["transceivers"]["400G-ZR-TIGHT"] = {
    **catalog["transceivers"]["400G-ZR-PLUS"],
    "max_cd_tolerance_ps_nm": 500.0,
  }
  topo = deepcopy(topology)
  topo["links"].append({
    "id": "cpo-a", "tier": "scale-up", "media_type": "cpo",
    "src": {"device_id": "GPU-CPO-01", "port_id": "cpo-gpu-port", "transceiver_id": "800G-CPO-OE"},
    "dst": {"device_id": "SW-CPO-01", "port_id": "cpo-sw-port", "transceiver_id": "800G-CPO-OE"},
    "cpo_engine": {
      "optical_engine_id": "OE-01", "engine_power_w": 18.0, "power_owner_device_id": "GPU-CPO-01",
      "els_id": "ELS-01", "els_power_w": 24.0, "els_owner_device_id": "GPU-CPO-01",
      "host_electrical_il_db": 4.0, "max_host_electrical_il_db": 6.0,
    },
    "ber_test": {"fec_threshold": 1e-12, "tested_bits_n": 1.0e15, "errors_observed": 0},
    "segments": [{"kind": "patch_cord", "fiber_media": "OS2", "polish": "APC", "length_m": 10.0, "attenuation_db_per_km": 0.35, "connector_loss_db": 0.4}],
  })
  topo["links"].append({
    "id": "cpo-b", "tier": "scale-up", "media_type": "cpo",
    "src": {"device_id": "GPU-CPO-01", "port_id": "cpo-gpu-port", "transceiver_id": "800G-CPO-OE"},
    "dst": {"device_id": "SW-CPO-01", "port_id": "cpo-sw-port", "transceiver_id": "800G-CPO-OE"},
    "cpo_engine": {
      "optical_engine_id": "OE-01", "engine_power_w": 18.0, "power_owner_device_id": "GPU-CPO-01",
      "els_id": "ELS-01", "els_power_w": 24.0, "els_owner_device_id": "GPU-CPO-01",
      "host_electrical_il_db": 4.2, "max_host_electrical_il_db": 6.0,
    },
    "segments": [{"kind": "patch_cord", "fiber_media": "OS2", "polish": "APC", "length_m": 10.0, "attenuation_db_per_km": 0.35, "connector_loss_db": 0.4}],
  })
  res = eeo_interconnect_study(catalog, topo)
  assert res["status"] == "pass"
  # OE-01 (18W) + ELS-01 (24W) counted exactly once across cpo-a & cpo-b -> 42.0W total
  assert res["cross_domain_exports"]["trc_equipment_power_w"]["GPU-CPO-01"] == 42.0
  # Precision check at N=1e15: -expm1(log(0.05)/1e15) must remain positive finite ~ 2.9957e-15 (not float64 0.0)
  ucb = res["links"]["cpo-a"]["metrics"]["ber_95_ucb"]
  assert math.isclose(ucb, -math.expm1(math.log(0.05) / 1.0e15), rel_tol=1e-9)
  assert ucb > 0.0

  # Negative: dst tight receiver triggers EEO-CD-EXCEEDED, open APR-off connector triggers EEO-OPT-SAFETY-001, burst triggers EEO-PREFEC-BER-001
  bad = deepcopy(topo)
  bad["links"][3]["dst"]["transceiver_id"] = "400G-ZR-TIGHT"
  bad["links"][-1]["cpo_engine"]["host_electrical_il_db"] = 7.5
  bad["links"][-2]["laser_safety"] = {
    "laser_class": "3B", "accessible_location": True, "open_connector_state": True,
    "apr_enabled": False, "max_accessible_power_mw": 25.0, "ael_mw": 10.0,
  }
  bad["links"][-2]["ber_test"]["correlated_burst_detected"] = True
  res_bad = eeo_interconnect_study(catalog, bad)
  rules = {v["rule"] for v in res_bad["violations"]}
  assert {"EEO-CD-EXCEEDED", "EEO-SERDES-IL-BUDGET", "EEO-OPT-SAFETY-001", "EEO-PREFEC-BER-001"} <= rules

  # Regressions: APR without post_apr_accessible_power_mw -> indeterminate; post_apr > AEL -> fail
  apr_unv = deepcopy(topo)
  apr_unv["links"][-1]["laser_safety"] = {
    "laser_class": "3B", "accessible_location": True, "open_connector_state": True,
    "apr_enabled": True, "max_accessible_power_mw": 25.0, "ael_mw": 10.0,
  }
  assert any(u["reason"] == "unverified-post-apr-emission" for u in eeo_interconnect_study(catalog, apr_unv)["unresolved"])

  apr_unv["links"][-1]["laser_safety"]["post_apr_accessible_power_mw"] = 12.0
  assert any(v["rule"] == "EEO-OPT-SAFETY-001" for v in eeo_interconnect_study(catalog, apr_unv)["violations"])

  # Missing receiver CD tolerance -> indeterminate; explicit 0.0 dispersion coefficient preserved
  no_cd = deepcopy(topo)
  no_cd_cat = deepcopy(catalog)
  del no_cd_cat["transceivers"]["400G-ZR-PLUS"]["max_cd_tolerance_ps_nm"]
  assert any(u["reason"] == "missing-receiver-cd-limit" for u in eeo_interconnect_study(no_cd_cat, no_cd)["unresolved"])

  zero_cd = deepcopy(topo)
  zero_cd["links"][3]["segments"][0]["cd_ps_nm_km"] = 0.0
  res_z = eeo_interconnect_study(catalog, zero_cd)
  assert res_z["status"] == "pass"

  # Missing errors_observed -> indeterminate; errors_observed > n_bits -> ValueError
  miss_err = deepcopy(topo)
  del miss_err["links"][-2]["ber_test"]["errors_observed"]
  assert any(u["reason"] == "missing-ber-test-basis" for u in eeo_interconnect_study(catalog, miss_err)["unresolved"])

  bad_err = deepcopy(topo)
  bad_err["links"][-2]["ber_test"]["errors_observed"] = 2.0e15
  with pytest.raises(ValueError):
    eeo_interconnect_study(catalog, bad_err)

  # Shared ELS source across rail_isolation_groups -> EEO-ELS-SHARED-CCF
  ccf_els = deepcopy(topo)
  ccf_els["rail_isolation_groups"] = [{"id": "RAIL-CCF", "links": ["cpo-a", "cpo-b"]}]
  assert any(v["rule"] == "EEO-ELS-SHARED-CCF" for v in eeo_interconnect_study(catalog, ccf_els)["violations"])
