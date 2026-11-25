"""Domain-neutral declarative hybrid finite state machine (FSM) IR, formal verifier, and runtime."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from texsys.evidence import canonical_digest
from texsys.fmi import GreyBoxComponent
from texsys.formal import _load_json


VALID_FSM_STATES = {"known", "calibrated-reference", "assumed"}
VALID_PORT_TYPES = {"real", "integer", "boolean"}
VALID_COMPARE_OPS = {"<", "<=", ">", ">=", "==", "!="}
VALID_QUALITIES = {"good", "bad", "stale"}


class FsmError(ValueError):
  """Raised when a declarative FSM contract is structurally malformed."""


def _is_finite_number(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _non_empty_str(value: Any, label: str) -> str:
  if not isinstance(value, str) or not value.strip():
    raise FsmError(f"{label} must be a non-empty string.")
  return value.strip()


def _coerce_port_value(value: Any, data_type: str, label: str) -> float | int | bool:
  if data_type == "boolean":
    if type(value) is bool:
      return value
    if type(value) in (int, float) and value in (0, 1, 0.0, 1.0):
      return bool(value)
    raise FsmError(f"{label}: boolean value must be bool or 0/1.")
  if data_type == "integer":
    if type(value) is bool or not _is_finite_number(value) or float(value) != int(float(value)):
      raise FsmError(f"{label}: integer value must be a finite integer.")
    return int(float(value))
  if type(value) is bool or not _is_finite_number(value):
    raise FsmError(f"{label}: real value must be a finite number.")
  return float(value)


def _as_float_value(value: float | int | bool) -> float:
  if type(value) is bool:
    return 1.0 if value else 0.0
  return float(value)


@dataclass(frozen=True)
class FsmPortSpec:
  name: str
  unit: str
  data_type: str = "real"
  default: float | int | bool = 0.0


@dataclass(frozen=True)
class FsmParameterSpec:
  name: str
  value: float
  unit: str
  state: str
  source: str


@dataclass(frozen=True)
class FsmStateSpec:
  name: str
  index: int
  min_dwell_s: float = 0.0
  max_dwell_s: float | None = None
  is_terminal: bool = False
  is_fail_safe: bool = False
  outputs: Mapping[str, float | int | bool] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class FsmTransitionSpec:
  id: str
  sources: tuple[str, ...]
  target: str
  priority: int = 0
  preemptive: bool = False
  after_s: float | str | None = None
  debounce_s: float | str = 0.0
  guard: dict[str, Any] | None = None
  actions: Mapping[str, float | int | bool] = field(default_factory=lambda: MappingProxyType({}))
  reason: str = ""


@dataclass(frozen=True)
class FsmInvariantSpec:
  id: str
  description: str
  condition: dict[str, Any]


@dataclass(frozen=True)
class FsmDiagnostic:
  rule: str
  status: str  # "fail" | "warning"
  message: str
  object: str | None = None

  def as_dict(self) -> dict[str, Any]:
    return {
      "rule": self.rule,
      "status": self.status,
      "object": self.object,
      "message": self.message,
    }


@dataclass(frozen=True)
class FsmVerificationReport:
  status: str  # "pass" | "fail"
  model: str
  digest: str
  diagnostics: tuple[FsmDiagnostic, ...]
  reachable_states: tuple[str, ...]
  deadlocked_states: tuple[str, ...]
  fail_safe_reachable: bool

  def as_dict(self) -> dict[str, Any]:
    return {
      "status": self.status,
      "model": self.model,
      "digest": self.digest,
      "reachable_states": list(self.reachable_states),
      "deadlocked_states": list(self.deadlocked_states),
      "fail_safe_reachable": self.fail_safe_reachable,
      "diagnostics": [d.as_dict() for d in self.diagnostics],
    }


@dataclass(frozen=True)
class FsmSpec:
  model: str
  state: str
  source: str
  safety_critical: bool
  initial_state: str
  fail_safe_state: str | None
  inputs: Mapping[str, FsmPortSpec]
  outputs: Mapping[str, FsmPortSpec]
  parameters: Mapping[str, FsmParameterSpec]
  states: Mapping[str, FsmStateSpec]
  transitions: tuple[FsmTransitionSpec, ...]
  safety_invariants: tuple[FsmInvariantSpec, ...]
  digest: str
  raw: dict[str, Any]

  def parameter_values(self, overrides: Mapping[str, float] | None = None) -> dict[str, float]:
    values = {k: p.value for k, p in self.parameters.items()}
    if overrides:
      for key, val in overrides.items():
        if key not in values:
          raise FsmError(f"Unknown FSM parameter override: {key!r}")
        if type(val) is bool or not _is_finite_number(val):
          raise FsmError(f"FSM parameter {key!r} must be a finite number.")
        values[key] = float(val)
    return values

  def summary(self) -> dict[str, Any]:
    return {
      "model": self.model,
      "state": self.state,
      "source": self.source,
      "safety_critical": self.safety_critical,
      "initial_state": self.initial_state,
      "fail_safe_state": self.fail_safe_state,
      "state_count": len(self.states),
      "transition_count": len(self.transitions),
      "inputs": list(self.inputs),
      "outputs": list(self.outputs),
      "parameters": list(self.parameters),
      "digest": self.digest,
    }


def _validate_ast_shape(node: Any, label: str) -> None:
  if not isinstance(node, dict) or not node:
    raise FsmError(f"{label}: guard/invariant node must be a non-empty object.")
  if "all" in node or "any" in node:
    key = "all" if "all" in node else "any"
    if set(node) != {key} or not isinstance(node[key], list) or not node[key]:
      raise FsmError(f"{label}: '{key}' node requires a non-empty list.")
    for idx, child in enumerate(node[key]):
      _validate_ast_shape(child, f"{label}.{key}[{idx}]")
    return
  if "not" in node:
    if set(node) != {"not"}:
      raise FsmError(f"{label}: 'not' node cannot contain extra keys.")
    _validate_ast_shape(node["not"], f"{label}.not")
    return
  if "quality" in node:
    if set(node) != {"quality", "op", "value"}:
      raise FsmError(f"{label}: quality node requires quality, op, value.")
    _non_empty_str(node["quality"], f"{label}.quality")
    if node["op"] not in {"==", "!="}:
      raise FsmError(f"{label}: quality op must be '==' or '!='.")
    if node["value"] not in VALID_QUALITIES:
      raise FsmError(f"{label}: quality value must be one of {sorted(VALID_QUALITIES)}.")
    return
  if "var" in node:
    if set(node) != {"var", "op", "value"}:
      raise FsmError(f"{label}: comparison node requires var, op, value.")
    _non_empty_str(node["var"], f"{label}.var")
    if node["op"] not in VALID_COMPARE_OPS:
      raise FsmError(f"{label}: unsupported comparison operator {node['op']!r}.")
    rhs = node["value"]
    if isinstance(rhs, dict):
      if set(rhs) not in ({"param"}, {"var"}):
        raise FsmError(f"{label}: dynamic RHS must be {{'param': ...}} or {{'var': ...}}.")
      key = "param" if "param" in rhs else "var"
      _non_empty_str(rhs[key], f"{label}.value.{key}")
    elif type(rhs) is not bool and not _is_finite_number(rhs):
      raise FsmError(f"{label}: RHS literal must be a finite number or bool.")
    return
  raise FsmError(f"{label}: unrecognized guard AST node keys {sorted(node)}.")


def _parse_ports(raw: Any, label: str) -> dict[str, FsmPortSpec]:
  if raw is None:
    return {}
  if not isinstance(raw, list):
    raise FsmError(f"{label} must be a list of port specifications.")
  ports: dict[str, FsmPortSpec] = {}
  for idx, item in enumerate(raw):
    if not isinstance(item, dict):
      raise FsmError(f"{label}[{idx}] must be an object.")
    name = _non_empty_str(item.get("name"), f"{label}[{idx}].name")
    if name in ports:
      raise FsmError(f"Duplicate FSM port {name!r} in {label}.")
    unit = _non_empty_str(item.get("unit", "1"), f"{label}[{idx}].unit")
    dtype = item.get("type", "real")
    if dtype not in VALID_PORT_TYPES:
      raise FsmError(f"{label}.{name}: unsupported port type {dtype!r}.")
    default_raw = item.get("default", False if dtype == "boolean" else 0)
    default_val = _coerce_port_value(default_raw, dtype, f"{label}.{name}.default")
    ports[name] = FsmPortSpec(name=name, unit=unit, data_type=dtype, default=default_val)
  return ports


def _parse_time_expr(value: Any, label: str, *, allow_none: bool = False) -> float | str | None:
  if value is None:
    if allow_none:
      return None
    return 0.0
  if isinstance(value, str):
    return _non_empty_str(value, label)
  if type(value) is bool or not _is_finite_number(value) or float(value) < 0.0:
    raise FsmError(f"{label} must be a non-negative finite number or parameter reference.")
  return float(value)


def parse_fsm_spec(payload: dict[str, Any]) -> FsmSpec:
  """Validate structural schema and build an immutable ``FsmSpec``."""
  if not isinstance(payload, dict):
    raise FsmError("FSM payload must be a JSON object.")
  if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
    raise FsmError("FSM schema_version must be 1.")
  if payload.get("kind") != "fsm":
    raise FsmError("FSM asset kind must be 'fsm'.")
  model = _non_empty_str(payload.get("model"), "model")
  state = payload.get("state")
  if state not in VALID_FSM_STATES:
    raise FsmError(f"FSM state must be one of {sorted(VALID_FSM_STATES)}.")
  source = _non_empty_str(payload.get("source"), "source")
  safety_critical = payload.get("safety_critical", False)
  if type(safety_critical) is not bool:
    raise FsmError("safety_critical must be a boolean.")
  initial_state = _non_empty_str(payload.get("initial_state"), "initial_state")
  raw_fs = payload.get("fail_safe_state")
  fail_safe_state = _non_empty_str(raw_fs, "fail_safe_state") if raw_fs is not None else None

  inputs = _parse_ports(payload.get("inputs", []), "inputs")
  outputs = _parse_ports(payload.get("outputs", []), "outputs")

  raw_params = payload.get("parameters", {})
  if not isinstance(raw_params, dict):
    raise FsmError("parameters must be an object.")
  parameters: dict[str, FsmParameterSpec] = {}
  for pname, pspec in raw_params.items():
    _non_empty_str(pname, "parameter name")
    if not isinstance(pspec, dict):
      raise FsmError(f"parameters.{pname} must be an object.")
    pstate = pspec.get("state")
    if pstate not in {"known", "assumed"}:
      raise FsmError(f"parameters.{pname}: executable FSM requires 'known' or 'assumed' state.")
    pval = pspec.get("value")
    if type(pval) is bool or not _is_finite_number(pval):
      raise FsmError(f"parameters.{pname}.value must be a finite number.")
    punit = _non_empty_str(pspec.get("unit"), f"parameters.{pname}.unit")
    psrc = _non_empty_str(pspec.get("source"), f"parameters.{pname}.source")
    parameters[pname] = FsmParameterSpec(pname, float(pval), punit, pstate, psrc)

  raw_states = payload.get("states")
  if not isinstance(raw_states, dict) or not raw_states:
    raise FsmError("states must be a non-empty object.")
  states: dict[str, FsmStateSpec] = {}
  for idx, (sname, sspec) in enumerate(raw_states.items()):
    _non_empty_str(sname, "state name")
    if not isinstance(sspec, dict):
      raise FsmError(f"states.{sname} must be an object.")
    s_index = sspec.get("index", idx)
    if type(s_index) is not int or s_index < 0:
      raise FsmError(f"states.{sname}.index must be a non-negative integer.")
    min_dwell = sspec.get("min_dwell_s", 0.0)
    if type(min_dwell) is bool or not _is_finite_number(min_dwell) or float(min_dwell) < 0.0:
      raise FsmError(f"states.{sname}.min_dwell_s must be >= 0.")
    max_dwell = sspec.get("max_dwell_s")
    if max_dwell is not None and (type(max_dwell) is bool or not _is_finite_number(max_dwell) or float(max_dwell) <= 0.0):
      raise FsmError(f"states.{sname}.max_dwell_s must be > 0.")
    is_term = sspec.get("is_terminal", False)
    is_fs = sspec.get("is_fail_safe", sname == fail_safe_state)
    if type(is_term) is not bool or type(is_fs) is not bool:
      raise FsmError(f"states.{sname}: is_terminal/is_fail_safe must be booleans.")
    raw_outs = sspec.get("outputs", {})
    if not isinstance(raw_outs, dict):
      raise FsmError(f"states.{sname}.outputs must be an object.")
    coerced_outs: dict[str, float | int | bool] = {}
    for oname, oval in raw_outs.items():
      if oname not in outputs:
        raise FsmError(f"states.{sname}.outputs references undeclared output {oname!r}.")
      coerced_outs[oname] = _coerce_port_value(oval, outputs[oname].data_type, f"states.{sname}.outputs.{oname}")
    states[sname] = FsmStateSpec(
      name=sname,
      index=s_index,
      min_dwell_s=float(min_dwell),
      max_dwell_s=float(max_dwell) if max_dwell is not None else None,
      is_terminal=is_term,
      is_fail_safe=is_fs,
      outputs=MappingProxyType(coerced_outs),
    )

  raw_transitions = payload.get("transitions")
  if not isinstance(raw_transitions, list):
    raise FsmError("transitions must be a list.")
  transitions: list[FsmTransitionSpec] = []
  for idx, item in enumerate(raw_transitions):
    if not isinstance(item, dict):
      raise FsmError(f"transitions[{idx}] must be an object.")
    tid = _non_empty_str(item.get("id"), f"transitions[{idx}].id")
    raw_from = item.get("from")
    if isinstance(raw_from, str):
      sources = (_non_empty_str(raw_from, f"transitions[{idx}].from"),)
    elif isinstance(raw_from, list) and raw_from:
      sources = tuple(_non_empty_str(s, f"transitions[{idx}].from") for s in raw_from)
    else:
      raise FsmError(f"transitions[{idx}].from must be a non-empty string or list of strings.")
    target = _non_empty_str(item.get("to"), f"transitions[{idx}].to")
    priority = item.get("priority", 0)
    if type(priority) is not int:
      raise FsmError(f"transitions[{idx}].priority must be an integer.")
    preemptive = item.get("preemptive", False)
    if type(preemptive) is not bool:
      raise FsmError(f"transitions[{idx}].preemptive must be a boolean.")
    after_s = _parse_time_expr(item.get("after_s"), f"transitions[{idx}].after_s", allow_none=True)
    debounce_s = _parse_time_expr(item.get("debounce_s", 0.0), f"transitions[{idx}].debounce_s", allow_none=False)
    assert debounce_s is not None
    guard = item.get("guard")
    if guard is not None:
      _validate_ast_shape(guard, f"transitions[{idx}].guard")
    raw_actions = item.get("actions", {})
    if not isinstance(raw_actions, dict):
      raise FsmError(f"transitions[{idx}].actions must be an object.")
    actions: dict[str, float | int | bool] = {}
    for oname, oval in raw_actions.items():
      if oname not in outputs:
        raise FsmError(f"transitions[{idx}].actions references undeclared output {oname!r}.")
      actions[oname] = _coerce_port_value(oval, outputs[oname].data_type, f"transitions[{idx}].actions.{oname}")
    reason = str(item.get("reason", ""))
    transitions.append(
      FsmTransitionSpec(
        id=tid,
        sources=sources,
        target=target,
        priority=priority,
        preemptive=preemptive,
        after_s=after_s,
        debounce_s=debounce_s,
        guard=guard,
        actions=MappingProxyType(actions),
        reason=reason,
      )
    )

  raw_invariants = payload.get("safety_invariants", [])
  if not isinstance(raw_invariants, list):
    raise FsmError("safety_invariants must be a list.")
  invariants: list[FsmInvariantSpec] = []
  for idx, item in enumerate(raw_invariants):
    if not isinstance(item, dict):
      raise FsmError(f"safety_invariants[{idx}] must be an object.")
    inv_id = _non_empty_str(item.get("id"), f"safety_invariants[{idx}].id")
    desc = _non_empty_str(item.get("description", inv_id), f"safety_invariants[{idx}].description")
    cond = item.get("condition")
    _validate_ast_shape(cond, f"safety_invariants[{idx}].condition")
    invariants.append(FsmInvariantSpec(id=inv_id, description=desc, condition=cond))

  return FsmSpec(
    model=model,
    state=state,
    source=source,
    safety_critical=safety_critical,
    initial_state=initial_state,
    fail_safe_state=fail_safe_state,
    inputs=MappingProxyType(inputs),
    outputs=MappingProxyType(outputs),
    parameters=MappingProxyType(parameters),
    states=MappingProxyType(states),
    transitions=tuple(transitions),
    safety_invariants=tuple(invariants),
    digest=canonical_digest(payload),
    raw=dict(payload),
  )


def load_fsm_spec(path: Path) -> FsmSpec:
  """Read and parse a declarative ``.fsm.json`` file from disk."""
  file = path.expanduser().resolve()
  if not file.is_file():
    raise FsmError(f"FSM file not found: {path}")
  try:
    payload = _load_json(file.read_text(encoding="utf-8"))
  except (OSError, ValueError) as error:
    raise FsmError(f"Failed to read FSM specification {path}: {error}") from error
  return parse_fsm_spec(payload)


def _collect_ast_refs(node: dict[str, Any], vars_out: set[str], qualities_out: set[str], params_out: set[str]) -> None:
  if "all" in node:
    for child in node["all"]:
      _collect_ast_refs(child, vars_out, qualities_out, params_out)
  elif "any" in node:
    for child in node["any"]:
      _collect_ast_refs(child, vars_out, qualities_out, params_out)
  elif "not" in node:
    _collect_ast_refs(node["not"], vars_out, qualities_out, params_out)
  elif "quality" in node:
    qualities_out.add(node["quality"])
  elif "var" in node:
    vars_out.add(node["var"])
    rhs = node["value"]
    if isinstance(rhs, dict):
      if "param" in rhs:
        params_out.add(rhs["param"])
      elif "var" in rhs:
        vars_out.add(rhs["var"])


def _resolve_time_param(expr: float | str | None, params: Mapping[str, float]) -> float | None:
  if expr is None:
    return None
  if isinstance(expr, str):
    return params.get(expr)
  return float(expr)


def _eval_ast(
  node: dict[str, Any],
  variables: Mapping[str, float | int | bool],
  qualities: Mapping[str, str],
  params: Mapping[str, float],
) -> bool:
  if "all" in node:
    return all(_eval_ast(c, variables, qualities, params) for c in node["all"])
  if "any" in node:
    return any(_eval_ast(c, variables, qualities, params) for c in node["any"])
  if "not" in node:
    return not _eval_ast(node["not"], variables, qualities, params)
  if "quality" in node:
    q_val = qualities.get(node["quality"], "good")
    return (q_val == node["value"]) if node["op"] == "==" else (q_val != node["value"])
  lhs = variables[node["var"]]
  rhs_raw = node["value"]
  if isinstance(rhs_raw, dict):
    rhs: float | int | bool = params[rhs_raw["param"]] if "param" in rhs_raw else variables[rhs_raw["var"]]
  else:
    rhs = rhs_raw
  op = node["op"]
  if op in {"==", "!="} and (type(lhs) is bool or type(rhs) is bool):
    lbool = bool(lhs) if type(lhs) is bool else (float(lhs) != 0.0)
    rbool = bool(rhs) if type(rhs) is bool else (float(rhs) != 0.0)
    return (lbool == rbool) if op == "==" else (lbool != rbool)
  lf, rf = _as_float_value(lhs), _as_float_value(rhs)
  if op == "<":
    return lf < rf
  if op == "<=":
    return lf <= rf
  if op == ">":
    return lf > rf
  if op == ">=":
    return lf >= rf
  if op == "==":
    return math.isclose(lf, rf, abs_tol=1e-12)
  return not math.isclose(lf, rf, abs_tol=1e-12)


def verify_fsm(spec: FsmSpec, *, parameter_overrides: Mapping[str, float] | None = None) -> FsmVerificationReport:
  """Run formal static checks FSM001-FSM007 on a parsed FSM specification."""
  diagnostics: list[FsmDiagnostic] = []
  params = spec.parameter_values(parameter_overrides)
  state_names = set(spec.states)

  # FSM001: Structural & reference integrity
  if spec.initial_state not in state_names:
    diagnostics.append(FsmDiagnostic("FSM001", "fail", f"initial_state {spec.initial_state!r} does not exist.", "initial_state"))
  if spec.safety_critical and spec.fail_safe_state is None:
    diagnostics.append(FsmDiagnostic("FSM001", "fail", "safety_critical FSM must declare fail_safe_state.", "fail_safe_state"))
  if spec.fail_safe_state is not None and spec.fail_safe_state not in state_names:
    diagnostics.append(FsmDiagnostic("FSM001", "fail", f"fail_safe_state {spec.fail_safe_state!r} does not exist.", "fail_safe_state"))

  for sname, st in sorted(spec.states.items()):
    if st.max_dwell_s is not None and st.min_dwell_s > st.max_dwell_s:
      diagnostics.append(FsmDiagnostic("FSM001", "fail", f"State {sname!r} has min_dwell_s > max_dwell_s.", f"states.{sname}"))

  seen_tids: set[str] = set()
  for tr in spec.transitions:
    if tr.id in seen_tids:
      diagnostics.append(FsmDiagnostic("FSM001", "fail", f"Duplicate transition id {tr.id!r}.", f"transitions.{tr.id}"))
    seen_tids.add(tr.id)
    if tr.target not in state_names:
      diagnostics.append(FsmDiagnostic("FSM001", "fail", f"Transition {tr.id!r} targets unknown state {tr.target!r}.", f"transitions.{tr.id}"))
    for src in tr.sources:
      if src != "*" and src not in state_names:
        diagnostics.append(FsmDiagnostic("FSM001", "fail", f"Transition {tr.id!r} references unknown source {src!r}.", f"transitions.{tr.id}"))
    for field_name, expr in (("after_s", tr.after_s), ("debounce_s", tr.debounce_s)):
      if isinstance(expr, str):
        if expr not in params:
          diagnostics.append(FsmDiagnostic("FSM001", "fail", f"Transition {tr.id!r} {field_name} references unknown parameter {expr!r}.", f"transitions.{tr.id}"))
        elif params[expr] < 0.0:
          diagnostics.append(FsmDiagnostic("FSM001", "fail", f"Transition {tr.id!r} {field_name} parameter {expr!r} must be >= 0.", f"transitions.{tr.id}"))

  # Build transition graph
  outgoing: dict[str, list[FsmTransitionSpec]] = {s: [] for s in state_names}
  reverse_edges: dict[str, set[str]] = {s: set() for s in state_names}
  for tr in spec.transitions:
    if tr.target not in state_names:
      continue
    srcs = list(state_names) if "*" in tr.sources else [s for s in tr.sources if s in state_names]
    for src in srcs:
      outgoing[src].append(tr)
      if src != tr.target:
        reverse_edges[tr.target].add(src)

  # FSM002: Reachability from initial_state
  reachable: set[str] = set()
  if spec.initial_state in state_names:
    queue: deque[str] = deque([spec.initial_state])
    reachable.add(spec.initial_state)
    while queue:
      cur = queue.popleft()
      for tr in outgoing[cur]:
        if tr.target not in reachable:
          reachable.add(tr.target)
          queue.append(tr.target)
  for sname in sorted(state_names - reachable):
    diagnostics.append(FsmDiagnostic("FSM002", "fail", f"State {sname!r} is unreachable from initial_state {spec.initial_state!r}.", f"states.{sname}"))

  # FSM003: Deadlock detection
  deadlocked: list[str] = []
  for sname in sorted(state_names):
    st = spec.states[sname]
    if st.is_terminal or st.is_fail_safe or sname == spec.fail_safe_state:
      continue
    if not any(tr.target != sname for tr in outgoing[sname]) and not outgoing[sname]:
      deadlocked.append(sname)
      diagnostics.append(FsmDiagnostic("FSM003", "fail", f"Non-terminal state {sname!r} has no outgoing transitions (deadlock).", f"states.{sname}"))
    elif not outgoing[sname]:
      deadlocked.append(sname)
      diagnostics.append(FsmDiagnostic("FSM003", "fail", f"Non-terminal state {sname!r} has no outgoing transitions (deadlock).", f"states.{sname}"))

  # FSM004: Timeout escape check for bounded max_dwell_s states
  for sname, st in sorted(spec.states.items()):
    if st.max_dwell_s is None or st.is_terminal or st.is_fail_safe:
      continue
    has_bounded_escape = False
    for tr in outgoing[sname]:
      if tr.target == sname:
        continue
      after_val = _resolve_time_param(tr.after_s, params)
      if tr.preemptive or (after_val is not None and after_val <= st.max_dwell_s and tr.guard is None):
        has_bounded_escape = True
        break
    if not has_bounded_escape:
      diagnostics.append(
        FsmDiagnostic(
          "FSM004",
          "fail",
          f"State {sname!r} declares max_dwell_s={st.max_dwell_s}s without a bounded unguarded timeout/preemptive escape.",
          f"states.{sname}",
        )
      )

  # FSM005: Fail-safe reachability
  fs_reachable = True
  if spec.fail_safe_state is not None and spec.fail_safe_state in state_names:
    can_reach_fs: set[str] = {spec.fail_safe_state}
    q_rev: deque[str] = deque([spec.fail_safe_state])
    while q_rev:
      cur = q_rev.popleft()
      for prev in reverse_edges[cur]:
        if prev not in can_reach_fs:
          can_reach_fs.add(prev)
          q_rev.append(prev)
    for sname, st in sorted(spec.states.items()):
      if st.is_terminal or sname == spec.fail_safe_state:
        continue
      if sname not in can_reach_fs:
        fs_reachable = False
        diagnostics.append(
          FsmDiagnostic(
            "FSM005",
            "fail",
            f"State {sname!r} has no transition path to fail_safe_state {spec.fail_safe_state!r}.",
            f"states.{sname}",
          )
        )

  # FSM006: Guard & invariant symbol references
  known_vars = set(spec.inputs) | set(spec.outputs) | {"time_in_state_s", "now_s"}
  for tr in spec.transitions:
    if tr.guard is not None:
      vrefs: set[str] = set()
      qrefs: set[str] = set()
      prefs: set[str] = set()
      _collect_ast_refs(tr.guard, vrefs, qrefs, prefs)
      for v in sorted(vrefs - known_vars):
        diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Transition {tr.id!r} guard references unknown variable {v!r}.", f"transitions.{tr.id}"))
      for q in sorted(qrefs - set(spec.inputs)):
        diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Transition {tr.id!r} guard references unknown input quality {q!r}.", f"transitions.{tr.id}"))
      for p in sorted(prefs - set(params)):
        diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Transition {tr.id!r} guard references unknown parameter {p!r}.", f"transitions.{tr.id}"))
  for inv in spec.safety_invariants:
    vrefs, qrefs, prefs = set(), set(), set()
    _collect_ast_refs(inv.condition, vrefs, qrefs, prefs)
    for v in sorted(vrefs - known_vars):
      diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Invariant {inv.id!r} references unknown variable {v!r}.", f"safety_invariants.{inv.id}"))
    for q in sorted(qrefs - set(spec.inputs)):
      diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Invariant {inv.id!r} references unknown input quality {q!r}.", f"safety_invariants.{inv.id}"))
    for p in sorted(prefs - set(params)):
      diagnostics.append(FsmDiagnostic("FSM006", "fail", f"Invariant {inv.id!r} references unknown parameter {p!r}.", f"safety_invariants.{inv.id}"))

  # FSM007: Static Moore output invariant verification
  default_outputs = {k: p.default for k, p in spec.outputs.items()}
  for inv in spec.safety_invariants:
    vrefs, qrefs, prefs = set(), set(), set()
    _collect_ast_refs(inv.condition, vrefs, qrefs, prefs)
    if vrefs <= set(spec.outputs) and not qrefs and prefs <= set(params):
      for sname, st in sorted(spec.states.items()):
        state_vars = {**default_outputs, **st.outputs}
        if not _eval_ast(inv.condition, state_vars, {}, params):
          diagnostics.append(
            FsmDiagnostic(
              "FSM007",
              "fail",
              f"State {sname!r} outputs violate safety invariant {inv.id!r}: {inv.description}",
              f"states.{sname}",
            )
          )

  status = "fail" if any(d.status == "fail" for d in diagnostics) else "pass"
  return FsmVerificationReport(
    status=status,
    model=spec.model,
    digest=spec.digest,
    diagnostics=tuple(diagnostics),
    reachable_states=tuple(sorted(reachable)),
    deadlocked_states=tuple(sorted(set(deadlocked))),
    fail_safe_reachable=fs_reachable,
  )


def export_fsm_mermaid(spec: FsmSpec) -> str:
  """Generate deterministic Mermaid ``stateDiagram-v2`` projection from an FSM spec."""
  lines = ["stateDiagram-v2", f"  [*] --> {spec.initial_state}"]
  for sname, st in sorted(spec.states.items()):
    if st.is_terminal:
      lines.append(f"  {sname} --> [*]")
  for tr in spec.transitions:
    label_parts = [tr.id]
    if tr.after_s is not None:
      label_parts.append(f"after({tr.after_s})")
    if tr.preemptive:
      label_parts.append("preemptive")
    label = " | ".join(label_parts)
    srcs = sorted(spec.states) if "*" in tr.sources else list(tr.sources)
    for src in srcs:
      if src == tr.target:
        continue
      lines.append(f"  {src} --> {tr.target}: {label}")
  return "\n".join(lines) + "\n"


class DeclarativeFsmRuntime:
  """Deterministic discrete-time execution engine for a verified ``FsmSpec``."""

  def __init__(self, spec: FsmSpec, *, parameter_overrides: Mapping[str, float] | None = None, verify: bool = True) -> None:
    self.spec = spec
    self._params = spec.parameter_values(parameter_overrides)
    if verify:
      report = verify_fsm(spec, parameter_overrides=self._params)
      if report.status != "pass":
        msgs = "; ".join(f"{d.rule}:{d.message}" for d in report.diagnostics)
        raise FsmError(f"FSM {spec.model!r} failed formal verification: {msgs}")
    self.current_state = spec.initial_state
    self.state_entered_s = 0.0
    self.last_time_s = 0.0
    self._outputs: dict[str, float | int | bool] = self._compute_state_outputs(spec.initial_state)
    self._debounce_since: dict[str, float] = {}
    self.transition_count = 0
    self.trace: list[dict[str, Any]] = []

  def _compute_state_outputs(self, state_name: str, actions: Mapping[str, float | int | bool] | None = None) -> dict[str, float | int | bool]:
    outs = {k: p.default for k, p in self.spec.outputs.items()}
    outs.update(self.spec.states[state_name].outputs)
    if actions:
      outs.update(actions)
    return outs

  @property
  def outputs(self) -> dict[str, float | int | bool]:
    return dict(self._outputs)

  @property
  def state_index(self) -> int:
    return self.spec.states[self.current_state].index

  def reset(self, start_time: float = 0.0, parameter_overrides: Mapping[str, float] | None = None) -> None:
    if parameter_overrides is not None:
      self._params = self.spec.parameter_values(parameter_overrides)
    self.current_state = self.spec.initial_state
    self.state_entered_s = float(start_time)
    self.last_time_s = float(start_time)
    self._outputs = self._compute_state_outputs(self.current_state)
    self._debounce_since.clear()
    self.transition_count = 0
    self.trace.clear()

  def step(
    self,
    now_s: float,
    inputs: Mapping[str, float | int | bool] | None = None,
    *,
    qualities: Mapping[str, str] | None = None,
  ) -> dict[str, Any]:
    if not _is_finite_number(now_s) or float(now_s) < self.last_time_s - 1e-12:
      raise FsmError("FSM time must advance monotonically and be finite.")
    now = float(now_s)
    self.last_time_s = now

    resolved_inputs: dict[str, float | int | bool] = {}
    for pname, pspec in self.spec.inputs.items():
      if inputs and pname in inputs:
        resolved_inputs[pname] = _coerce_port_value(inputs[pname], pspec.data_type, f"inputs.{pname}")
      else:
        resolved_inputs[pname] = pspec.default

    resolved_qualities = {k: (qualities.get(k, "good") if qualities else "good") for k in self.spec.inputs}
    for k, q in resolved_qualities.items():
      if q not in VALID_QUALITIES:
        raise FsmError(f"Unsupported signal quality {q!r} for {k!r}.")

    time_in_state = now - self.state_entered_s
    eval_vars: dict[str, float | int | bool] = {
      **resolved_inputs,
      **self._outputs,
      "time_in_state_s": time_in_state,
      "now_s": now,
    }

    candidates = [
      tr for tr in self.spec.transitions
      if "*" in tr.sources or self.current_state in tr.sources
    ]
    candidates.sort(key=lambda tr: (-tr.priority, tr.id))

    current_spec = self.spec.states[self.current_state]
    chosen: FsmTransitionSpec | None = None
    for tr in candidates:
      if tr.target == self.current_state:
        continue
      after_val = _resolve_time_param(tr.after_s, self._params)
      debounce_val = _resolve_time_param(tr.debounce_s, self._params) or 0.0
      if not tr.preemptive and time_in_state + 1e-9 < current_spec.min_dwell_s:
        self._debounce_since.pop(tr.id, None)
        continue
      if after_val is not None and time_in_state + 1e-9 < after_val:
        self._debounce_since.pop(tr.id, None)
        continue
      guard_ok = True if tr.guard is None else _eval_ast(tr.guard, eval_vars, resolved_qualities, self._params)
      if not guard_ok:
        self._debounce_since.pop(tr.id, None)
        continue
      if debounce_val > 0.0:
        since = self._debounce_since.get(tr.id)
        if since is None:
          self._debounce_since[tr.id] = now
          continue
        if (now - since) + 1e-9 < debounce_val:
          continue
      chosen = tr
      break

    transition_event: dict[str, Any] | None = None
    if chosen is not None:
      prev = self.current_state
      self.current_state = chosen.target
      self.state_entered_s = now
      self._debounce_since.clear()
      self._outputs = self._compute_state_outputs(self.current_state, chosen.actions)
      self.transition_count += 1
      transition_event = {
        "at_s": now,
        "transition_id": chosen.id,
        "from": prev,
        "to": self.current_state,
        "reason": chosen.reason,
        "preemptive": chosen.preemptive,
      }
      self.trace.append(transition_event)
    else:
      self._outputs = self._compute_state_outputs(self.current_state)

    # Check runtime safety invariants after transition/output update
    inv_vars: dict[str, float | int | bool] = {
      **resolved_inputs,
      **self._outputs,
      "time_in_state_s": now - self.state_entered_s,
      "now_s": now,
    }
    for inv in self.spec.safety_invariants:
      if not _eval_ast(inv.condition, inv_vars, resolved_qualities, self._params):
        raise FsmError(f"FSM {self.spec.model!r} violated safety invariant {inv.id!r} at t={now}s in state {self.current_state!r}.")

    return {
      "at_s": now,
      "state": self.current_state,
      "state_index": self.state_index,
      "outputs": dict(self._outputs),
      "transition": transition_event,
    }


class FsmGreyBox(GreyBoxComponent):
  """Wraps any verified ``FsmSpec`` as a ``GreyBoxComponent`` for co-simulation."""

  def __init__(self, spec: FsmSpec, *, parameter_overrides: Mapping[str, float] | None = None) -> None:
    self.spec = spec
    self._base_overrides = dict(parameter_overrides or {})
    self._runtime = DeclarativeFsmRuntime(spec, parameter_overrides=self._base_overrides)
    self._pending_inputs: dict[str, float | int | bool] = {
      k: p.default for k, p in spec.inputs.items()
    }

  @property
  def name(self) -> str:
    return self.spec.model

  @property
  def input_ports(self) -> dict[str, str]:
    return {k: p.unit for k, p in self.spec.inputs.items()}

  @property
  def output_ports(self) -> dict[str, str]:
    ports = {k: p.unit for k, p in self.spec.outputs.items()}
    ports["state_index"] = "1"
    return ports

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    merged = {**self._base_overrides, **(parameters or {})}
    self._runtime.reset(start_time=start_time, parameter_overrides=merged)
    self._pending_inputs = {k: p.default for k, p in self.spec.inputs.items()}

  def set_inputs(self, values: dict[str, float]) -> None:
    for key, val in values.items():
      if key in self.spec.inputs:
        self._pending_inputs[key] = _coerce_port_value(val, self.spec.inputs[key].data_type, f"inputs.{key}")

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    res = self._runtime.step(current_time + step_size, self._pending_inputs)
    events = [res["transition"]] if res["transition"] is not None else []
    return {"state": res["state"], "state_index": res["state_index"], "events": events}

  def get_outputs(self) -> dict[str, float]:
    outs = {k: _as_float_value(v) for k, v in self._runtime.outputs.items()}
    outs["state_index"] = float(self._runtime.state_index)
    return outs

  def metadata(self) -> dict[str, Any]:
    return {
      "name": self.name,
      "kind": "declarative-fsm",
      "digest": self.spec.digest,
      "initial_state": self.spec.initial_state,
      "fail_safe_state": self.spec.fail_safe_state,
    }
