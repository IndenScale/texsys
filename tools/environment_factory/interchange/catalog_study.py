"""One catalog linker and one resource solver for both study profiles. No input identifier selects a rule."""

from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from hashlib import sha256
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "finite"), str(HERE.parent / "time_series")]
import series_paths as lib  # noqa:E402
import contract_cases as cases  # noqa:E402
import choices  # noqa:E402
import capacity_rows as kernel  # noqa:E402
import physical_check as proof  # noqa:E402
import decode  # noqa:E402
from series_paths import require, check, fingerprint  # noqa:E402


def tables():
  return [tomllib.loads((HERE / name).read_text()) for name in ("capacity.toml", "conditions.toml")]


def eligible(kind, facts):
  if kind == "rack":
    require(facts["rack_width_in"] == 19, "unsupported_rail_spacing")
    require(facts["tare_g"] < facts["limit_g"], "no_positive_payload")
  elif kind == "keyboard":
    require(facts["small"] <= facts["large"], "reversed_capacity_range")
  else:
    require(kind == "device", "out_of_scope")


def anchors(rows, limits):
  """Select common fixtures from development measurements once, irrespective of future outcomes."""
  buckets = {"device": [], "rack": []}
  for key, r in sorted(rows.items()):
    if r["status"] != "pass":
      continue
    f = r["facts"]
    kind = r["namespace"]
    if (
      kind == "rack"
      and f["height_u"] == limits["anchor_height_u"]
      and f["rack_width_in"] == limits["rail_in"]
      and f["limit_g"] > f["tare_g"]
    ):
      buckets[kind].append((f["limit_g"] - f["tare_g"], key))
    if (
      kind == "device"
      and f["parts_half_u"] == limits["anchor_device_half_u"]
      and f["through"] == limits["anchor_through"]
    ):
      buckets[kind].append((f["gross_g"], key))
  result = {}
  for label, pairs in buckets.items():
    check(pairs, "No registered reference component")
    _, key = sorted(pairs)[(len(pairs) - 1) // 2]
    row = rows[key]
    result[label] = dict(n=len(pairs), record=key, support=row["support"], source=row["source"], facts=row["facts"])
  return result


def recipe(k, facts, references, config):
  eligible(k, facts)
  if k in {"device", "rack"}:
    alt = "rack" if k == "device" else "device"
    o = {k: facts, alt: references[alt]["facts"]}
    return bind(o, config)
  return bind(facts, config)


def bind(o, config):
  forms, conditions = config
  if set(o) == {"device", "rack"}:
    family = "cabinets"
    d, r = o["device"], o["rack"]
    params = dict(
      size=d["parts_half_u"], mass=d["gross_g"], clear=2 * r["height_u"], tare=r["tare_g"], gross=r["limit_g"]
    )
    t = conditions[family]
    params.update({"rear_" + p: 2 * n * int(d["through"]) for p, n in zip(t["positions"], t["rear_u"], strict=True)})
  else:
    family = "ports"
    side = (o["large"] + 1) // 2 if o["bodies"] == 2 else 0
    params = dict(total=o["large"], local_A=side, local_B=side)
  form = forms[family]
  rule = dict(
    field=form["field"],
    family=form["project"],
    observed=o,
    study=dict(form=form, parameters=params, terms=conditions[family]),
  )
  kernel.validate(rule)
  proof.describe(rule)
  return rule


def formulation(rule):
  masses = []
  spec = rule["study"]["form"]
  for label, unit, vector, fixed, lo, hi in kernel.rows(rule):
    if lo is not None:
      masses.append(choices.Limit(label + "/min", unit, tuple(-v for v in vector), fixed - lo))
    if hi is not None:
      masses.append(choices.Limit(label + "/max", unit, tuple(vector), hi - fixed))
  return choices.Study(tuple(spec["labels"]), tuple(spec["upper"]), tuple(spec["tariff"]), tuple(masses))


def scan(model):
  digest = sha256()
  total = 0
  spans = 0
  for prefix, lo, hi in model.runs():
    spans += 1
    offset = choices.dot(model.tariff[:-1], prefix)
    for last in range(lo, hi + 1):
      digest.update(bytes((*prefix, last)))
      digest.update((offset + model.tariff[-1] * last).to_bytes(4, "big"))
      total += 1
  return total, spans, "sha256:" + digest.hexdigest()


@lru_cache(maxsize=4096)
def inspected(model, code):
  value, choice = model.cheapest()
  independent = proof.summary(code)
  check(value == independent["minimum"] and bool(choice) == bool(independent["feasible"]), "Optimization mismatch")
  total, spans, digest = scan(model)
  check(
    total == independent["feasible"] and (not total or digest == independent["classes"]),
    "Different feasible designs or price vectors",
  )
  return independent, spans, choice


@lru_cache(maxsize=4096)
def relaxed(model):
  return model.cheapest()


def drops(model, code, value):
  controls = {}
  stats = {}
  for k in sorted({row.code.split("/", 1)[0] for row in model.limits}):
    loosened = model.omit(k)
    cheaper, candidate = relaxed(loosened)
    check(cheaper is not None and cheaper <= value, "Relaxation increased price")
    correct = model.admits(candidate)
    check(correct == proof.possible(code, tuple(candidate)), "Different control judgment")
    if not correct:
      controls["ignore_" + k] = {"plan": candidate}
    stats[k] = dict(saving=value - cheaper, bad=not correct, choice=candidate)
  return controls, stats


def solve(rule):
  model = formulation(rule)
  code = proof.describe(rule)
  ticket, segments, candidate = inspected(model, code)
  require(ticket["feasible"], "no_feasible_plan")
  value = proof.prove(rule, ticket)
  require(ticket["maximum"] > value, "no_quality_separation")
  p = ticket["first"]
  tests = dict(
    reference=dict(plan=p),
    conservation=dict(plan=candidate),
    alternative=dict(plan=ticket["expensive"]),
    initial=dict(plan=[0] * len(p)),
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=p[:-1]),
    negative=dict(plan=[-1, *p[1:]]),
    boolean=dict(plan=[bool(p[0]), *p[1:]]),
    fraction=dict(plan=[float(p[0]), *p[1:]]),
    excess=dict(plan=[model.upper[0] + 1, *p[1:]]),
    claim=dict(plan=p, pass_all=True),
    duplicate=dict(plan=[p, p]),
    compound=dict(plan=[0] * len(p), score=1),
  )
  extra, ablations = drops(model, code, value)
  tests.update(extra)
  check(proof.calculate(rule, tests["conservation"]) == value and model.admits(p), "Unconfirmed reference")
  facts = dict(
    value=value,
    alternative=ticket["maximum"],
    form=ticket["classes"],
    feasible=ticket["feasible"],
    optimal=ticket["ties"],
    spans=segments,
    ablations=ablations,
  )
  return facts, ticket, tests


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"] and ticket["classes"] == metrics["form"], "Class drift")
  return fingerprint([rule["family"], metrics["form"]])


class Driver(cases.Evaluated):
  def __init__(self, form):
    title = form["title"]
    key = form["project"]
    scope = dict(project=key, family=key, title=title, version="31.0.0")
    super().__init__(scope, __file__, sys.modules[__name__], kernel, proof)
    self.config = tables()

  @staticmethod
  def dependencies():
    return dependencies()

  def recipe(self, observed):
    rule = bind(observed, self.config)
    check(rule["family"] == self.SCOPE["project"], "Incorrect resource model")
    return rule

  def observe(self, raw):
    from texsys.strict_json import loads

    record = loads(raw.decode())
    check(
      set(record) == {"kind", "facts", "lineage", "component", "role"} and record["kind"] == "texsys.interchange/1",
      "Unsigned material layout",
    )
    obs = record["facts"]
    self.recipe(obs)
    return obs, dict(
      facts=fingerprint(obs),
      source=lib.digest(raw),
      origin=record["lineage"],
      component=record["component"],
      role=record["role"],
    )

  @staticmethod
  def prompt(record):
    return (HERE / (record["study"]["form"]["project"] + ".txt")).read_text().strip()


def dependencies():
  files = [
    Path(m.__file__) for m in (sys.modules[__name__], kernel, proof, choices, cases, lib, lib.qualified, lib.delivery)
  ]
  files.extend(HERE / name for name in ("conditions.toml", "capacity.toml", "racksteps.txt", "directbanks.txt"))
  files.extend(lib.HOME / name for name in ("uv.lock", "pyproject.toml"))
  return dict(
    readers=decode.toolchain(),
    programs={str(p.relative_to(lib.ROOT)): lib.file_sha(p) for p in files},
    core=lib.qualified.implementation(),
  )
