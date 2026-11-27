"""Unit tests for the promoted first-class 1D MOC tray-hotswap solver."""

from __future__ import annotations

from texsys_datacenter.moc_hotswap import run_hotswap_moc


def test_moc_hotswap_dripless_nominal_passes() -> None:
  res = run_hotswap_moc(concurrency=1, dripless_uqd=True, tank_precharge_kpa=185.0, private_mode=True)
  assert res["passed"] is True
  assert res["max_pressure_kpa"] <= 450.0
  assert res["min_pressure_kpa"] >= 95.0
  assert res["failures"] == []


def test_moc_hotswap_rapid_slam_high_concurrency_fails_surge() -> None:
  res = run_hotswap_moc(concurrency=4, dripless_uqd=False, tank_precharge_kpa=185.0, private_mode=True)
  assert res["passed"] is False
  assert res["max_pressure_kpa"] > 450.0
  assert any("uqd-surge-over-450kPa" in f for f in res["failures"])


def test_moc_hotswap_low_precharge_fails_cavitation() -> None:
  res = run_hotswap_moc(concurrency=1, dripless_uqd=True, tank_precharge_kpa=100.0, private_mode=True)
  assert res["passed"] is False
  assert res["min_pressure_kpa"] < 95.0
  assert any("MOC-cavitation-underpressure" in f for f in res["failures"])


def test_moc_hotswap_header_geometry_changes_pressure_response() -> None:
  short_res = run_hotswap_moc(
    concurrency=2,
    dripless_uqd=True,
    tank_precharge_kpa=185.0,
    header_length_m=18.0,
    header_dn_mm=250,
    private_mode=True,
  )
  long_res = run_hotswap_moc(
    concurrency=2,
    dripless_uqd=True,
    tank_precharge_kpa=185.0,
    header_length_m=95.0,
    header_dn_mm=150,
    private_mode=True,
  )
  assert short_res["whip_length_m"] < long_res["whip_length_m"]
  assert long_res["max_pressure_kpa"] != short_res["max_pressure_kpa"] or long_res["min_pressure_kpa"] != short_res["min_pressure_kpa"]
