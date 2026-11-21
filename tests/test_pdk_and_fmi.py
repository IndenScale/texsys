"""Tests for multi-view PDK modules, N-dimensional Liberty tables, and FMI 2.0/3.0 co-simulation."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from texsys.fmi import (
  CoSimulationMaster,
  FmiError,
  GreyBoxComponent,
  NativeFmi2Instance,
  build_native_fmi2_fmu,
  inspect_fmu,
)
from texsys.pdk import PdkError, load_pdk_module, parse_liberty_table


ROOT = Path(__file__).resolve().parents[1]


# Standard FMI 2.0 Co-Simulation C source implementing a first-order thermal lag grey-box:
#   tau * dT_out/dt = (T_in + q_kw / (m_dot_cp)) - T_out
# Packaged without C source inside the .fmu to emulate a vendor binary IP grey-box.
_FIRST_ORDER_THERMAL_C = r"""
#include <stdlib.h>
#include <string.h>
#include <math.h>

typedef void* fmi2Component;
typedef void* fmi2ComponentEnvironment;
typedef unsigned int fmi2ValueReference;
typedef double fmi2Real;
typedef int fmi2Integer;
typedef int fmi2Boolean;
typedef const char* fmi2String;

typedef struct {
  void (*logger)(fmi2ComponentEnvironment, fmi2String, int, fmi2String, fmi2String);
  void* (*allocateMemory)(size_t, size_t);
  void (*freeMemory)(void*);
  void (*stepFinished)(fmi2ComponentEnvironment, int);
  fmi2ComponentEnvironment componentEnvironment;
} fmi2CallbackFunctions;

typedef struct {
  fmi2CallbackFunctions cb;
  double t_in;
  double q_kw;
  double tau_s;
  double heat_cap_kw_k;
  double t_out;
} ThermalLagModel;

fmi2Component fmi2Instantiate(
  fmi2String instanceName, int fmuType, fmi2String fmuGUID,
  fmi2String fmuResourceLocation, const fmi2CallbackFunctions* functions,
  fmi2Boolean visible, fmi2Boolean loggingOn
) {
  (void)instanceName; (void)fmuType; (void)fmuGUID;
  (void)fmuResourceLocation; (void)visible; (void)loggingOn;
  ThermalLagModel* m = (ThermalLagModel*)functions->allocateMemory(1, sizeof(ThermalLagModel));
  if (!m) return NULL;
  m->cb = *functions;
  m->t_in = 25.0;
  m->q_kw = 0.0;
  m->tau_s = 20.0;
  m->heat_cap_kw_k = 10.0;
  m->t_out = 25.0;
  return (fmi2Component)m;
}

int fmi2SetupExperiment(fmi2Component c, fmi2Boolean tolDefined, fmi2Real tol,
                        fmi2Real startTime, fmi2Boolean stopDefined, fmi2Real stopTime) {
  (void)c; (void)tolDefined; (void)tol; (void)startTime; (void)stopDefined; (void)stopTime;
  return 0;
}

int fmi2EnterInitializationMode(fmi2Component c) { (void)c; return 0; }
int fmi2ExitInitializationMode(fmi2Component c) { (void)c; return 0; }

int fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
  ThermalLagModel* m = (ThermalLagModel*)c;
  for (size_t i = 0; i < nvr; ++i) {
    switch (vr[i]) {
      case 0: m->t_in = value[i]; break;
      case 1: m->q_kw = value[i]; break;
      case 2: m->tau_s = value[i]; break;
      case 3: m->heat_cap_kw_k = value[i]; break;
      case 4: m->t_out = value[i]; break;
      default: return 3;
    }
  }
  return 0;
}

int fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
  ThermalLagModel* m = (ThermalLagModel*)c;
  for (size_t i = 0; i < nvr; ++i) {
    switch (vr[i]) {
      case 0: value[i] = m->t_in; break;
      case 1: value[i] = m->q_kw; break;
      case 2: value[i] = m->tau_s; break;
      case 3: value[i] = m->heat_cap_kw_k; break;
      case 4: value[i] = m->t_out; break;
      default: return 3;
    }
  }
  return 0;
}

int fmi2DoStep(fmi2Component c, fmi2Real currentCommunicationPoint,
               fmi2Real communicationStepSize, fmi2Boolean noSetFMUStatePriorToCurrentPoint) {
  (void)currentCommunicationPoint; (void)noSetFMUStatePriorToCurrentPoint;
  ThermalLagModel* m = (ThermalLagModel*)c;
  if (m->tau_s <= 0.0 || m->heat_cap_kw_k <= 0.0) return 3;
  double t_target = m->t_in + m->q_kw / m->heat_cap_kw_k;
  double decay = exp(-communicationStepSize / m->tau_s);
  m->t_out = t_target + (m->t_out - t_target) * decay;
  return 0;
}

int fmi2Terminate(fmi2Component c) { (void)c; return 0; }

void fmi2FreeInstance(fmi2Component c) {
  ThermalLagModel* m = (ThermalLagModel*)c;
  if (m) m->cb.freeMemory(m);
}
"""

_FIRST_ORDER_THERMAL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<fmiModelDescription fmiVersion="2.0" modelName="CduThermalGreyBox" guid="{texsys-cdu-thermal-v1}">
  <CoSimulation modelIdentifier="cdu_thermal_greybox" canHandleVariableCommunicationStepSize="true"/>
  <ModelVariables>
    <ScalarVariable name="t_in_c" valueReference="0" causality="input" variability="continuous">
      <Real start="25.0" unit="degC"/>
    </ScalarVariable>
    <ScalarVariable name="q_kw" valueReference="1" causality="input" variability="continuous">
      <Real start="0.0" unit="kW"/>
    </ScalarVariable>
    <ScalarVariable name="tau_s" valueReference="2" causality="parameter" variability="fixed">
      <Real start="20.0" unit="s"/>
    </ScalarVariable>
    <ScalarVariable name="heat_cap_kw_k" valueReference="3" causality="parameter" variability="fixed">
      <Real start="10.0" unit="kW/K"/>
    </ScalarVariable>
    <ScalarVariable name="t_out_c" valueReference="4" causality="output" variability="continuous">
      <Real start="25.0" unit="degC"/>
    </ScalarVariable>
  </ModelVariables>
</fmiModelDescription>
"""


class _GainFeedbackBlock(GreyBoxComponent):
  """Minimal Python grey-box that converts temperature error into corrective cooling power."""

  def __init__(self, setpoint_c: float = 30.0, gain_kw_k: float = 5.0) -> None:
    self.setpoint_c = setpoint_c
    self.gain_kw_k = gain_kw_k
    self._t_meas = 25.0
    self._q_cmd = 100.0

  @property
  def name(self) -> str:
    return "SimpleThermalFeedback"

  @property
  def input_ports(self) -> dict[str, str]:
    return {"t_meas_c": "degC"}

  @property
  def output_ports(self) -> dict[str, str]:
    return {"q_net_kw": "kW"}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._t_meas = 25.0
    self._q_cmd = 100.0

  def set_inputs(self, values: dict[str, float]) -> None:
    self._t_meas = values["t_meas_c"]

  def do_step(self, current_time: float, step_size: float) -> dict[str, float]:
    self._q_cmd = max(0.0, 100.0 - self.gain_kw_k * max(0.0, self._t_meas - self.setpoint_c))
    return {}

  def get_outputs(self) -> dict[str, float]:
    return {"q_net_kw": self._q_cmd}


def test_pdk_modules_load_all_views_and_evaluate_liberty():
  cdu_dir = ROOT / "packages/hvac-equipment/src/library/modules/coolant-distribution-unit"
  chiller_dir = ROOT / "packages/datacenter-reference/src/library/modules/water-cooled-chiller"
  ups_dir = ROOT / "packages/datacenter-reference/src/library/modules/ups-module"

  cdu = load_pdk_module(cdu_dir)
  assert cdu.views["lef"] is True
  assert cdu.views["symbol"] is True
  assert cdu.views["liberty"] is True
  assert cdu.liberty is not None
  ev_cdu = cdu.liberty.evaluate({"load_fraction": 0.7, "fws_supply_c": 24.0})
  assert ev_cdu.status == "calibrated-reference"
  # 2D midpoint between (0.6,22)=2.3, (0.6,26)=2.42, (0.8,22)=3.05, (0.8,26)=3.20 => avg=2.7425
  assert math.isclose(ev_cdu.value("approach_k"), 2.7425, rel_tol=1e-6)
  assert ev_cdu.outputs["approach_k"]["lower"] < ev_cdu.value("approach_k") < ev_cdu.outputs["approach_k"]["upper"]

  chiller = load_pdk_module(chiller_dir)
  assert chiller.views["liberty"] is True
  assert chiller.liberty is not None
  ev_ch = chiller.liberty.evaluate({"load_fraction": 0.625, "wet_bulb_c": 20.0, "chw_supply_c": 16.0})
  assert ev_ch.status == "calibrated-reference"
  # Midpoint in load_fraction between 0.50 (8.5, 9.8 -> 9.15) and 0.75 (8.2, 9.4 -> 8.80) => 8.975
  assert math.isclose(ev_ch.value("cop"), 8.975, rel_tol=1e-6)

  ups = load_pdk_module(ups_dir)
  assert ups.views["liberty"] is True
  assert ups.liberty is not None
  ev_ups = ups.liberty.evaluate({"load_fraction": 0.625})
  assert ev_ups.status == "calibrated-reference"
  assert math.isclose(ev_ups.value("efficiency"), 0.970, rel_tol=1e-6)


def test_liberty_never_extrapolates_silently_and_rejects_missing_inputs():
  chiller_dir = ROOT / "packages/datacenter-reference/src/library/modules/water-cooled-chiller"
  chiller = load_pdk_module(chiller_dir)
  assert chiller.liberty is not None

  # Out-of-range query (load_fraction=0.10 below 0.25 surge boundary) must return indeterminate.
  oor = chiller.liberty.evaluate({"load_fraction": 0.10, "wet_bulb_c": 20.0, "chw_supply_c": 14.0})
  assert oor.status == "indeterminate"
  assert "load_fraction" in oor.out_of_range_axes
  assert oor.outputs == {}
  with pytest.raises(PdkError):
    oor.value("cop")

  # Missing axis must return indeterminate.
  missing = chiller.liberty.evaluate({"load_fraction": 0.5, "wet_bulb_c": 20.0})
  assert missing.status == "indeterminate"
  assert missing.missing_axes == ("chw_supply_c",)

  # Explicit clamping marks extrapolated=True and clamped_axes.
  clamped = chiller.liberty.evaluate(
    {"load_fraction": 0.10, "wet_bulb_c": 20.0, "chw_supply_c": 14.0},
    allow_clamp=True,
  )
  assert clamped.extrapolated is True
  assert clamped.clamped_axes == ("load_fraction",)
  assert math.isclose(clamped.value("cop"), 6.7, rel_tol=1e-6)


def test_liberty_validation_rejects_malformed_tables():
  with pytest.raises(PdkError):
    parse_liberty_table({
      "schema_version": 1,
      "kind": "liberty-table",
      "model": "bad",
      "state": "assumed",
      "source": "test",
      "uncertainty_pct": 1.0,
      "axes": [{"name": "x", "unit": "1", "values": [1.0, 0.5]}],  # non-ascending
      "outputs": {"y": {"unit": "1", "values": [1.0, 2.0]}},
    })


def test_native_binary_fmi2_fmu_exact_analytical_response_and_cosim(tmp_path: Path):
  fmu_path = build_native_fmi2_fmu(
    output_fmu=tmp_path / "cdu_thermal_greybox.fmu",
    model_identifier="cdu_thermal_greybox",
    c_source=_FIRST_ORDER_THERMAL_C,
    model_description_xml=_FIRST_ORDER_THERMAL_XML,
    include_source=False,
  )

  desc = inspect_fmu(fmu_path)
  assert desc.fmi_version == "2.0"
  assert desc.model_name == "CduThermalGreyBox"
  assert desc.encrypted_ip is True  # binary-only grey-box, no C source exposed
  assert set(desc.inputs) == {"t_in_c", "q_kw"}
  assert set(desc.outputs) == {"t_out_c"}

  # 1. Open-loop step response verified against exact analytical exponential solution.
  with NativeFmi2Instance(fmu_path, "cdu_open_loop") as fmu:
    master = CoSimulationMaster()
    master.add_component("cdu", fmu, parameters={"tau_s": 20.0, "heat_cap_kw_k": 10.0})
    master.set_signal("cdu", "t_in_c", lambda _t: 25.0)
    master.set_signal("cdu", "q_kw", lambda _t: 100.0)
    result = master.run(start_time=0.0, stop_time=60.0, step_size=1.0)
    t_final = result.series("cdu", "t_out_c")[-1]
    expected = 35.0 + (25.0 - 35.0) * math.exp(-60.0 / 20.0)
    assert math.isclose(t_final, expected, abs_tol=1e-4)

  # 2. Closed-loop heterogeneous co-simulation: Native C FMU coupled to Python controller with 1-step delay.
  with NativeFmi2Instance(fmu_path, "cdu_closed_loop") as fmu:
    ctrl = _GainFeedbackBlock(setpoint_c=30.0, gain_kw_k=10.0)
    master = CoSimulationMaster()
    master.add_component("cdu", fmu, parameters={"tau_s": 10.0, "heat_cap_kw_k": 10.0})
    master.add_component("ctrl", ctrl)
    master.set_signal("cdu", "t_in_c", lambda _t: 25.0)
    master.connect("cdu", "t_out_c", "ctrl", "t_meas_c", delay_steps=1)
    master.connect("ctrl", "q_net_kw", "cdu", "q_kw", delay_steps=0)
    result = master.run(start_time=0.0, stop_time=80.0, step_size=1.0)
    # Equilibrium: t_out = 25 + (100 - 10*(t_out - 30))/10 => 2*t_out = 65 => t_out = 32.5 C
    assert math.isclose(result.series("cdu", "t_out_c")[-1], 32.5, abs_tol=0.05)
    assert result.component_metadata["cdu"]["kind"] == "native-fmi2-fmu"
    assert result.component_metadata["cdu"]["encrypted_ip"] is True


def test_cosim_master_rejects_unit_mismatch(tmp_path: Path):
  fmu_path = build_native_fmi2_fmu(
    output_fmu=tmp_path / "cdu_unit_check.fmu",
    model_identifier="cdu_thermal_greybox",
    c_source=_FIRST_ORDER_THERMAL_C,
    model_description_xml=_FIRST_ORDER_THERMAL_XML,
  )
  with NativeFmi2Instance(fmu_path, "cdu_u") as fmu:
    ctrl = _GainFeedbackBlock()
    master = CoSimulationMaster()
    master.add_component("cdu", fmu)
    master.add_component("ctrl", ctrl)
    with pytest.raises(FmiError, match="Unit mismatch"):
      # Connecting kW output to degC input must fail immediately!
      master.connect("ctrl", "q_net_kw", "cdu", "t_in_c")
