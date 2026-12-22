"""Cross-check two liquid circuits at nominal flow using the separately locked thermodynamic library."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json

import CoolProp
from CoolProp.CoolProp import PropsSI, PhaseSI
from texsys.evidence import write_json
from texsys.strict_json import load

REFERENCE = "sha256:c84880074878f7b93f8389e792abc0f16acf5e8bbc84b2c649c40ae6480be7b9"
PRESSURE = 300_000
WATER = "Water"


def pin(path):
  return "sha256:" + sha256(path.read_bytes()).hexdigest()


def stream(end_c, mass_rate, watts):
  # Anchor the known end, solve the second end from h using a separate property call.
  start = end_c + 273.15
  h = PropsSI("Hmass", "P", PRESSURE, "T", start, WATER)
  cold = PropsSI("T", "P", PRESSURE, "Hmass", h - watts / mass_rate, WATER)
  delta = watts / (4180 * mass_rate)
  recovered = mass_rate * (h - PropsSI("Hmass", "P", PRESSURE, "T", cold, WATER))
  gap = abs(recovered - watts)
  error = abs(start - cold - delta)
  if (
    not 273.15 < cold < start
    or any(PhaseSI("T", t, "P", PRESSURE, WATER) != "liquid" for t in (cold, start))
    or gap >= 0.01
    or error >= 0.1
  ):
    raise ValueError("Single-phase nominal balance outside working tolerance")
  return dict(
    lower_c=round(cold - 273.15, 7),
    upper_c=end_c,
    mass_kg_s=round(mass_rate, 9),
    watts=watts,
    delta_k=round(start - cold, 8),
    constant_cp_error_k=round(error, 9),
    energy_residual_w=round(gap, 9),
  )


def review(path):
  if pin(path) != REFERENCE or CoolProp.__version__ != "8.1.0":
    raise ValueError("Different data or solver")
  table = load(path)["data"]
  left, right = [table["flows"][name]["rate_lh"] * table["density_kg_m3"] / 3600000 for name in ("Eva", "Con")]
  points = []
  for low, high, p, q in table["rows"]:
    if low < 10 or low > 20 or high not in {55, 70}:
      continue
    evap = stream(low, left, q - p)
    cond = stream(high, right, q)
    if cond["lower_c"] <= low:
      raise ValueError("Inverted heat lift")
    points.append(dict(evaporator=evap, condenser=cond, electric_w=p, cop=round(q / p, 8)))
  if len(points) != 22:
    raise ValueError("Incomplete nominal grid")
  all_rows = [p[k] for p in points for k in ("evaporator", "condenser")]
  return dict(
    format="texsys.annual.properties/1",
    source=REFERENCE,
    closure=pin(Path(__file__).resolve().parents[3] / "uv.lock"),
    evaluator=pin(Path(__file__)),
    engine=CoolProp.__version__,
    pressure_pa=PRESSURE,
    fluid=WATER,
    fixed_cp_j_kg_k=4180,
    temperatures=[10, 20],
    delivery_c=[55, 70],
    points=points,
    minimum_evaporator_c=min(x["evaporator"]["lower_c"] for x in points),
    maximum_delta_error_k=max(x["constant_cp_error_k"] for x in all_rows),
    maximum_residual_w=max(x["energy_residual_w"] for x in all_rows),
  )


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  a = ap.parse_args()
  root = a.home.resolve()
  report = review(root / "water.json")
  dest = root / "properties.json"
  if not dest.exists():
    write_json(dest, report)
  if json.dumps(report, sort_keys=True) != json.dumps(load(dest), sort_keys=True):
    raise ValueError("Property calculation changed")
  print({k: v for k, v in report.items() if k.startswith(("minimum", "maximum"))}, pin(dest))
