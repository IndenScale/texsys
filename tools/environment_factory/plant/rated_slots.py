"""Compact integer form of independently decoded curves for use inside the standalone judge."""

from __future__ import annotations
from fractions import Fraction as F
from math import ceil, floor


def exactly(v):
  if v.denominator != 1:
    raise ValueError("Cannot represent coefficient")
  return v.numerator


def compress(machine):
  coeff = [exactly(F(*z) * 100000000) for z in machine["electric_curve"]]
  floor_ratio = F(*machine["min_ratio"])
  parts = [machine["reference_w"], machine["evap_g_s"], machine["cond_g_s"], *coeff]
  if coeff[0] <= 0 or coeff[2] <= 0 or coeff[1] + 2 * floor_ratio * coeff[2] < 0:
    raise ValueError("Nonmonotone compressor input in declared load interval")
  for point in machine["weather"]:
    q = F(*point["capacity_w"])
    p = F(*point["power_base_w"])
    parts.extend([ceil(floor_ratio * q), floor(q), ceil(p)])
  return parts


def equipment(book):
  if book["coordinates"] != {"cold_centi_c": 667, "entering_centi_c": [2389, 2944]} or len(book["machines"]) != len(
    book["order"]
  ):
    raise ValueError("Different weather")
  return [compress(k) for k in book["machines"]]
