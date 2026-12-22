"""Declarative component library. Never associate a missing mass with an adjacent power rating."""

from __future__ import annotations
from fractions import Fraction as F
from pathlib import Path
import tomllib
from functools import lru_cache
import pint

HERE = Path(__file__).resolve().parent


def required(ok):
  if not ok:
    raise ValueError("Ambiguous power or mass schedule")


def options(row, ureg):
  s, p = row["nameplate_unit"]
  required((s, p) in (("VA", "W"), ("kVA", "kW")))
  factor = 1000 if s == "kVA" else 1
  # Keep the physical roles separate even though VA and W have equal SI dimensions.
  rated = row["ratings"]
  active = dict(rated)
  bodies = dict(row["mass_kg"])
  required(
    len(active) == len(rated) and len(bodies) == len(row["mass_kg"]) and bodies and bodies.keys() <= active.keys()
  )
  parts = []
  for va, w in rated:
    required(type(va) is type(w) is int and 0 < w <= va)
    if va not in bodies:
      continue
    kg = bodies[va]
    required(type(kg) is str and F(kg) > 0 and (F(kg) * 1000).denominator == 1)
    expected = [va * factor, w * factor, int(1000 * F(kg))]
    comparison = [
      (va * ureg(s)).to("V*A").magnitude,
      (w * ureg(p)).to("W").magnitude,
      (float(kg) * ureg("kg")).to("g").magnitude,
    ]
    required(all(abs(x - y) < 1e-6 for x, y in zip(expected, comparison, strict=True)))
    parts.append(expected)
  return parts


@lru_cache()
def tables():
  data = tomllib.loads((HERE / "nameplate.toml").read_text())
  config = tomllib.loads((HERE / "transfer.toml").read_text())
  ureg = pint.UnitRegistry()
  common = {k: v for k, v in config.items() if k not in data}
  return {k: dict(**common, **config[k], options=options(r, ureg)) for k, r in data.items()}
