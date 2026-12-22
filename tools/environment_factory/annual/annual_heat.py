"""Bind a passive annual workbook and a pinned plant map to one signed cohort."""

from __future__ import annotations
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import annual_rows as source  # noqa:E402
from annual_rows import lib, require, check, file_sha, fingerprint  # noqa:E402
import thermal_record as maps  # noqa:E402
import service_study as service  # noqa:E402
from service_study import kernel, proof  # noqa:E402
import contract_cases as cases  # noqa:E402
import source_batch as raw  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

SCOPE = dict(
  project="heatreuse",
  family="heat_service",
  title="Two-temperature heat recovery from annual operating records",
  version="28.0.0",
)
COLUMNS = {k: k for k in sorted(kernel.PARAMETERS) if k not in {"pue_centi", "erf_centi_pct"}}
COLUMNS.update(pue_centi="pue", erf_centi_pct="erf")


def measurements(row):
  observed = {}
  issues = []
  for name, column in COLUMNS.items():
    v = row.get(column)
    if type(v) not in {int, float}:
      issues.append("missing_" + column)
      continue
    value = Fraction(str(v)) * (100 if name != column else 1)
    if value.denominator != 1 or abs(value) > 10**11:
      issues.append("unsupported_" + column)
      continue
    observed[name] = int(value)
  if not issues:
    issues.extend(kernel.conditions(observed))
    if observed["pue_centi"] > 1000 or observed["facility_kw"] > 10**6:
      issues.append("outside_domain")
  return observed, issues


def qualify(observed, plant):
  s = kernel.SETTINGS
  matrix = []
  for shift in s["approach_c"]:
    inlet = min(s["maximum_inlet_c"], observed["heat_c"] - shift)
    for temp in s["hot_c"]:
      hits = [v for v in plant["rows"] if v[:2] == [inlet, temp]]
      require(len(hits) == 1, "unrated_temperature")
      matrix.extend(hits)
  selected = [plant["flows"][key] for key in ("Eva", "Con")]
  return dict(
    observed, point=matrix, rate_lh=[f["rate_lh"] for f in selected], pressure_pa=[f["pressure_pa"] for f in selected]
  )


def project(manifest, data, plant, phase):
  check(phase in source.STAGES, "Unknown partition")
  cases = {}
  names = manifest["layout"]
  for key, row in data.items():
    link = manifest["roster"][str(key)]
    if link["part"] != phase:
      continue
    check(link["member"] == fingerprint(row), "Record changed")
    inputs, errors = measurements(row)
    if not link["known"]:
      errors.append("missing_actor")
    facts = None
    if not errors:
      try:
        facts = qualify(inputs, plant)
      except lib.Outside as exc:
        errors.append(str(exc))
    address = {field: names[v] + str(key) for field, v in COLUMNS.items()}
    cases[str(key)] = dict(
      member=link["member"],
      group=link["component"],
      coordinates=address,
      evidence=fingerprint(inputs),
      issues=errors,
      reading=facts,
    )
  check(len(cases) == manifest["counts"][phase]["records"], "Partial enrollment")
  return cases


def recipe(observed):
  return dict(field="aidc", family=SCOPE["family"], observed=observed, study=kernel.SETTINGS)


TEXT = """Install a supplemental heat plant in a hypothetical, uniformly loaded data
centre. Use the reported annual consumption E=energy_kwh and already rejected
heat R=released_kwh, excluding previously reused heat. Use an 8760 hour year.
No heat storage. Keep original IT power constant. Only the stated operating
blocks and simultaneous demand assumptions are guaranteed in this study.

Return a plan of exactly seven nonnegative integers [N,S,L,x,y,u,v].
Install N identical heat pumps, S evaporator skids and L condenser skids.
Each bank must keep one spare unused. Each installed count is at most 65.
In block A run x machines supplying 55 C and y others supplying 70 C. In
block B run u and v at those temperatures respectively. Each block lasts
2000 hours and all four dispatch counts are bounded by 64 individually.

Use observed.point in x,y,u,v order. Each row is [cold inlet C, hot outlet C,
machine electric W, delivered heat W]. The two cold inlet assumptions are
the reported mean less 5 or 9 K capped at 20 C. Do not interpolate. Each
running machine requires the listed rate_lh on each side. Available skid
capacities in L/h are 90000*(S-1) and 120000*(L-1). In each block:
- Active machines <= N-1. Sum their flows separately for each side.
- Sum of delivered heat minus machine electric power <= 1000*R/8760 W.
- Add auxiliary a=ceil(sum(rate_lh[i]*pressure_pa[i] for i=0,1) /
  (3600000*0.70)) W to each active electric draw. Sum of these draws
  plus 1000*E/8760 W must not exceed 1000*facility_kw W.
The annual delivered amounts at 55 and 70 C must reach respectively
0.10*R and 0.06*R kWh. All surplus is accepted by the two loads.
Annual added electricity D in kWh is 2000/1000 times the sum of both blocks'
electric draws, auxiliaries included. Require D*(2*pue_centi+1) <= 24*E.
Use exact arithmetic. Ignore losses outside the two nominal water circuits,
ramping, maintenance and daily or seasonal variation within each block.

Minimize 36000*N + 4500*S + 6500*L + D. Charges are study indices."""


class Driver(cases.Evaluated):
  def __init__(self, home, phase, pins):
    super().__init__(SCOPE, __file__, service, kernel, proof)
    self.home = Path(home).resolve()
    self.phase = phase
    self.pins = dict(pins)
    self.artifacts = dict(
      enrollment=self.home / "cohort.json",
      device=self.home / "water.json",
      properties=self.home / "properties.json",
      source=self.home / "links/record.mo",
    )
    self.dependencies()
    self.plant = maps.checked(self.artifacts["source"], self.artifacts["device"], pins["device"])
    properties = lib.load(self.artifacts["properties"])
    check(properties["source"] == pins["device"] and len(properties["points"]) == 22, "Unbound thermal check")
    self.catalog = lib.load(self.artifacts["enrollment"])
    check(
      self.phase in source.STAGES and self.catalog["index"] == fingerprint(self.catalog["members"]),
      "Unknown partition or changed index",
    )

  def dependencies(self):
    check({k: file_sha(v) for k, v in self.artifacts.items()} == self.pins, "Thermal or cohort evidence changed")
    programs = (source, maps, service, cases, service.choices, lib, source.tabular)
    files = [Path(m.__file__) for m in programs] + [lib.HOME / "pyproject.toml", lib.HOME / "uv.lock"]
    return dict(methods={str(p.relative_to(lib.ROOT)): file_sha(p) for p in files}, pins=self.pins, phase=self.phase)

  def extract(self, path, meta):
    manifest, data = source.verify(path, self.catalog["index"])
    check(meta["seal"] == manifest["raw"], "Raw source changed")
    rows = project(manifest, data, self.plant, self.phase)
    receipt = dict(book=manifest["raw"], sheet=manifest["info"]["title"], phase=self.phase, basis=self.pins, rows=rows)
    bind = fingerprint(receipt)
    return receipt, [
      (k, dict(v, binding=bind, book=manifest["raw"], plant=self.pins["device"])) for k, v in rows.items()
    ]

  def observe(self, blob):
    p = loads(blob.decode("utf-8"))
    body = p["body"]
    member = p["member"]
    link = self.catalog["members"]["roster"][member]
    check(
      p["format"] == raw.FORMAT
      and p["source"] == body["book"] == self.catalog["members"]["raw"]
      and body["binding"] == p["dependency"]
      and link["part"] == self.phase
      and body["plant"] == self.pins["device"]
      and link["member"] == body["member"],
      "Unbound observation",
    )
    if body["issues"]:
      raise lib.Outside(body["issues"][0])
    obs = body["reading"]
    values = {k: obs[k] for k in COLUMNS}
    check(
      fingerprint(values) == body["evidence"] and fingerprint(qualify(values, self.plant)) == fingerprint(obs),
      "Different plant or cells",
    )
    return obs, dict(
      source=lib.digest(blob),
      facts=fingerprint(obs),
      membership=p["source"],
      record=body["member"],
      coordinates=body["coordinates"],
      method=p["engine"],
      evidence=p["dependency"],
      device=body["plant"],
      thermal=self.pins["properties"],
    )

  recipe = staticmethod(recipe)

  @staticmethod
  def prompt(record):
    return TEXT
