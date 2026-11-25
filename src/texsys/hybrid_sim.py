"""Domain-neutral SDL-to-CoSimulation compiler and extensible block factory registry."""

from __future__ import annotations

import bisect
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, Callable, Mapping

from texsys.evidence import canonical_digest
from texsys.fmi import CoSimulationMaster, CoSimulationResult, FmiError, GreyBoxComponent, NativeFmi2Instance
from texsys.formal import _load_json, check_sdl_sources, resolve_sdl_imports
from texsys.fsm import FsmGreyBox
from texsys.library import library_entries
from texsys.mpc import MpcGreyBox
from texsys.pdk import PdkModule, load_pdk_module
from texsys.project import inspect_project
from texsys.sdl_catalog import read_sdl_catalog


BlockFactory = Callable[[str, dict[str, float], PdkModule | None, dict[str, Any]], GreyBoxComponent]
_BLOCK_FACTORIES: dict[str, BlockFactory] = {}


class HybridSimError(ValueError):
  """Raised when compiling or executing an SDL hybrid control co-simulation fails."""


def register_block_factory(kind: str, factory: BlockFactory) -> None:
  """Register a named ``GreyBoxComponent`` factory for declarative hybrid compilation."""
  if not isinstance(kind, str) or not kind.strip():
    raise HybridSimError("Factory kind must be a non-empty string.")
  _BLOCK_FACTORIES[kind.strip()] = factory


def get_block_factory(kind: str) -> BlockFactory | None:
  return _BLOCK_FACTORIES.get(kind)


def registered_block_factories() -> tuple[str, ...]:
  return tuple(sorted(_BLOCK_FACTORIES))


class FirstOrderPlantGreyBox(GreyBoxComponent):
  """Generic domain-neutral first-order LTI plant: tau * dy/dt + y = offset + gain * u + dist_gain * d."""

  def __init__(
    self,
    *,
    tau_s: float = 20.0,
    gain: float = 1.0,
    disturbance_gain: float = 1.0,
    offset: float = 0.0,
    initial_output: float = 0.0,
    input_name: str = "command",
    disturbance_name: str = "disturbance",
    output_name: str = "output",
    input_unit: str = "1",
    disturbance_unit: str = "1",
    output_unit: str = "1",
  ) -> None:
    if tau_s <= 0.0:
      raise HybridSimError("first-order-plant requires tau_s > 0.")
    self.tau_s = float(tau_s)
    self.gain = float(gain)
    self.disturbance_gain = float(disturbance_gain)
    self.offset = float(offset)
    self.initial_output = float(initial_output)
    self._input_name = input_name
    self._dist_name = disturbance_name
    self._output_name = output_name
    self._input_unit = input_unit
    self._dist_unit = disturbance_unit
    self._output_unit = output_unit
    self._u = 0.0
    self._d = 0.0
    self._y = float(initial_output)

  @property
  def name(self) -> str:
    return "FirstOrderPlantGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {self._input_name: self._input_unit, self._dist_name: self._dist_unit}

  @property
  def output_ports(self) -> dict[str, str]:
    return {self._output_name: self._output_unit}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    if parameters:
      if "tau_s" in parameters:
        self.tau_s = float(parameters["tau_s"])
      if "gain" in parameters:
        self.gain = float(parameters["gain"])
      if "disturbance_gain" in parameters:
        self.disturbance_gain = float(parameters["disturbance_gain"])
      if "offset" in parameters:
        self.offset = float(parameters["offset"])
      if "initial_output" in parameters:
        self.initial_output = float(parameters["initial_output"])
    self._u = 0.0
    self._d = 0.0
    self._y = float(self.initial_output)

  def set_inputs(self, values: dict[str, float]) -> None:
    if self._input_name in values:
      self._u = float(values[self._input_name])
    if self._dist_name in values:
      self._d = float(values[self._dist_name])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    target = self.offset + self.gain * self._u + self.disturbance_gain * self._d
    decay = math.exp(-step_size / self.tau_s)
    self._y = target + (self._y - target) * decay
    return {"output": self._y}

  def get_outputs(self) -> dict[str, float]:
    return {self._output_name: self._y}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "first-order-plant", "tau_s": self.tau_s, "gain": self.gain}


def _build_fsm_block(_inst: str, params: dict[str, float], pdk: PdkModule | None, _behavior: dict[str, Any]) -> GreyBoxComponent:
  if pdk is None or pdk.fsm is None:
    raise HybridSimError("FSM factory requires a PDK module with a valid fsm asset.")
  return FsmGreyBox(pdk.fsm, parameter_overrides=params)


def _build_mpc_block(_inst: str, _params: dict[str, float], pdk: PdkModule | None, _behavior: dict[str, Any]) -> GreyBoxComponent:
  if pdk is None or pdk.mpc is None:
    raise HybridSimError("MPC factory requires a PDK module with a valid mpc-spec asset.")
  return MpcGreyBox(pdk.mpc)


def _build_fmu_block(inst: str, _params: dict[str, float], pdk: PdkModule | None, behavior: dict[str, Any]) -> GreyBoxComponent:
  if pdk is not None and pdk.fmu_path is not None:
    return NativeFmi2Instance(pdk.fmu_path, inst)
  fmu_ref = behavior.get("fmu_path")
  if isinstance(fmu_ref, str) and fmu_ref.strip():
    return NativeFmi2Instance(Path(fmu_ref), inst)
  raise HybridSimError(f"FMU block for {inst!r} requires a valid .fmu asset.")


def _build_first_order_plant(inst: str, params: dict[str, float], _pdk: PdkModule | None, behavior: dict[str, Any]) -> GreyBoxComponent:
  ports = behavior.get("ports", {})
  return FirstOrderPlantGreyBox(
    tau_s=params.get("tau_s", 20.0),
    gain=params.get("gain", 1.0),
    disturbance_gain=params.get("disturbance_gain", 1.0),
    offset=params.get("offset", 0.0),
    initial_output=params.get("initial_output", 0.0),
    input_name=str(ports.get("input", "command")),
    disturbance_name=str(ports.get("disturbance", "disturbance")),
    output_name=str(ports.get("output", "output")),
    input_unit=str(ports.get("input_unit", "1")),
    disturbance_unit=str(ports.get("disturbance_unit", "1")),
    output_unit=str(ports.get("output_unit", "1")),
  )


register_block_factory("fsm", _build_fsm_block)
register_block_factory("mpc", _build_mpc_block)
register_block_factory("fmu", _build_fmu_block)
register_block_factory("first-order-plant", _build_first_order_plant)


def _piecewise_signal(points: list[list[float]], interpolation: str) -> Callable[[float], float]:
  pts = sorted((float(t), float(v)) for t, v in points)
  ts = [p[0] for p in pts]

  def _eval(t: float) -> float:
    idx = max(0, bisect.bisect_right(ts, t) - 1)
    if interpolation == "hold" or idx == len(pts) - 1:
      return pts[idx][1]
    t0, y0 = pts[idx]
    t1, y1 = pts[idx + 1]
    if t1 <= t0:
      return y1
    return y0 + (y1 - y0) * (t - t0) / (t1 - t0)

  return _eval


@dataclass
class CompiledHybridSystem:
  root_name: str
  sdl_file: str
  model_digest: str
  master: CoSimulationMaster
  components: dict[str, GreyBoxComponent]
  control_config: dict[str, Any]

  def close(self) -> None:
    for comp in self.components.values():
      comp.close()

  def run(
    self,
    *,
    duration_s: float | None = None,
    step_size_s: float | None = None,
    step_mode: str | None = None,
  ) -> dict[str, Any]:
    cfg = self.control_config
    stop_t = float(duration_s if duration_s is not None else cfg.get("duration_s", 60.0))
    dt = float(step_size_s if step_size_s is not None else cfg.get("step_size_s", 1.0))
    mode = str(step_mode if step_mode is not None else cfg.get("step_mode", "jacobi"))
    try:
      sim_res: CoSimulationResult = self.master.run(start_time=0.0, stop_time=stop_t, step_size=dt, step_mode=mode)
    finally:
      self.close()

    assertions_out: list[dict[str, Any]] = []
    for item in cfg.get("assertions", []):
      var = item["variable"]
      op = item["operator"]
      limit = float(item["value"])
      cid, port = var.split(".", 1)
      series = sim_res.series(cid, port)
      if item.get("scope", "all") == "final":
        actual = float(series[-1])
        passed = (
          actual <= limit if op == "<="
          else actual >= limit if op == ">="
          else math.isclose(actual, limit, abs_tol=1e-4)
        )
      else:
        actual = max(series) if op == "<=" else min(series) if op == ">=" else float(series[-1])
        passed = (
          actual <= limit if op == "<="
          else actual >= limit if op == ">="
          else math.isclose(actual, limit, abs_tol=1e-4)
        )
      assertions_out.append({
        "variable": var,
        "operator": op,
        "limit": limit,
        "actual": round(actual, 6),
        "status": "pass" if passed else "fail",
      })

    status = "fail" if any(a["status"] == "fail" for a in assertions_out) else "pass"
    return {
      "schema_version": 1,
      "status": status,
      "root": self.root_name,
      "sdl_file": self.sdl_file,
      "model_digest": self.model_digest,
      "simulation": sim_res.as_dict(),
      "assertions": assertions_out,
    }


def _resolve_scalar_params(behavior_params: Mapping[str, Any], instance_params: Mapping[str, Any]) -> dict[str, float]:
  merged = {**behavior_params, **instance_params}
  out: dict[str, float] = {}
  for name, binding in merged.items():
    if isinstance(binding, dict) and binding.get("state") in {"known", "assumed"} and "value" in binding:
      out[name] = float(binding["value"])
  return out


def compile_sdl_hybrid_system(
  project_root: Path,
  *,
  sdl_file: str = "system.sdl.json",
  control_config: dict[str, Any] | Path | None = None,
  extra_factories: Mapping[str, BlockFactory] | None = None,
) -> CompiledHybridSystem:
  """Compile an SDL + PDK hybrid system graph into a runnable ``CoSimulationMaster``."""
  root = project_root.expanduser().resolve()
  info = inspect_project(root)
  if info is None:
    raise HybridSimError(f"Initialized texsys project required at {project_root}.")
  source_root = root / info.source
  catalog = read_sdl_catalog(source_root, root)
  if catalog.diagnostics:
    msgs = "; ".join(f"{d.rule}:{d.message}" for d in catalog.diagnostics)
    raise HybridSimError(f"Project SDL catalog has diagnostics: {msgs}")
  sdl_diags = check_sdl_sources(catalog.documents, info.source)
  if sdl_diags:
    msgs = "; ".join(f"{d.rule}:{d.message}" for d in sdl_diags)
    raise HybridSimError(f"SDL semantic check failed: {msgs}")

  if sdl_file not in catalog.documents:
    raise HybridSimError(f"SDL entry {sdl_file!r} not found in project catalog.")
  doc = catalog.documents[sdl_file]
  root_name = doc["root"]
  system = doc["components"][root_name]

  cfg: dict[str, Any] = {}
  if isinstance(control_config, Path):
    cfg = _load_json(control_config.expanduser().resolve().read_text(encoding="utf-8"))
  elif isinstance(control_config, dict):
    cfg = dict(control_config)
  if cfg:
    if cfg.get("kind") != "control-graph" or type(cfg.get("schema_version")) is not int or cfg["schema_version"] != 1:
      raise HybridSimError("control_config must have schema_version=1 and kind='control-graph'.")

  aliases, _ = resolve_sdl_imports(catalog.documents, library_entries(set(catalog.documents)), sdl_file)
  pdk_cache: dict[Path, PdkModule] = {}

  def _load_pdk_for_entry(entry_key: str) -> PdkModule | None:
    sdl_path = catalog.files.get(entry_key)
    if sdl_path is None:
      return None
    mod_dir = sdl_path.parent
    if not (mod_dir / "module.toml").is_file():
      return None
    if mod_dir not in pdk_cache:
      pdk_cache[mod_dir] = load_pdk_module(mod_dir)
    return pdk_cache[mod_dir]

  factories = {**_BLOCK_FACTORIES, **(extra_factories or {})}
  master = CoSimulationMaster()
  components: dict[str, GreyBoxComponent] = {}
  sample_overrides = cfg.get("sample_periods_s", {})
  param_overrides_cfg = cfg.get("parameters", {})

  for inst_id, inst_spec in sorted(system.get("instances", {}).items()):
    comp_ref = inst_spec["component"]
    pdk_mod: PdkModule | None = None
    if comp_ref in aliases:
      entry_key, comp_name = aliases[comp_ref]
      comp_def = catalog.documents[entry_key]["components"][comp_name]
      base_dir = catalog.files[entry_key].parent
      pdk_mod = _load_pdk_for_entry(entry_key)
    else:
      comp_def = doc["components"][comp_ref]
      base_dir = root

    behavior_decl = comp_def.get("behavior", {})
    ref = behavior_decl.get("reference", "")
    behavior_doc: dict[str, Any] = {}
    if isinstance(ref, str) and ref.strip():
      ref_path = (base_dir / ref).resolve()
      if ref_path.is_file() and ref_path.suffix == ".json":
        behavior_doc = _load_json(ref_path.read_text(encoding="utf-8"))

    params = _resolve_scalar_params(behavior_decl.get("parameters", {}), inst_spec.get("parameters", {}))
    if isinstance(param_overrides_cfg.get(inst_id), dict):
      params.update({k: float(v) for k, v in param_overrides_cfg[inst_id].items()})

    factory_key = behavior_doc.get("factory")
    if not factory_key:
      if pdk_mod is not None and pdk_mod.fsm is not None:
        factory_key = "fsm"
      elif pdk_mod is not None and pdk_mod.mpc is not None:
        factory_key = "mpc"
      elif pdk_mod is not None and pdk_mod.fmu_path is not None:
        factory_key = "fmu"
      elif behavior_doc.get("kind") in factories:
        factory_key = behavior_doc["kind"]
      elif behavior_doc.get("module") in factories:
        factory_key = behavior_doc["module"]

    if not factory_key or factory_key not in factories:
      raise HybridSimError(f"No hybrid block factory found for instance {inst_id!r} (component={comp_ref!r}, factory={factory_key!r}).")

    comp_obj = factories[factory_key](inst_id, params, pdk_mod, behavior_doc)
    sample_p = sample_overrides.get(inst_id, behavior_doc.get("sample_period_s"))
    if sample_p is None and pdk_mod is not None and pdk_mod.mpc is not None:
      sample_p = pdk_mod.mpc.sample_time_s
    master.add_component(inst_id, comp_obj, parameters=params, sample_period_s=sample_p)
    components[inst_id] = comp_obj

  delays = cfg.get("delays", {})
  for edge in system.get("connections", []):
    src_id, src_port = edge["from"].split(".", 1)
    dst_id, dst_port = edge["to"].split(".", 1)
    link_key = f"{edge['from']}->{edge['to']}"
    delay_steps = int(delays.get(link_key, 0))
    try:
      master.connect(src_id, src_port, dst_id, dst_port, delay_steps=delay_steps)
    except FmiError as error:
      raise HybridSimError(f"Failed wiring {link_key}: {error}") from error

  for sig_target, sig_spec in cfg.get("signals", {}).items():
    cid, port = sig_target.split(".", 1)
    fn = _piecewise_signal(sig_spec["points"], sig_spec.get("interpolation", "hold"))
    master.set_signal(cid, port, fn)

  digest = canonical_digest({
    "sdl": doc,
    "control_config": cfg,
    "components": {k: c.metadata() for k, c in sorted(components.items())},
  })
  return CompiledHybridSystem(
    root_name=root_name,
    sdl_file=sdl_file,
    model_digest=digest,
    master=master,
    components=components,
    control_config=cfg,
  )
