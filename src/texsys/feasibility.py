"""Evidence for existential problems with a monotone, domain-owned feasibility oracle."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import json
from typing import Any, Literal

Verdict = Literal["feasible", "infeasible", "indeterminate"]
_STATUS = {"feasible": "pass", "infeasible": "fail", "indeterminate": "indeterminate"}
Keys = tuple[str, ...]


@dataclass(frozen=True, init=False)
class Decision:
  """A serializable snapshot of a witness, exclusion proof, or reason for uncertainty."""
  verdict: Verdict
  _payload: str

  def __init__(self, verdict: Verdict, evidence: dict[str, Any]):
    if verdict not in _STATUS or not isinstance(evidence, dict) or not evidence:
      raise ValueError("A recognized verdict and nonempty evidence are required")
    payload = json.dumps(evidence, sort_keys=True, allow_nan=False, ensure_ascii=False)
    if json.loads(payload) != evidence:
      raise ValueError("Evidence must round trip as JSON")
    object.__setattr__(self, "verdict", verdict)
    object.__setattr__(self, "_payload", payload)

  @property
  def evidence(self) -> dict[str, Any]:
    return json.loads(self._payload)

  def as_dict(self) -> dict[str, Any]:
    return {"verdict": self.verdict, "evidence": self.evidence}


@dataclass(frozen=True)
class Diagnosis:
  constraints: Keys
  decision: Decision
  core: Keys = ()
  proof: Decision | None = None
  without: tuple[Decision, ...] = ()

  def __post_init__(self):
    if self.decision.verdict != "infeasible":
      if self.core or self.proof or self.without:
        raise ValueError("Only proven infeasibility can have a conflict")
      return
    if (not self.core or self.proof is None or self.proof.verdict != "infeasible"
        or tuple(c for c in self.constraints if c in self.core) != self.core
        or len(self.without) != len(self.core) or any(d.verdict == "infeasible" for d in self.without)):
      raise ValueError("Invalid conflict evidence")

  @property
  def status(self) -> str:
    return _STATUS[self.decision.verdict]

  def as_dict(self) -> dict[str, Any]:
    conflict = None
    if self.proof is not None:
      conflict = {
        "constraints": list(self.core),
        "decision": self.proof.as_dict(),
        "irreducible": all(d.verdict == "feasible" for d in self.without),
        "without": {key: value.as_dict() for key, value in zip(self.core, self.without, strict=True)},
      }
    return {"constraints": list(self.constraints), "decision": self.decision.as_dict(), "conflict": conflict}


def diagnose(
  constraints: Iterable[str],
  decide: Callable[[Keys], Decision],
  verify: Callable[[Keys, Decision], bool],
) -> Diagnosis:
  """Shrink a proven conflict by deletion. Verify each verdict in its own active set.

  The domain must keep the background and bounds fixed, and removing constraints must
  only enlarge the feasible set. The result identifies one inclusion-minimal conflict
  when every final one-deletion check has a witness. It need not have minimum cardinality.
  """
  keys = tuple(constraints)
  if any(not isinstance(k, str) or not k.strip() for k in keys) or len(set(keys)) != len(keys):
    raise ValueError("Constraint ids must be distinct nonempty strings")
  cache: dict[Keys, Decision] = {}

  def probe(active: Keys) -> Decision:
    if active not in cache:
      answer = decide(active)
      if not isinstance(answer, Decision) or verify(active, answer) is not True:
        raise ValueError(f"Feasibility evidence failed verification for {active!r}")
      cache[active] = answer
    return cache[active]

  full = probe(keys)
  if full.verdict != "infeasible":
    return Diagnosis(keys, full)
  core = keys
  while core:
    reduced = []
    for i in range(len(core)):
      trial = core[:i] + core[i + 1:]
      result = probe(trial)
      if result.verdict == "infeasible":
        core = trial
        break
      reduced.append(result)
    else:
      return Diagnosis(keys, full, core, probe(core), tuple(reduced))
  raise ValueError("Inconsistent background: infeasible with no active constraints")


def replay(
  constraints: Iterable[str],
  document: dict[str, Any],
  verify: Callable[[Keys, Decision], bool],
) -> Diagnosis:
  """Check the supplied scope, full decision, reduced proof and every deletion, without calling a solver."""
  keys = tuple(constraints)
  if any(not isinstance(k, str) or not k.strip() for k in keys) or len(set(keys)) != len(keys):
    raise ValueError("Constraint ids must be distinct nonempty strings")
  if not isinstance(document, dict) or document.get("constraints") != list(keys):
    raise ValueError("Feasibility scope mismatch")

  def check(active: Keys, item: dict[str, Any]) -> Decision:
    decision = Decision(item["verdict"], item["evidence"])
    if verify(active, decision) is not True:
      raise ValueError(f"Feasibility evidence failed verification for {active!r}")
    return decision

  try:
    full = check(keys, document["decision"])
    core = document["conflict"]
    if core is None:
      result = Diagnosis(keys, full)
    else:
      ids = tuple(core["constraints"])
      if not ids or tuple(k for k in keys if k in ids) != ids:
        raise ValueError("Conflict outside the declared scope")
      proof = check(ids, core["decision"])
      reduced = tuple(check(ids[:i] + ids[i + 1:], core["without"][k]) for i, k in enumerate(ids))
      result = Diagnosis(keys, full, ids, proof, reduced)
    if json.dumps(document, sort_keys=True, allow_nan=False) != json.dumps(result.as_dict(), sort_keys=True):
      raise ValueError("Noncanonical or inconsistent feasibility evidence")
  except (KeyError, TypeError, IndexError) as exc:
    raise ValueError("Malformed feasibility evidence") from exc
  return result


def finite_choices(
  choices: Iterable[str],
  excluded: dict[str, Iterable[str]],
  *,
  receipt: dict[str, Any] | None = None,
) -> Diagnosis:
  """Decide a finite alternative set from proven exclusions, or replay its certificate.

  A domain supplies all candidates and the candidates ruled out by each constraint.
  The resulting proof names a blocking rule for every alternative. A surviving
  candidate is a witness only for these exclusions, not for any omitted condition.
  """
  domain = tuple(choices)
  if (not domain or any(not isinstance(k, str) or not k.strip() for k in domain)
      or len(set(domain)) != len(domain)):
    raise ValueError("Expected a nonempty domain of distinct choice ids")
  forbidden = {key: frozenset(values) for key, values in excluded.items()}
  if any(not items.issubset(domain) for items in forbidden.values()):
    raise ValueError("Exclusion outside the choice domain")

  def decide(keys: Keys) -> Decision:
    blockers = {}
    for item in domain:
      for key in keys:
        if item in forbidden[key]:
          blockers[item] = key
          break
      else:
        return Decision("feasible", {"choice": item})
    return Decision("infeasible", {"excluded_by": blockers})

  def verify(keys: Keys, decision: Decision) -> bool:
    data = decision.evidence
    if decision.verdict == "feasible":
      item = data.get("choice")
      return set(data) == {"choice"} and item in domain and all(item not in forbidden[k] for k in keys)
    blockers = data.get("excluded_by")
    return (
      decision.verdict == "infeasible" and set(data) == {"excluded_by"}
      and isinstance(blockers, dict) and set(blockers) == set(domain)
      and all(k in keys and item in forbidden[k] for item, k in blockers.items())
    )

  if receipt is not None:
    return replay(forbidden, receipt, verify)
  return diagnose(forbidden, decide, verify)
