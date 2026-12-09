"""End-to-end tests for composite control strategies, multi-rate FMI (Integer/Boolean), SDL hybrid compilation, HVAC closed-loop, and AIDC MPC."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys

import pytest
from cli_process import ProjectCliRunner

from texsys.cli import app
from texsys.fmi import CoSimulationMaster, NativeFmi2Instance, build_native_fmi2_fmu
import texsys.hybrid_sim as hybrid_sim
from texsys.hybrid_sim import compile_sdl_hybrid_system
from texsys.mpc import parse_mpc_spec
from texsys.schemas import all_schemas, export_schemas


ROOT = Path(__file__).resolve().parents[1]
runner = ProjectCliRunner()


@pytest.fixture(scope="module", autouse=True)
def _isolate_ambient_domain_modules():
  before = set(sys.modules)
  factories_before = dict(hybrid_sim._BLOCK_FACTORIES)
  yield
  hybrid_sim._BLOCK_FACTORIES.clear()
  hybrid_sim._BLOCK_FACTORIES.update(factories_before)
  for name in list(sys.modules):
    if name not in before and name.startswith("texsys_"):
      sys.modules.pop(name, None)


_MIXED_FMI2_C = r"""
#include <stdlib.h>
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
  double temp_c;
  int mode_cmd;
  int enable_in;
  int alarm_out;
  int active_stage;
} MixedPlant;

fmi2Component fmi2Instantiate(fmi2String n, int t, fmi2String g, fmi2String r,
  const fmi2CallbackFunctions* fn, fmi2Boolean v, fmi2Boolean l) {
  (void)n;(void)t;(void)g;(void)r;(void)v;(void)l;
  MixedPlant* m = (MixedPlant*)fn->allocateMemory(1, sizeof(MixedPlant));
  if (!m) return NULL;
  m->cb = *fn;
  m->temp_c = 25.0;
  m->mode_cmd = 1;
  m->enable_in = 1;
  m->alarm_out = 0;
  m->active_stage = 1;
  return (fmi2Component)m;
}
int fmi2SetupExperiment(fmi2Component c, fmi2Boolean td, fmi2Real tol, fmi2Real s, fmi2Boolean sd, fmi2Real e) {
  (void)c;(void)td;(void)tol;(void)s;(void)sd;(void)e; return 0;
}
int fmi2EnterInitializationMode(fmi2Component c) { (void)c; return 0; }
int fmi2ExitInitializationMode(fmi2Component c) { (void)c; return 0; }
int fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 0) m->temp_c = val[i];
    else return 3;
  }
  return 0;
}
int fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 0) val[i] = m->temp_c;
    else return 3;
  }
  return 0;
}
int fmi2SetInteger(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Integer val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 1) m->mode_cmd = val[i];
    else return 3;
  }
  return 0;
}
int fmi2GetInteger(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Integer val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 4) val[i] = m->active_stage;
    else return 3;
  }
  return 0;
}
int fmi2SetBoolean(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Boolean val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 2) m->enable_in = val[i];
    else return 3;
  }
  return 0;
}
int fmi2GetBoolean(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Boolean val[]) {
  MixedPlant* m = (MixedPlant*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 3) val[i] = m->alarm_out;
    else return 3;
  }
  return 0;
}
int fmi2DoStep(fmi2Component c, fmi2Real tc, fmi2Real dt, fmi2Boolean noSet) {
  (void)tc;(void)noSet;
  MixedPlant* m = (MixedPlant*)c;
  m->active_stage = m->enable_in ? m->mode_cmd : 0;
  m->temp_c += (m->enable_in ? -0.4 * m->active_stage : 3.5) * dt;
  m->alarm_out = (m->temp_c > 32.0) ? 1 : 0;
  return 0;
}
int fmi2Terminate(fmi2Component c) { (void)c; return 0; }
void fmi2FreeInstance(fmi2Component c) { MixedPlant* m = (MixedPlant*)c; if (m) m->cb.freeMemory(m); }
"""

_MIXED_FMI2_XML = """<?xml version="1.0" encoding="UTF-8"?>
<fmiModelDescription fmiVersion="2.0" modelName="MixedDiscretePlant" guid="{texsys-mixed-fmi2-v1}">
  <CoSimulation modelIdentifier="mixed_discrete_plant" canHandleVariableCommunicationStepSize="true"/>
  <ModelVariables>
    <ScalarVariable name="temp_c" valueReference="0" causality="output" variability="continuous">
      <Real start="25.0" unit="degC"/>
    </ScalarVariable>
    <ScalarVariable name="mode_cmd" valueReference="1" causality="input" variability="discrete">
      <Integer start="1"/>
    </ScalarVariable>
    <ScalarVariable name="enable_in" valueReference="2" causality="input" variability="discrete">
      <Boolean start="true"/>
    </ScalarVariable>
    <ScalarVariable name="alarm_out" valueReference="3" causality="output" variability="discrete">
      <Boolean start="false"/>
    </ScalarVariable>
    <ScalarVariable name="active_stage" valueReference="4" causality="output" variability="discrete">
      <Integer start="1"/>
    </ScalarVariable>
  </ModelVariables>
</fmiModelDescription>
"""


def test_composite_control_strategies():
  from texsys_controls.pid import PidTuning
  from texsys_controls.strategies import (
    CascadePidController,
    FallbackMuxGreyBox,
    FeedforwardPidController,
    GainScheduledPidController,
    OverrideSelector,
    SplitRangeBand,
    SplitRangeController,
  )
  # 1. Cascade PID freezes outer integral when inner loop saturates
  outer_t = PidTuning(kp=0.5, ki=0.2, output_min=0.0, output_max=10.0, max_rate_per_s=5.0)
  inner_t = PidTuning(kp=1.0, ki=0.5, output_min=0.0, output_max=1.0, max_rate_per_s=1.0)
  cascade = CascadePidController(outer_t, inner_t, initial_outer=2.0, initial_inner=1.0)
  cascade.step(1.0, 40.0, 30.0, 0.0, 1.0)
  frozen_integral = cascade.outer._integral
  cascade.step(2.0, 45.0, 30.0, 0.0, 1.0)
  assert cascade.outer._integral <= frozen_integral + 1e-6

  # 2. Feedforward PID responds immediately to disturbance step
  ff_pid = FeedforwardPidController(
    PidTuning(kp=0.1, ki=0.01, output_min=0.0, output_max=1.0),
    ff_gain=0.4, ff_lead_s=0.0, ff_lag_s=1.0, disturbance_ref=0.5, initial_output=0.3,
  )
  u_ff = ff_pid.step(1.0, 25.0, 25.0, 1.0, 1.0)
  assert u_ff > 0.35  # Immediate feedforward boost despite zero feedback error

  # 3. Split-range controller
  sr = SplitRangeController([
    SplitRangeBand("econ_valve", 0.0, 0.6),
    SplitRangeBand("mech_valve", 0.4, 1.0),
  ])
  mid = sr.evaluate(0.5)
  assert math.isclose(mid["econ_valve"], 0.5 / 0.6, rel_tol=1e-6)
  assert math.isclose(mid["mech_valve"], 0.1 / 0.6, rel_tol=1e-6)

  # 4. Gain-scheduled PID bumpless transfer
  gs = GainScheduledPidController([
    (0.2, PidTuning(kp=0.1, ki=0.02, output_min=0.0, output_max=1.0)),
    (1.0, PidTuning(kp=0.5, ki=0.05, output_min=0.0, output_max=1.0)),
  ], initial_output=0.4)
  u1 = gs.step(1.0, 31.0, 30.0, 0.2, 1.0)
  u2 = gs.step(2.0, 31.0, 30.0, 1.0, 1.0)
  assert abs(u2 - u1) < 0.15  # Bumpless transfer without huge kp-jump spike

  # 5. Override selector & FallbackMux
  sel = OverrideSelector(mode="max", num_channels=2)
  assert sel.select([0.4, 0.85]) == (0.85, 1)

  mux = FallbackMuxGreyBox(safe_command=0.99)
  mux.initialize()
  mux.set_inputs({"interlock_trip": 0.0, "mpc_fallback": 0.0, "l1_command": 0.5, "l3_command": 0.3})
  assert mux.do_step(0.0, 1.0)["active_layer"] == 3
  mux.set_inputs({"interlock_trip": 0.0, "mpc_fallback": 1.0, "l1_command": 0.5, "l3_command": 0.3})
  assert mux.do_step(1.0, 1.0) == {"command": 0.5, "active_layer": 1, "events": [{"at_s": 1.0, "kind": "layer-switch", "from": 3, "to": 1}]}
  mux.set_inputs({"interlock_trip": 1.0, "mpc_fallback": 1.0, "l1_command": 0.5, "l3_command": 0.3})
  assert mux.do_step(2.0, 1.0)["command"] == 0.99


def test_native_fmi2_integer_boolean_and_multirate_gauss_seidel(tmp_path: Path):
  fmu_path = build_native_fmi2_fmu(
    output_fmu=tmp_path / "mixed_plant.fmu",
    model_identifier="mixed_discrete_plant",
    c_source=_MIXED_FMI2_C,
    model_description_xml=_MIXED_FMI2_XML,
  )
  with NativeFmi2Instance(fmu_path, "mixed") as fmu:
    master = CoSimulationMaster()
    master.add_component("plant", fmu, sample_period_s=2.0)
    master.set_signal("plant", "mode_cmd", lambda t: 3.0 if t >= 4.0 else 1.0)
    master.set_signal("plant", "enable_in", lambda t: 0.0 if t >= 8.0 else 1.0)
    res = master.run(start_time=0.0, stop_time=14.0, step_size=1.0, step_mode="gauss-seidel")
    # At t=0..3 mode=1, at t=4..7 mode=3, at t>=8 disabled (stage=0, temp rises -> alarm)
    assert 3.0 in res.series("plant", "active_stage")
    assert res.series("plant", "active_stage")[-1] == 0.0
    assert res.series("plant", "alarm_out")[-1] == 1.0


def test_compile_sdl_hybrid_system_end_to_end_and_parameter_change(tmp_path: Path):
  from texsys_controls.strategies import register_control_factories
  register_control_factories()
  proj = tmp_path / "hybrid-proj"
  (proj / "src").mkdir(parents=True)
  (proj / "assets").mkdir(parents=True)
  (proj / "build").mkdir(parents=True)
  (proj / "texsys.toml").write_text(
    'schema_version = 1\n\n[project]\nname = "hybrid-proj"\nversion = "0.1.0"\n\n'
    '[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n\n'
    f'[dependencies]\ncontrols = {{ path = "{ROOT / "packages/controls"}", version = "0.1.0" }}\n',
    encoding="utf-8",
  )
  (proj / "assets/plant.json").write_text(
    json.dumps({
      "kind": "first-order-plant",
      "ports": {"input": "command", "disturbance": "disturbance", "output": "output"},
    }),
    encoding="utf-8",
  )
  sdl = {
    "schema_version": 1,
    "root": "ClosedLoopPlant",
    "imports": {
      "PidCtrl": "@controls/library/modules/pid-controller/pid-controller.sdl.json",
    },
    "components": {
      "SimplePlant": {
        "ports": {
          "command": {"kind": "analog-command", "direction": "in", "max_connections": 1},
          "disturbance": {"kind": "analog-signal", "direction": "in", "max_connections": 1},
          "output": {"kind": "analog-signal", "direction": "out", "max_connections": 1},
        },
        "behavior": {
          "reference": "assets/plant.json",
          "state": "assumed",
          "source": "Generic test plant",
          "parameters": {
            "tau_s": {"value": 10.0, "unit": "s", "state": "assumed", "source": "test"},
            "gain": {"value": 20.0, "unit": "1", "state": "assumed", "source": "test"},
            "initial_output": {"value": 10.0, "unit": "1", "state": "assumed", "source": "test"},
          },
        },
      },
      "ClosedLoopPlant": {
        "instances": {
          "ctrl": {
            "component": "PidCtrl",
            "parameters": {
              "kp": {"value": 0.1, "unit": "1/K", "state": "assumed", "source": "test"},
              "ki": {"value": 0.04, "unit": "1/(K.s)", "state": "assumed", "source": "test"},
              "reverse_acting": {"value": 1, "unit": "1", "state": "assumed", "source": "test"},
            },
          },
          "plant": {"component": "SimplePlant"},
        },
        "connections": [
          {"from": "plant.output", "to": "ctrl.measurement"},
          {"from": "ctrl.command", "to": "plant.command"},
        ],
      },
    },
  }
  # Add reverse_acting parameter to PidCtrl? Wait: L009 checks declared params! So omit reverse_acting override and use negative setpoint error or positive kp on inverted plant!
  del sdl["components"]["ClosedLoopPlant"]["instances"]["ctrl"]["parameters"]["reverse_acting"]
  sdl["components"]["SimplePlant"]["behavior"]["parameters"]["gain"]["value"] = -20.0
  sdl["components"]["SimplePlant"]["behavior"]["parameters"]["offset"] = {"value": 30.0, "unit": "1", "state": "assumed", "source": "test"}
  sdl["components"]["SimplePlant"]["behavior"]["parameters"]["initial_output"]["value"] = 20.0

  sdl_path = proj / "src/system.sdl.json"
  sdl_path.write_text(json.dumps(sdl, indent=2), encoding="utf-8")

  assert runner.invoke(app, ["lock", "-p", str(proj)]).exit_code == 0
  assert runner.invoke(app, ["sync", "-p", str(proj)]).exit_code == 0

  ctrl_cfg = {
    "schema_version": 1,
    "kind": "control-graph",
    "duration_s": 60.0,
    "step_size_s": 1.0,
    "step_mode": "gauss-seidel",
    "delays": {"plant.output->ctrl.measurement": 1},
    "signals": {
      "ctrl.setpoint": {"interpolation": "hold", "points": [[0.0, 20.0]]},
      "plant.disturbance": {"interpolation": "hold", "points": [[0.0, 0.0], [10.0, 4.0]]},
    },
    "assertions": [
      {"variable": "plant.output", "operator": "<=", "value": 24.5, "scope": "all"},
      {"variable": "plant.output", "operator": "<=", "value": 21.0, "scope": "final"},
    ],
  }
  res1 = compile_sdl_hybrid_system(proj, control_config=ctrl_cfg).run()
  assert res1["status"] == "pass", res1

  ctrl_file = proj / "assets/run.control.json"
  ctrl_file.write_text(json.dumps(ctrl_cfg, indent=2), encoding="utf-8")
  r_cli = runner.invoke(app, ["sysda", "hybrid-sim", str(ctrl_file), "--json"])
  assert r_cli.exit_code == 0, r_cli.output
  assert json.loads(r_cli.output)["status"] == "pass"

  # Modify SDL parameter -> model_digest changes and trajectory updates
  sdl["components"]["ClosedLoopPlant"]["instances"]["ctrl"]["parameters"]["kp"]["value"] = 0.25
  sdl_path.write_text(json.dumps(sdl, indent=2), encoding="utf-8")
  res2 = compile_sdl_hybrid_system(proj, control_config=ctrl_cfg).run()
  assert res2["model_digest"] != res1["model_digest"]
  assert res2["simulation"]["trajectories"] != res1["simulation"]["trajectories"]


def test_hvac_dynamics_closed_loop_pid_and_mpc_conserve_energy():
  from texsys_hvac.dynamics.domain import compile_model
  from texsys_hvac.dynamics.scenario import load_scenario
  from texsys_hvac.dynamics.thermal import ThermalNetwork
  example = ROOT / "examples/hvac-dynamic-station"
  model = compile_model(example)
  for sc_name in ("closed-loop-pid", "closed-loop-mpc"):
    sc = load_scenario(example / f"assets/scenarios/{sc_name}.json", model)
    res = ThermalNetwork(model, sc).run()
    assert res["status"] == "pass", (sc_name, res["assertions"])
    assert res["checks"]["energy_residual_w"] < 0.1
    assert res["checks"]["integrated_energy_error_j"] < 1.0
    assert "controllers" in res


def test_hvac_dynamics_accepts_sdl_control_components(tmp_path: Path):
  from texsys_hvac.dynamics.domain import compile_model
  root = tmp_path / "station"
  shutil.copytree(ROOT / "examples/hvac-dynamic-station", root, ignore=shutil.ignore_patterns("build"))
  (root / "build").mkdir()
  (root / "assets/ctrl.json").write_text(json.dumps({"kind": "pid-controller"}), encoding="utf-8")
  sdl_path = root / "src/system.sdl.json"
  sdl = json.loads(sdl_path.read_text(encoding="utf-8"))
  sdl["components"]["LoopPid"] = {
    "ports": {
      "measurement": {"kind": "analog-signal", "direction": "in"},
      "command": {"kind": "analog-command", "direction": "out"},
    },
    "behavior": {
      "reference": "assets/ctrl.json",
      "state": "assumed",
      "source": "test",
      "parameters": {"kp": {"value": 0.1, "unit": "1/K", "state": "assumed", "source": "test"}},
    },
  }
  sdl["components"]["ColdStation"]["instances"]["PID-01"] = {"component": "LoopPid"}
  sdl_path.write_text(json.dumps(sdl, indent=2), encoding="utf-8")
  model = compile_model(root)
  assert len(model.control_components) == 1
  assert model.control_components[0].identity == "ColdStation.PID-01"


def test_aidc_cosim_runs_verified_outage_fsm_and_supervisory_mpc():
  from texsys_datacenter import cosim

  mpc_spec = parse_mpc_spec({
    "schema_version": 1,
    "kind": "mpc-spec",
    "model": "aidc-fws-precool-mpc",
    "state": "assumed",
    "source": "AIDC FWS buffer tank supervisory MPC",
    "sample_time_s": 10.0,
    "prediction_horizon": 4,
    "control_horizon": 3,
    "states": [
      {"name": "t_buf", "unit": "degC", "min": 14.0, "max": 35.0, "reference": 18.0, "weight": 0.5},
      {"name": "t_tcs", "unit": "degC", "min": 20.0, "max": 40.0, "reference": 32.0, "weight": 3.0},
    ],
    "controls": [
      {
        "name": "fws_setpoint_c",
        "unit": "degC",
        "min": 14.0,
        "max": 24.0,
        "rate_min": -2.0,
        "rate_max": 2.0,
        "nominal": 18.0,
        "delta_weight": 0.1,
      },
    ],
    "disturbances": [{"name": "q_it_mw", "unit": "MW", "nominal": 1.5}],
    "prediction_model": {
      "form": "linear-discrete-ss",
      "A": [[0.85, 0.1], [0.15, 0.8]],
      "B": [[0.15], [0.05]],
      "E": [[0.2], [0.9]],
      "c": [0.0, 0.0],
    },
    "fallback": {"mode": "safe-nominal", "safe_outputs": {"fws_setpoint_c": 18.0}},
  })
  plant = cosim.AidcPlantConfig(
    name="aidc-mpc-supervised",
    design_it_liquid_kw=1500.0,
    buffer_tank_volume_m3=55.0,
    fws_supply_setpoint_c=18.0,
    supervisory_mpc=mpc_spec,
  )
  outage = cosim.DynamicScenario(
    name="outage_with_mpc",
    description="Declared outage FSM + L3 MPC",
    duration_s=360.0,
    step_s=1.0,
    initial_load_fraction=0.9,
    outage_start_s=20.0,
    outage_duration_s=10.0,
    genset_sync_s=15.0,
    chiller_restart_delay_s=60.0,
    chiller_ramp_s=60.0,
  )
  res = cosim.run_aidc_cosim_scenario(plant, outage)
  assert res["status"] == "pass", res["failures"]
  assert res["outage_fsm"]["verification"]["status"] == "pass"
  assert res["outage_fsm"]["final_state"] == "genset-recovered"
  assert res["mpc_summary"]["solve_count"] > 10
  assert res["mpc_summary"]["fallback_count"] == 0


def test_sysda_cli_fsm_mpc_and_schema_export(tmp_path: Path):
  fsm_file = ROOT / "packages/controls/src/library/modules/equipment-mode-fsm/assets/fsm.json"
  mpc_file = ROOT / "packages/controls/src/library/modules/mpc-supervisor/assets/mpc.json"
  mmd_out = tmp_path / "equip.mmd"
  r_fsm = runner.invoke(app, ["sysda", "fsm-check", str(fsm_file), "--mermaid", str(mmd_out), "--json"])
  assert r_fsm.exit_code == 0, r_fsm.output
  assert json.loads(r_fsm.output)["status"] == "pass"
  assert mmd_out.is_file() and "stateDiagram-v2" in mmd_out.read_text(encoding="utf-8")

  r_mpc = runner.invoke(app, ["sysda", "mpc-check", str(mpc_file), "--json"])
  assert r_mpc.exit_code == 0, r_mpc.output
  assert json.loads(r_mpc.output)["status"] == "pass"

  schemas_dir = tmp_path / "schemas"
  written = export_schemas(schemas_dir)
  names = {p.name for p in written}
  assert {"fsm.schema.json", "control-graph.schema.json", "mpc.schema.json"} <= names
  assert set(all_schemas()) >= {"fsm.schema.json", "control-graph.schema.json", "mpc.schema.json"}
