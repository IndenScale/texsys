"""FMI 2.0 / 3.0 grey-box FMU loader, native C-ABI runner, and heterogeneous Co-Simulation Master.

Supports both:
- Standard binary ``.fmu`` archives (FMI 2.0 Co-Simulation C-ABI via ``ctypes``) for vendor IP
  without exposing internal PLC / control source code.
- Python grey-box components implementing ``GreyBoxComponent`` (e.g., PID controllers, thermal
  plants, staging state machines) coupled in the same time-domain co-simulation master.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
import ctypes
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
import math
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from typing import Any, Callable
import xml.etree.ElementTree as ET
import zipfile

from texsys.evidence import canonical_digest, file_digest


FMI2_OK = 0
FMI2_WARNING = 1
FMI2_DISCARD = 2
FMI2_ERROR = 3
FMI2_FATAL = 4
FMI2_CO_SIMULATION = 1
FMI2_FALSE = 0
FMI2_TRUE = 1


class FmiError(RuntimeError):
  """Raised when an FMU archive, native FMI call, or co-simulation topology fails."""


@dataclass(frozen=True)
class FmuVariable:
  name: str
  value_reference: int
  causality: str  # "input" | "output" | "parameter" | "local" | ...
  variability: str  # "continuous" | "discrete" | "fixed" | "tunable" | ...
  data_type: str  # "Real" | "Float64" | "Integer" | "Boolean" | "String"
  unit: str = ""
  start: float | int | bool | None = None
  description: str = ""


@dataclass(frozen=True)
class FmuDescription:
  path: Path
  archive_digest: str
  fmi_version: str
  model_name: str
  guid: str
  model_identifier: str
  co_simulation: bool
  variables: dict[str, FmuVariable]
  binary_entries: tuple[str, ...]
  encrypted_ip: bool = False

  @property
  def inputs(self) -> dict[str, FmuVariable]:
    return {k: v for k, v in self.variables.items() if v.causality == "input"}

  @property
  def outputs(self) -> dict[str, FmuVariable]:
    return {k: v for k, v in self.variables.items() if v.causality == "output"}

  @property
  def parameters(self) -> dict[str, FmuVariable]:
    return {k: v for k, v in self.variables.items() if v.causality == "parameter"}

  def summary(self) -> dict[str, Any]:
    return {
      "path": str(self.path),
      "archive_digest": self.archive_digest,
      "fmi_version": self.fmi_version,
      "model_name": self.model_name,
      "guid": self.guid,
      "model_identifier": self.model_identifier,
      "co_simulation": self.co_simulation,
      "inputs": {k: {"vr": v.value_reference, "unit": v.unit, "start": v.start} for k, v in self.inputs.items()},
      "outputs": {k: {"vr": v.value_reference, "unit": v.unit, "start": v.start} for k, v in self.outputs.items()},
      "parameters": {k: {"vr": v.value_reference, "unit": v.unit, "start": v.start} for k, v in self.parameters.items()},
      "binary_entries": list(self.binary_entries),
      "encrypted_ip": self.encrypted_ip,
    }


def _platform_binary_candidates(model_identifier: str) -> tuple[str, ...]:
  sys_name = platform.system().lower()
  machine = platform.machine().lower()
  if sys_name == "darwin":
    arch_tags = ["aarch64-darwin", "darwin64"] if machine in {"arm64", "aarch64"} else ["x86_64-darwin", "darwin64"]
    return tuple(f"binaries/{tag}/{model_identifier}.dylib" for tag in arch_tags)
  if sys_name == "linux":
    arch_tags = ["aarch64-linux", "linux64"] if machine in {"arm64", "aarch64"} else ["x86_64-linux", "linux64"]
    return tuple(f"binaries/{tag}/{model_identifier}.so" for tag in arch_tags)
  if sys_name == "windows":
    return (f"binaries/x86_64-windows/{model_identifier}.dll", f"binaries/win64/{model_identifier}.dll")
  return ()


def _safe_extract_zip(archive: zipfile.ZipFile, destination: Path) -> None:
  dest_resolved = destination.resolve()
  for member in archive.infolist():
    member_path = (dest_resolved / member.filename).resolve()
    if not str(member_path).startswith(str(dest_resolved)):
      raise FmiError(f"Unsafe archive entry path in FMU: {member.filename}")
  archive.extractall(dest_resolved)


def _parse_start(raw: str | None, data_type: str) -> float | int | bool | None:
  if raw is None:
    return None
  if data_type in {"Real", "Float64", "Float32"}:
    val = float(raw)
    if not math.isfinite(val):
      raise FmiError(f"Non-finite FMU start value: {raw}")
    return val
  if data_type in {"Integer", "Int32", "Int64"}:
    return int(raw)
  if data_type == "Boolean":
    return raw.strip().lower() in {"true", "1"}
  return None


def inspect_fmu(path: Path) -> FmuDescription:
  """Inspect a standard FMI 2.0 or 3.0 ``.fmu`` archive without executing native code."""
  file = path.expanduser().resolve()
  if not file.is_file():
    raise FmiError(f"FMU file not found: {path}")
  digest = file_digest(file)
  try:
    with zipfile.ZipFile(file, "r") as zf:
      names = zf.namelist()
      if "modelDescription.xml" not in names:
        raise FmiError(f"FMU archive is missing modelDescription.xml: {path}")
      xml_bytes = zf.read("modelDescription.xml")
  except zipfile.BadZipFile as error:
    raise FmiError(f"Invalid FMU ZIP archive: {path}") from error

  try:
    root = ET.fromstring(xml_bytes)
  except ET.ParseError as error:
    raise FmiError(f"Malformed modelDescription.xml in {path}: {error}") from error

  fmi_version = root.attrib.get("fmiVersion", "")
  if not (fmi_version.startswith("2.") or fmi_version.startswith("3.")):
    raise FmiError(f"Unsupported FMI version {fmi_version!r} in {path}.")
  model_name = root.attrib.get("modelName", "").strip()
  guid = root.attrib.get("guid") or root.attrib.get("instantiationToken") or ""
  if not model_name or not guid:
    raise FmiError("FMU modelDescription.xml requires modelName and guid/instantiationToken.")

  cs_node = root.find("CoSimulation")
  if cs_node is None:
    raise FmiError(f"FMU {model_name!r} does not declare a CoSimulation interface.")
  model_identifier = cs_node.attrib.get("modelIdentifier", "").strip()
  if not model_identifier:
    raise FmiError(f"FMU {model_name!r} CoSimulation element missing modelIdentifier.")

  variables: dict[str, FmuVariable] = {}
  mv_node = root.find("ModelVariables")
  if mv_node is not None:
    if fmi_version.startswith("2."):
      for elem in mv_node.findall("ScalarVariable"):
        vname = elem.attrib.get("name", "").strip()
        vr = int(elem.attrib["valueReference"])
        causality = elem.attrib.get("causality", "local")
        variability = elem.attrib.get("variability", "continuous")
        desc = elem.attrib.get("description", "")
        type_elem = next((c for c in elem if c.tag in {"Real", "Integer", "Boolean", "String"}), None)
        dtype = type_elem.tag if type_elem is not None else "Real"
        unit = type_elem.attrib.get("unit", "") if type_elem is not None else ""
        start = _parse_start(type_elem.attrib.get("start"), dtype) if type_elem is not None else None
        variables[vname] = FmuVariable(
          name=vname,
          value_reference=vr,
          causality=causality,
          variability=variability,
          data_type=dtype,
          unit=unit,
          start=start,
          description=desc,
        )
    else:
      for elem in mv_node:
        if elem.tag not in {"Float64", "Float32", "Int32", "Int64", "Boolean", "String"}:
          continue
        vname = elem.attrib.get("name", "").strip()
        vr = int(elem.attrib["valueReference"])
        causality = elem.attrib.get("causality", "local")
        variability = elem.attrib.get("variability", "continuous")
        unit = elem.attrib.get("unit", "")
        start = _parse_start(elem.attrib.get("start"), elem.tag)
        variables[vname] = FmuVariable(
          name=vname,
          value_reference=vr,
          causality=causality,
          variability=variability,
          data_type=elem.tag,
          unit=unit,
          start=start,
          description=elem.attrib.get("description", ""),
        )

  binary_entries = tuple(sorted(n for n in names if n.startswith("binaries/") and not n.endswith("/")))
  has_source = any(n.startswith("sources/") and not n.endswith("/") for n in names)
  return FmuDescription(
    path=file,
    archive_digest=digest,
    fmi_version=fmi_version,
    model_name=model_name,
    guid=guid,
    model_identifier=model_identifier,
    co_simulation=True,
    variables=variables,
    binary_entries=binary_entries,
    encrypted_ip=bool(binary_entries) and not has_source,
  )


class GreyBoxComponent(ABC):
  """Unified runtime interface for native binary FMUs and Python grey-box engineering models."""

  @property
  @abstractmethod
  def name(self) -> str:
    """Component type or model name."""

  @property
  @abstractmethod
  def input_ports(self) -> dict[str, str]:
    """Mapping of input port name -> engineering unit."""

  @property
  @abstractmethod
  def output_ports(self) -> dict[str, str]:
    """Mapping of output port name -> engineering unit."""

  @abstractmethod
  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    """Initialize internal states and parameter overrides."""

  @abstractmethod
  def set_inputs(self, values: dict[str, float]) -> None:
    """Apply input port values prior to advancing a step."""

  @abstractmethod
  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    """Advance internal state from ``current_time`` by ``step_size`` seconds."""

  @abstractmethod
  def get_outputs(self) -> dict[str, float]:
    """Read current output port values."""

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-greybox"}

  def close(self) -> None:
    """Release any native or temporary resources."""


# FMI 2.0 C callback prototypes (must stay referenced for instance lifetime).
_FMI2_LOGGER = ctypes.CFUNCTYPE(
  None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
)
_FMI2_ALLOC = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)
_FMI2_FREE = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
_FMI2_STEP_FINISHED = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int)


class _Fmi2CallbackFunctions(ctypes.Structure):
  _fields_ = [
    ("logger", _FMI2_LOGGER),
    ("allocateMemory", _FMI2_ALLOC),
    ("freeMemory", _FMI2_FREE),
    ("stepFinished", _FMI2_STEP_FINISHED),
    ("componentEnvironment", ctypes.c_void_p),
  ]


class NativeFmi2Instance(GreyBoxComponent):
  """Executes a compiled native binary FMI 2.0 Co-Simulation ``.fmu`` via ctypes C-ABI."""

  def __init__(self, fmu_path: Path, instance_name: str = "fmu_instance") -> None:
    self.description = inspect_fmu(fmu_path)
    if not self.description.fmi_version.startswith("2."):
      raise FmiError(f"NativeFmi2Instance requires FMI 2.0, got {self.description.fmi_version!r}.")
    self._instance_name = instance_name
    self._tmpdir = Path(tempfile.mkdtemp(prefix="texsys-fmu-"))
    self._lib: ctypes.CDLL | None = None
    self._component: ctypes.c_void_p | None = None
    self._allocated: dict[int, ctypes.Array[ctypes.c_char]] = {}
    self._logs: list[str] = []
    self._initialized = False

    with zipfile.ZipFile(self.description.path, "r") as zf:
      _safe_extract_zip(zf, self._tmpdir)

    candidates = _platform_binary_candidates(self.description.model_identifier)
    binary_path = next((self._tmpdir / rel for rel in candidates if (self._tmpdir / rel).is_file()), None)
    if binary_path is None:
      shutil.rmtree(self._tmpdir, ignore_errors=True)
      raise FmiError(
        f"No compatible native binary found in FMU {self.description.model_name!r} "
        f"for {platform.system()}/{platform.machine()} (checked {list(candidates)})."
      )

    self._lib = ctypes.CDLL(str(binary_path))
    self._bind_symbols()

    def _logger(_env: Any, inst: bytes, status: int, category: bytes, message: bytes) -> None:
      self._logs.append(f"[{status}] {inst.decode(errors='ignore')}:{category.decode(errors='ignore')} {message.decode(errors='ignore')}")

    def _alloc(nobj: int, size: int) -> int:
      buf = ctypes.create_string_buffer(max(1, nobj * size))
      addr = ctypes.addressof(buf)
      self._allocated[addr] = buf
      return addr

    def _free(ptr: int) -> None:
      self._allocated.pop(ptr, None)

    self._cb_logger = _FMI2_LOGGER(_logger)
    self._cb_alloc = _FMI2_ALLOC(_alloc)
    self._cb_free = _FMI2_FREE(_free)
    self._cb_step = _FMI2_STEP_FINISHED(lambda _env, _st: None)
    self._callbacks = _Fmi2CallbackFunctions(
      logger=self._cb_logger,
      allocateMemory=self._cb_alloc,
      freeMemory=self._cb_free,
      stepFinished=self._cb_step,
      componentEnvironment=None,
    )

    resource_uri = (self._tmpdir / "resources").resolve().as_uri().encode("utf-8")
    comp = self._lib.fmi2Instantiate(
      instance_name.encode("utf-8"),
      FMI2_CO_SIMULATION,
      self.description.guid.encode("utf-8"),
      resource_uri,
      ctypes.byref(self._callbacks),
      FMI2_FALSE,
      FMI2_FALSE,
    )
    if not comp:
      self.close()
      raise FmiError(f"fmi2Instantiate returned NULL for {self.description.model_name!r}.")
    self._component = ctypes.c_void_p(comp)

  def _bind_symbols(self) -> None:
    assert self._lib is not None
    c_vr_p = ctypes.POINTER(ctypes.c_uint32)
    c_real_p = ctypes.POINTER(ctypes.c_double)

    self._lib.fmi2Instantiate.argtypes = [
      ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p,
      ctypes.POINTER(_Fmi2CallbackFunctions), ctypes.c_int, ctypes.c_int,
    ]
    self._lib.fmi2Instantiate.restype = ctypes.c_void_p

    self._lib.fmi2SetupExperiment.argtypes = [
      ctypes.c_void_p, ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_int, ctypes.c_double,
    ]
    self._lib.fmi2SetupExperiment.restype = ctypes.c_int

    self._lib.fmi2EnterInitializationMode.argtypes = [ctypes.c_void_p]
    self._lib.fmi2EnterInitializationMode.restype = ctypes.c_int

    self._lib.fmi2ExitInitializationMode.argtypes = [ctypes.c_void_p]
    self._lib.fmi2ExitInitializationMode.restype = ctypes.c_int

    self._lib.fmi2SetReal.argtypes = [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_real_p]
    self._lib.fmi2SetReal.restype = ctypes.c_int

    self._lib.fmi2GetReal.argtypes = [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_real_p]
    self._lib.fmi2GetReal.restype = ctypes.c_int

    c_int_p = ctypes.POINTER(ctypes.c_int32)
    c_bool_p = ctypes.POINTER(ctypes.c_int)
    for sym, argtypes in (
      ("fmi2SetInteger", [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_int_p]),
      ("fmi2GetInteger", [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_int_p]),
      ("fmi2SetBoolean", [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_bool_p]),
      ("fmi2GetBoolean", [ctypes.c_void_p, c_vr_p, ctypes.c_size_t, c_bool_p]),
    ):
      fn = getattr(self._lib, sym, None)
      if fn is not None:
        fn.argtypes = argtypes
        fn.restype = ctypes.c_int

    self._lib.fmi2DoStep.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_int]
    self._lib.fmi2DoStep.restype = ctypes.c_int

    self._lib.fmi2Terminate.argtypes = [ctypes.c_void_p]
    self._lib.fmi2Terminate.restype = ctypes.c_int

    self._lib.fmi2FreeInstance.argtypes = [ctypes.c_void_p]
    self._lib.fmi2FreeInstance.restype = None

  def _check_status(self, status: int, op: str) -> None:
    if status not in {FMI2_OK, FMI2_WARNING}:
      raise FmiError(f"FMI 2.0 {op} failed on {self.description.model_name!r} with status={status}.")

  @property
  def name(self) -> str:
    return self.description.model_name

  @property
  def input_ports(self) -> dict[str, str]:
    return {k: v.unit for k, v in self.description.inputs.items()}

  @property
  def output_ports(self) -> dict[str, str]:
    return {k: v.unit for k, v in self.description.outputs.items()}

  def _set_reals(self, mapping: dict[str, float]) -> None:
    if not mapping:
      return
    assert self._lib is not None and self._component is not None
    real_vrs: list[int] = []
    real_vals: list[float] = []
    int_vrs: list[int] = []
    int_vals: list[int] = []
    bool_vrs: list[int] = []
    bool_vals: list[int] = []
    for var_name, val in mapping.items():
      if var_name not in self.description.variables:
        raise FmiError(f"Unknown FMU variable {var_name!r} on {self.name!r}.")
      var = self.description.variables[var_name]
      if var.data_type in {"Integer", "Int32", "Int64"}:
        int_vrs.append(var.value_reference)
        int_vals.append(int(round(float(val))))
      elif var.data_type == "Boolean":
        bool_vrs.append(var.value_reference)
        bool_vals.append(FMI2_TRUE if float(val) != 0.0 else FMI2_FALSE)
      else:
        real_vrs.append(var.value_reference)
        real_vals.append(float(val))
    if real_vrs:
      n = len(real_vrs)
      vr_arr = (ctypes.c_uint32 * n)(*real_vrs)
      val_arr = (ctypes.c_double * n)(*real_vals)
      self._check_status(self._lib.fmi2SetReal(self._component, vr_arr, n, val_arr), "fmi2SetReal")
    if int_vrs:
      fn = getattr(self._lib, "fmi2SetInteger", None)
      if fn is None:
        raise FmiError(f"FMU {self.name!r} declares Integer variables but binary lacks fmi2SetInteger.")
      n = len(int_vrs)
      vr_arr = (ctypes.c_uint32 * n)(*int_vrs)
      val_arr = (ctypes.c_int32 * n)(*int_vals)
      self._check_status(fn(self._component, vr_arr, n, val_arr), "fmi2SetInteger")
    if bool_vrs:
      fn = getattr(self._lib, "fmi2SetBoolean", None)
      if fn is None:
        raise FmiError(f"FMU {self.name!r} declares Boolean variables but binary lacks fmi2SetBoolean.")
      n = len(bool_vrs)
      vr_arr = (ctypes.c_uint32 * n)(*bool_vrs)
      val_arr = (ctypes.c_int * n)(*bool_vals)
      self._check_status(fn(self._component, vr_arr, n, val_arr), "fmi2SetBoolean")

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    assert self._lib is not None and self._component is not None
    self._check_status(
      self._lib.fmi2SetupExperiment(self._component, FMI2_FALSE, 0.0, float(start_time), FMI2_FALSE, 0.0),
      "fmi2SetupExperiment",
    )
    self._check_status(self._lib.fmi2EnterInitializationMode(self._component), "fmi2EnterInitializationMode")
    if parameters:
      self._set_reals(parameters)
    self._check_status(self._lib.fmi2ExitInitializationMode(self._component), "fmi2ExitInitializationMode")
    self._initialized = True

  def set_inputs(self, values: dict[str, float]) -> None:
    self._set_reals(values)

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    assert self._lib is not None and self._component is not None
    if not self._initialized:
      self.initialize(start_time=current_time)
    status = self._lib.fmi2DoStep(self._component, float(current_time), float(step_size), FMI2_TRUE)
    self._check_status(status, "fmi2DoStep")
    return {"fmi_status": status}

  def get_outputs(self) -> dict[str, float]:
    assert self._lib is not None and self._component is not None
    outs = list(self.description.outputs.values())
    if not outs:
      return {}
    result: dict[str, float] = {}
    reals = [v for v in outs if v.data_type in {"Real", "Float64", "Float32"}]
    ints = [v for v in outs if v.data_type in {"Integer", "Int32", "Int64"}]
    bools = [v for v in outs if v.data_type == "Boolean"]
    if reals:
      n = len(reals)
      vr_arr = (ctypes.c_uint32 * n)(*(v.value_reference for v in reals))
      val_arr = (ctypes.c_double * n)()
      self._check_status(self._lib.fmi2GetReal(self._component, vr_arr, n, val_arr), "fmi2GetReal")
      for i, var in enumerate(reals):
        result[var.name] = float(val_arr[i])
    if ints:
      fn = getattr(self._lib, "fmi2GetInteger", None)
      if fn is None:
        raise FmiError(f"FMU {self.name!r} declares Integer outputs but binary lacks fmi2GetInteger.")
      n = len(ints)
      vr_arr = (ctypes.c_uint32 * n)(*(v.value_reference for v in ints))
      val_arr = (ctypes.c_int32 * n)()
      self._check_status(fn(self._component, vr_arr, n, val_arr), "fmi2GetInteger")
      for i, var in enumerate(ints):
        result[var.name] = float(int(val_arr[i]))
    if bools:
      fn = getattr(self._lib, "fmi2GetBoolean", None)
      if fn is None:
        raise FmiError(f"FMU {self.name!r} declares Boolean outputs but binary lacks fmi2GetBoolean.")
      n = len(bools)
      vr_arr = (ctypes.c_uint32 * n)(*(v.value_reference for v in bools))
      val_arr = (ctypes.c_int * n)()
      self._check_status(fn(self._component, vr_arr, n, val_arr), "fmi2GetBoolean")
      for i, var in enumerate(bools):
        result[var.name] = 1.0 if int(val_arr[i]) != 0 else 0.0
    return result

  def metadata(self) -> dict[str, Any]:
    return {
      "name": self.name,
      "kind": "native-fmi2-fmu",
      "fmi_version": self.description.fmi_version,
      "guid": self.description.guid,
      "archive_digest": self.description.archive_digest,
      "encrypted_ip": self.description.encrypted_ip,
    }

  def close(self) -> None:
    if self._lib is not None and self._component is not None:
      try:
        if self._initialized:
          self._lib.fmi2Terminate(self._component)
      finally:
        self._lib.fmi2FreeInstance(self._component)
      self._component = None
    self._allocated.clear()
    shutil.rmtree(self._tmpdir, ignore_errors=True)

  def __enter__(self) -> NativeFmi2Instance:
    return self

  def __exit__(self, *_args: Any) -> None:
    self.close()


@dataclass(frozen=True)
class CoSimConnection:
  src_id: str
  src_port: str
  dst_id: str
  dst_port: str
  delay_steps: int = 0


@dataclass
class CoSimulationResult:
  status: str  # "pass" | "fail"
  start_time: float
  stop_time: float
  step_size: float
  times_s: list[float]
  trajectories: dict[str, dict[str, list[float]]]
  component_metadata: dict[str, dict[str, Any]]
  connections: list[dict[str, Any]]
  digest: str
  notes: list[str] = field(default_factory=list)
  event_log: list[dict[str, Any]] = field(default_factory=list)

  def series(self, component_id: str, port: str) -> list[float]:
    return self.trajectories[component_id][port]

  def as_dict(self) -> dict[str, Any]:
    return {
      "schema_version": 1,
      "status": self.status,
      "start_time": self.start_time,
      "stop_time": self.stop_time,
      "step_size": self.step_size,
      "times_s": self.times_s,
      "trajectories": self.trajectories,
      "component_metadata": self.component_metadata,
      "connections": self.connections,
      "digest": self.digest,
      "notes": self.notes,
      "event_log": self.event_log,
    }


class CoSimulationMaster:
  """Synchronous fixed-step and multi-rate heterogeneous co-simulation master."""

  def __init__(self) -> None:
    self._components: dict[str, GreyBoxComponent] = {}
    self._parameters: dict[str, dict[str, float]] = {}
    self._sample_periods: dict[str, float | None] = {}
    self._connections: list[CoSimConnection] = []
    self._signals: dict[tuple[str, str], Callable[[float], float]] = {}

  def add_component(
    self,
    instance_id: str,
    component: GreyBoxComponent,
    *,
    parameters: dict[str, float] | None = None,
    sample_period_s: float | None = None,
  ) -> None:
    if not instance_id or instance_id in self._components:
      raise FmiError(f"Duplicate or invalid co-simulation instance id: {instance_id!r}")
    if sample_period_s is not None:
      if type(sample_period_s) is bool or not math.isfinite(float(sample_period_s)) or float(sample_period_s) <= 0.0:
        raise FmiError(f"sample_period_s for {instance_id!r} must be a positive finite number.")
    self._components[instance_id] = component
    self._parameters[instance_id] = dict(parameters or {})
    self._sample_periods[instance_id] = float(sample_period_s) if sample_period_s is not None else None

  def connect(
    self,
    src_id: str,
    src_port: str,
    dst_id: str,
    dst_port: str,
    *,
    delay_steps: int = 0,
  ) -> None:
    if src_id not in self._components or dst_id not in self._components:
      raise FmiError(f"Unknown co-simulation component in connection {src_id}.{src_port} -> {dst_id}.{dst_port}")
    if delay_steps < 0:
      raise FmiError("Connection delay_steps must be non-negative.")
    src_units = self._components[src_id].output_ports
    dst_units = self._components[dst_id].input_ports
    if src_port not in src_units:
      raise FmiError(f"Component {src_id!r} has no output port {src_port!r}.")
    if dst_port not in dst_units:
      raise FmiError(f"Component {dst_id!r} has no input port {dst_port!r}.")
    su, du = src_units[src_port], dst_units[dst_port]
    if su and du and su != du:
      raise FmiError(f"Unit mismatch on {src_id}.{src_port} ({su}) -> {dst_id}.{dst_port} ({du}).")
    if any(c.dst_id == dst_id and c.dst_port == dst_port for c in self._connections):
      raise FmiError(f"Input port {dst_id}.{dst_port} already has a driver.")
    self._connections.append(CoSimConnection(src_id, src_port, dst_id, dst_port, delay_steps))

  def set_signal(self, dst_id: str, dst_port: str, fn: Callable[[float], float]) -> None:
    if dst_id not in self._components:
      raise FmiError(f"Unknown co-simulation component {dst_id!r}.")
    if dst_port not in self._components[dst_id].input_ports:
      raise FmiError(f"Component {dst_id!r} has no input port {dst_port!r}.")
    self._signals[(dst_id, dst_port)] = fn

  def _execution_order(self) -> list[str]:
    sorter: TopologicalSorter[str] = TopologicalSorter()
    for cid in self._components:
      sorter.add(cid)
    for conn in self._connections:
      if conn.delay_steps == 0 and conn.src_id != conn.dst_id:
        sorter.add(conn.dst_id, conn.src_id)
    try:
      return list(sorter.static_order())
    except CycleError:
      return list(self._components)

  def run(
    self,
    *,
    start_time: float = 0.0,
    stop_time: float,
    step_size: float,
    step_mode: str = "jacobi",
  ) -> CoSimulationResult:
    if step_size <= 0 or stop_time <= start_time:
      raise FmiError("Co-simulation requires positive step_size and stop_time > start_time.")
    if step_mode not in {"jacobi", "gauss-seidel"}:
      raise FmiError(f"Unsupported co-simulation step_mode: {step_mode!r}")
    for cid, period in self._sample_periods.items():
      if period is not None and period + 1e-12 < step_size:
        raise FmiError(f"Component {cid!r} sample_period_s ({period}) cannot be smaller than master step_size ({step_size}).")

    for cid, comp in self._components.items():
      comp.initialize(start_time=start_time, parameters=self._parameters[cid])

    latest_outputs: dict[str, dict[str, float]] = {
      cid: comp.get_outputs() for cid, comp in self._components.items()
    }
    # Initialize delay queues with initial t=0 outputs so delayed links are well-defined.
    delay_queues: dict[CoSimConnection, deque[float]] = {}
    for conn in self._connections:
      init_val = float(latest_outputs[conn.src_id][conn.src_port])
      delay_queues[conn] = deque([init_val] * (conn.delay_steps + 1), maxlen=conn.delay_steps + 1)

    trajectories: dict[str, dict[str, list[float]]] = {
      cid: {port: [round(float(val), 6)] for port, val in outs.items()}
      for cid, outs in latest_outputs.items()
    }
    times_s: list[float] = [round(float(start_time), 6)]
    event_log: list[dict[str, Any]] = []
    next_tick: dict[str, float] = {cid: float(start_time) for cid in self._components}
    order = self._execution_order() if step_mode == "gauss-seidel" else list(self._components)

    num_steps = int(round((stop_time - start_time) / step_size))
    t = float(start_time)
    for _ in range(num_steps):
      if step_mode == "jacobi":
        due = {
          cid: (self._sample_periods[cid] is None or t + 1e-9 >= next_tick[cid])
          for cid in self._components
        }
        # Gather inputs for every component from external signals and delay buffers (Jacobi exchange).
        for cid, comp in self._components.items():
          if not due[cid]:
            continue
          in_values: dict[str, float] = {}
          for port in comp.input_ports:
            if (cid, port) in self._signals:
              in_values[port] = float(self._signals[(cid, port)](t))
          for conn in self._connections:
            if conn.dst_id == cid:
              in_values[conn.dst_port] = float(delay_queues[conn][0])
          if in_values:
            comp.set_inputs(in_values)

        # Advance due components (multi-rate ZOH between sample ticks).
        for cid, comp in self._components.items():
          if not due[cid]:
            continue
          period = self._sample_periods[cid]
          dt_comp = step_size if period is None else period
          step_ret = comp.do_step(t, dt_comp)
          if isinstance(step_ret, dict) and step_ret.get("events"):
            for ev in step_ret["events"]:
              event_log.append({"component": cid, **ev})
          if period is not None:
            next_tick[cid] = round(next_tick[cid] + period, 9)

        t = round(t + step_size, 9)
        times_s.append(round(t, 6))

        for cid, comp in self._components.items():
          if due[cid]:
            latest_outputs[cid] = comp.get_outputs()
          for port, val in latest_outputs[cid].items():
            trajectories[cid][port].append(round(float(val), 6))

        for conn in self._connections:
          delay_queues[conn].append(float(latest_outputs[conn.src_id][conn.src_port]))
      else:
        # Gauss-Seidel topological stepping: zero-delay upstream outputs propagate within the same step.
        executed: set[str] = set()
        for cid in order:
          comp = self._components[cid]
          period = self._sample_periods[cid]
          is_due = period is None or t + 1e-9 >= next_tick[cid]
          if not is_due:
            continue
          in_values = {}
          for port in comp.input_ports:
            if (cid, port) in self._signals:
              in_values[port] = float(self._signals[(cid, port)](t))
          for conn in self._connections:
            if conn.dst_id == cid:
              if conn.delay_steps == 0 and conn.src_id in executed:
                in_values[conn.dst_port] = float(latest_outputs[conn.src_id][conn.src_port])
              else:
                in_values[conn.dst_port] = float(delay_queues[conn][0])
          if in_values:
            comp.set_inputs(in_values)
          dt_comp = step_size if period is None else period
          step_ret = comp.do_step(t, dt_comp)
          if isinstance(step_ret, dict) and step_ret.get("events"):
            for ev in step_ret["events"]:
              event_log.append({"component": cid, **ev})
          if period is not None:
            next_tick[cid] = round(next_tick[cid] + period, 9)
          latest_outputs[cid] = comp.get_outputs()
          executed.add(cid)

        t = round(t + step_size, 9)
        times_s.append(round(t, 6))
        for cid in self._components:
          for port, val in latest_outputs[cid].items():
            trajectories[cid][port].append(round(float(val), 6))
        for conn in self._connections:
          delay_queues[conn].append(float(latest_outputs[conn.src_id][conn.src_port]))

    meta = {
      cid: {
        **comp.metadata(),
        **({"sample_period_s": self._sample_periods[cid]} if self._sample_periods[cid] is not None else {}),
      }
      for cid, comp in sorted(self._components.items())
    }
    conn_records = [
      {
        "from": f"{c.src_id}.{c.src_port}",
        "to": f"{c.dst_id}.{c.dst_port}",
        "delay_steps": c.delay_steps,
      }
      for c in self._connections
    ]
    digest = canonical_digest({
      "start_time": start_time,
      "stop_time": stop_time,
      "step_size": step_size,
      "step_mode": step_mode,
      "components": meta,
      "connections": conn_records,
      "final_outputs": {cid: {p: s[-1] for p, s in ports.items()} for cid, ports in trajectories.items()},
    })
    return CoSimulationResult(
      status="pass",
      start_time=start_time,
      stop_time=stop_time,
      step_size=step_size,
      times_s=times_s,
      trajectories=trajectories,
      component_metadata=meta,
      connections=conn_records,
      digest=digest,
      notes=[f"step_mode={step_mode}"],
      event_log=event_log,
    )


def build_native_fmi2_fmu(
  *,
  output_fmu: Path,
  model_identifier: str,
  c_source: str,
  model_description_xml: str,
  include_source: bool = False,
) -> Path:
  """Compile a C FMI 2.0 Co-Simulation model into a platform-native ``.fmu`` ZIP archive.

  Useful for building black-box/encrypted-IP reference FMUs in CI and verification suites
  without committing platform binaries to Git.
  """
  compiler = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
  if compiler is None:
    raise FmiError("No C compiler (cc/clang/gcc) available to build native FMI 2.0 FMU.")

  sys_name = platform.system().lower()
  machine = platform.machine().lower()
  if sys_name == "darwin":
    bin_rel = f"binaries/{'aarch64-darwin' if machine in {'arm64', 'aarch64'} else 'x86_64-darwin'}/{model_identifier}.dylib"
    shared_flags = ["-dynamiclib", "-fPIC", "-O2"]
  elif sys_name == "linux":
    bin_rel = f"binaries/{'aarch64-linux' if machine in {'arm64', 'aarch64'} else 'x86_64-linux'}/{model_identifier}.so"
    shared_flags = ["-shared", "-fPIC", "-O2"]
  else:
    raise FmiError(f"Unsupported platform for native FMU build: {sys_name}")

  with tempfile.TemporaryDirectory(prefix="texsys-fmu-build-") as tmp:
    tmp_path = Path(tmp)
    src_file = tmp_path / f"{model_identifier}.c"
    bin_file = tmp_path / Path(bin_rel).name
    src_file.write_text(c_source, encoding="utf-8")
    proc = subprocess.run(
      [compiler, *shared_flags, str(src_file), "-o", str(bin_file), "-lm"],
      capture_output=True,
      text=True,
      check=False,
    )
    if proc.returncode != 0:
      raise FmiError(f"Native FMU compilation failed: {proc.stderr.strip()}")

    out = output_fmu.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
      zf.writestr("modelDescription.xml", model_description_xml)
      zf.write(bin_file, arcname=bin_rel)
      if include_source:
        zf.writestr(f"sources/{model_identifier}.c", c_source)
    return out


_REF_THERMAL_LAG_C = r"""
#include <stdlib.h>
#include <math.h>
typedef void* fmi2Component;
typedef void* fmi2ComponentEnvironment;
typedef unsigned int fmi2ValueReference;
typedef double fmi2Real;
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
  double t_in, q_kw, tau_s, heat_cap_kw_k, t_out;
} ThermalLagModel;
fmi2Component fmi2Instantiate(fmi2String n, int t, fmi2String g, fmi2String r,
  const fmi2CallbackFunctions* fn, fmi2Boolean v, fmi2Boolean l) {
  (void)n;(void)t;(void)g;(void)r;(void)v;(void)l;
  ThermalLagModel* m = (ThermalLagModel*)fn->allocateMemory(1, sizeof(ThermalLagModel));
  if (!m) return NULL;
  m->cb = *fn; m->t_in = 25.0; m->q_kw = 0.0; m->tau_s = 20.0; m->heat_cap_kw_k = 10.0; m->t_out = 25.0;
  return (fmi2Component)m;
}
int fmi2SetupExperiment(fmi2Component c, fmi2Boolean td, fmi2Real tol, fmi2Real s, fmi2Boolean sd, fmi2Real e) {
  (void)c;(void)td;(void)tol;(void)s;(void)sd;(void)e; return 0;
}
int fmi2EnterInitializationMode(fmi2Component c) { (void)c; return 0; }
int fmi2ExitInitializationMode(fmi2Component c) { (void)c; return 0; }
int fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real val[]) {
  ThermalLagModel* m = (ThermalLagModel*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 0) m->t_in = val[i];
    else if (vr[i] == 1) m->q_kw = val[i];
    else if (vr[i] == 2) m->tau_s = val[i];
    else if (vr[i] == 3) m->heat_cap_kw_k = val[i];
    else if (vr[i] == 4) m->t_out = val[i];
    else return 3;
  }
  return 0;
}
int fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real val[]) {
  ThermalLagModel* m = (ThermalLagModel*)c;
  for (size_t i = 0; i < nvr; ++i) {
    if (vr[i] == 0) val[i] = m->t_in;
    else if (vr[i] == 1) val[i] = m->q_kw;
    else if (vr[i] == 2) val[i] = m->tau_s;
    else if (vr[i] == 3) val[i] = m->heat_cap_kw_k;
    else if (vr[i] == 4) val[i] = m->t_out;
    else return 3;
  }
  return 0;
}
int fmi2DoStep(fmi2Component c, fmi2Real tc, fmi2Real dt, fmi2Boolean noSet) {
  (void)tc;(void)noSet;
  ThermalLagModel* m = (ThermalLagModel*)c;
  if (m->tau_s <= 0.0 || m->heat_cap_kw_k <= 0.0) return 3;
  double t_target = m->t_in + m->q_kw / m->heat_cap_kw_k;
  m->t_out = t_target + (m->t_out - t_target) * exp(-dt / m->tau_s);
  return 0;
}
int fmi2Terminate(fmi2Component c) { (void)c; return 0; }
void fmi2FreeInstance(fmi2Component c) { ThermalLagModel* m = (ThermalLagModel*)c; if (m) m->cb.freeMemory(m); }
"""

_REF_THERMAL_LAG_XML = """<?xml version="1.0" encoding="UTF-8"?>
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


def build_reference_thermal_lag_fmu(output_fmu: Path, *, include_source: bool = False) -> Path:
  """Build a standards-compliant binary FMI 2.0 first-order thermal-lag CDU reference FMU."""
  return build_native_fmi2_fmu(
    output_fmu=output_fmu,
    model_identifier="cdu_thermal_greybox",
    c_source=_REF_THERMAL_LAG_C,
    model_description_xml=_REF_THERMAL_LAG_XML,
    include_source=include_source,
  )
