"""Stationary 3D branch models. Analytic, reciprocal, convergence and invalid-input cases."""

from dataclasses import replace
import math

import pytest

from texsys_electrical.terminal_fem import Terminal, solve_terminal
from texsys_hvac.pipe_wall_fem import Tube, lame_open_tube, solve_tube

PLATE = Terminal((0.048, 0.012, 0.003), None, 0.0, 1.724e-8, 0.0, 390.0, 30.0, 9.0, 35.0)
PIPE = Tube(0.18, 0.196, 0.065, 2.0e11, 0.3)


@pytest.mark.parametrize("amps", [0, 16, 32])
def test_uniform_conductor_resistance_and_heat_are_independently_known(amps):
  r = solve_terminal(PLATE, amps, 0.003)
  expected = PLATE.rho20_ohm_m * 0.048 / (0.012 * 0.003)
  assert r["metal_ohm"] == pytest.approx(expected, rel=1e-7)
  assert r["power_w"] == pytest.approx(amps**2 * expected)
  assert r["heat_rejected_w"] == pytest.approx(r["power_w"], abs=1e-8)
  assert r["reaction_a"] == pytest.approx(amps)
  assert r["received_a"] == pytest.approx(amps)
  if amps == 0:
    assert r["peak_c"] == pytest.approx(30)
  else:
    assert r["peak_c"] > r["min_c"] >= 30


def test_off_centre_hole_contact_and_electrothermal_feedback():
  drilled = replace(PLATE, hole_m=(0.032, 0.007, 0.002), alpha_per_k=0.00393, contact_ohm=0.00025)
  coarse = solve_terminal(drilled, 15, 0.003)
  exported = []
  hot = solve_terminal(drilled, 15, 0.0015, field_sink=lambda m, f: exported.append((m.ne, sorted(f))))
  weak = solve_terminal(drilled, 5, 0.0015)
  assert exported == [(hot["tetrahedra"], ["current_density_A_m2", "joule_W_m3", "temperature_C", "voltage_V"])]
  assert hot["metal_ohm"] > weak["metal_ohm"] > PLATE.rho20_ohm_m * 0.048 / (0.012 * 0.003)
  assert hot["peak_c"] > weak["peak_c"]
  assert hot["contact_loss_w"] == pytest.approx(0.05625)
  assert hot["power_w"] == pytest.approx(hot["terminal_ohm"] * 225)
  assert hot["fixed_point_error_k"] < 1e-7
  assert hot["volume_m3"] == pytest.approx(hot["analytic_volume_m3"], rel=0.004)
  assert hot["metal_ohm"] == pytest.approx(coarse["metal_ohm"], rel=0.005)
  assert hot["peak_c"] == pytest.approx(coarse["peak_c"], abs=0.01)
  assert hot["tetrahedra"] > coarse["tetrahedra"]
  with pytest.raises(ValueError, match="did not converge"):
    solve_terminal(drilled, 15, 0.003, max_iter=1)


@pytest.mark.parametrize(
  "invalid",
  [
    {"contact_ohm": -0.01},
    {"hole_m": (0.002, 0.01, 0.003)},
    {"rho20_ohm_m": 0},
    {"ambient_c": math.nan},
    {"dimensions_m": (0.01, 0, 0.01)},
    {"foot_w_m2k": False},
  ],
)
def test_unphysical_lug_rejected(invalid):
  with pytest.raises(ValueError):
    replace(PLATE, **invalid)


def test_wall_loading_against_lame_and_work():
  load = 275000
  exported = []
  result = solve_tube(PIPE, load, 0.01, field_sink=lambda m, f: exported.extend(f))
  higher = solve_tube(PIPE, 2 * load, 0.01)
  assert set(exported) == {"axial_Pa", "hoop_Pa", "radial_Pa", "displacement_m"}
  assert result["inner_radial_m"] == pytest.approx(result["exact"]["inner_radial_m"], rel=0.0001)
  assert result["mean_hoop_pa"] == pytest.approx(result["exact"]["mean_hoop_pa"], rel=0.0001)
  assert result["hoop_l2_relative"] < 0.005
  assert result["exact"]["inner_hoop_pa"] == pytest.approx(load * (0.09**2 + 0.098**2) / (0.098**2 - 0.09**2))
  assert 2 * result["strain_energy_j"] == pytest.approx(result["work_j"], rel=1e-5)
  assert higher["strain_energy_j"] == pytest.approx(4 * result["strain_energy_j"], rel=1e-5)
  assert higher["inner_radial_m"] == pytest.approx(2 * result["inner_radial_m"], rel=1e-5)
  thick = lame_open_tube(replace(PIPE, outer_m=0.21), load)
  assert thick["inner_hoop_pa"] < result["exact"]["inner_hoop_pa"]
  assert thick["inner_radial_m"] < result["exact"]["inner_radial_m"]


def test_insufficient_inputs_never_generate_fields():
  for bad in [dict(young_pa=math.inf), dict(outer_m=0.18), dict(poisson=0.5), dict(length_m=0), dict(inside_m=True)]:
    with pytest.raises(ValueError):
      replace(PIPE, **bad)
  for pressure, size in [(-1, 0.01), (True, 0.01), (1000, 0), (1, math.nan)]:
    with pytest.raises(ValueError):
      solve_tube(PIPE, pressure, size)
    with pytest.raises(ValueError):
      solve_terminal(PLATE, pressure, size)
