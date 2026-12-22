"""Calibrate a shared two-weather capacity table from static LBNL Modelica performance records."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import re
import sys
import json
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "time_series"))
from series_paths import file_sha, check, write, load, fingerprint, digest  # noqa:E402

ORIGIN = "https://raw.githubusercontent.com/lbl-srg/modelica-buildings/v13.0.0/Buildings/"
SOURCES = {
  "ElectricEIR.mo": (
    "Fluid/Chillers/Data/ElectricEIR.mo",
    "sha256:64ffef7ee482579dc04b8663f27697828b40bc670b46ebcca4b604cf0bb6c06b",
  ),
  "biquadratic.mo": (
    "Utilities/Math/Functions/biquadratic.mo",
    "sha256:afdd0546c270f0cdd15a12f4e73d60a01e5caf864a3760c809f76f4ec8a8d5a0",
  ),
}
IMAGE = "docker.io/openmodelica/openmodelica@sha256:a7f9f5f747a6a2ee98bbace787a6946e03d61282fee8ac1058ee71adce05b89d"
FIELDS = "QEva_flow_nominal COP_nominal PLRMin PLRMinUnl PLRMax mEva_flow_nominal mCon_flow_nominal TEvaLvg_nominal TConEnt_nominal TEvaLvgMin TEvaLvgMax TConEntMin TConEntMax capFunT EIRFunT EIRFunPLR etaMotor".split()
NAMES = re.compile(r"record (\w+)\s*=\s*Buildings\.Fluid\.Chillers\.Data\.ElectricEIR\.Generic\s*\((.*?)\)", re.S)
DEFINITION = re.compile(r"(\w+)\s*=\s*(\{[^{}]*\}|[0-9.+ \-*/Ee]+)")
COOL = 667
SUPPLY = [2389, 2944]


def number(v):
  t = v.strip()
  if t.startswith("{") and t.endswith("}"):
    return tuple(F(x) for x in t[1:-1].split(","))
  if m := re.fullmatch(r"([0-9.]+)\s*([*+])\s*([0-9.]+)", t):
    return F(m[1]) + F(m[3]) if m[2] == "+" else F(m[1]) * F(m[3])
  return F(t)


def rational(r):
  t = {k: number(v) for k, v in r.items()}
  check(set(t) == set(FIELDS), "Incomplete water-cooled machine")
  check(len(t["capFunT"]) == len(t["EIRFunT"]) == 6 and len(t["EIRFunPLR"]) == 3, "Different model family")
  return t


def whole(a):
  check(a.denominator == 1, "Rating not integral in stated units")
  return int(a)


def temperature(t):
  return whole((t - F("273.15")) * 100)


def records(body):
  all_records = NAMES.findall(body)
  check(len(all_records) == 159 and len(set(n for n, _ in all_records)) == 159, "Different published catalog")
  entries = {}
  for name, terms in all_records:
    fields = DEFINITION.findall(terms)
    check(len(fields) == len(FIELDS), "Ambiguous parameters")
    entries[name] = dict(fields)
  return entries


def admissible(r):
  if (temperature(r["TEvaLvg_nominal"]), temperature(r["TConEnt_nominal"])) != (COOL, SUPPLY[-1]):
    return "different_reference_pair"
  if not (
    temperature(r["TEvaLvgMin"]) <= COOL <= temperature(r["TEvaLvgMax"])
    and temperature(r["TConEntMin"]) <= min(SUPPLY) <= max(SUPPLY) <= temperature(r["TConEntMax"])
  ):
    return "outside_lift"
  if not (
    0 < r["PLRMin"] <= r["PLRMinUnl"] < 1 <= r["PLRMax"]
    and r["etaMotor"] == 1
    and r["COP_nominal"] > 1
    and r["QEva_flow_nominal"] < 0
  ):
    return "unsupported_performance"
  return "selected"


def curve(a, x, y):
  return sum(c * v for c, v in zip(a, (1, x, x * x, y, y * y, x * y), strict=True))


def ratios(v):
  return [v.numerator, v.denominator]


def rating(row):
  check(admissible(row) == "selected", "Unsupported rating")
  x = F(COOL, 100)
  powers = []
  for t in SUPPLY:
    y = F(t, 100)
    cap = -row["QEva_flow_nominal"] * curve(row["capFunT"], x, y)
    base = cap * curve(row["EIRFunT"], x, y) / row["COP_nominal"]
    check(cap > 0 and base > 0 and cap > -row["QEva_flow_nominal"] / 2, "Invalid performance")
    powers.append(dict(capacity_w=ratios(cap), power_base_w=ratios(base)))
  return dict(
    reference_w=whole(-row["QEva_flow_nominal"]),
    min_ratio=ratios(row["PLRMinUnl"]),
    electric_curve=[ratios(s) for s in row["EIRFunPLR"]],
    evap_g_s=whole(row["mEva_flow_nominal"] * 1000),
    cond_g_s=whole(row["mCon_flow_nominal"] * 1000),
    weather=powers,
  )


def tools(home):
  src = {}
  for key, (remote, seal) in SOURCES.items():
    p = home / key
    check(not p.is_symlink() and file_sha(p) == seal, "Equipment catalog changed")
    first, _, text = p.read_text().partition("\n")
    check(re.fullmatch(r"within [\w.]+;", first), "Unexpected namespace")
    src[key] = text
  rows = records(src["ElectricEIR.mo"])
  selected = [n for n, v in rows.items() if admissible(rational(v)) == "selected"]
  calls = [
    "getVersion();",
    'loadFile("/study/record.mo");',
    'loadFile("/study/poly.mo");',
    "getClassNames(ElectricEIR);",
  ]
  for name in rows:
    calls.extend(f"getDerivedClassModifierValue(ElectricEIR.{name},{p});" for p in FIELDS)
  for name in selected:
    for t in SUPPLY:
      for key in ("capFunT", "EIRFunT"):
        calls.append(f"biquadratic({rows[name][key]},{COOL / 100},{t / 100});")
  calls.append("getErrorString();")
  return src, rows, selected, "\n".join(calls) + "\n"


def execute(home, src, script):
  with TemporaryDirectory(dir=home) as tmp:
    folder = Path(tmp)
    (folder / "record.mo").write_text(src["ElectricEIR.mo"])
    # Only the non-computational icon superclass depends on an external icon library.
    (folder / "poly.mo").write_text(src["biquadratic.mo"].replace("  extends Modelica.Icons.Function;\n", ""))
    (folder / "verify.mos").write_text(script)
    command = [
      "podman",
      "run",
      "--pull=never",
      "--rm",
      "--network",
      "none",
      "--read-only",
      "--cap-drop=all",
      "--pids-limit",
      "120",
      "--security-opt=no-new-privileges",
      "--memory",
      "1500m",
      "--tmpfs",
      "/tmp:rw,size=256m",
      "--env",
      "HOME=/tmp",
      "-v",
      f"{folder}:/study:ro",
      "-w",
      "/tmp",
      IMAGE,
      "omc",
      "/study/verify.mos",
    ]
    return subprocess.run(command, capture_output=True, text=True, check=True, timeout=160).stdout.strip().splitlines()


def collect(home):
  src, rows, selected, script = tools(home)
  response = execute(home, src, script)
  check(
    response[:3] == ['"OpenModelica 1.27.1"', "true", "true"] and response[-1] == '""',
    "OpenModelica did not admit catalog",
  )
  check(response[3] == "{Generic, " + ", ".join(rows) + "}", "Equipment identities ambiguous")
  body = iter(response[4:-1])
  reasons = Counter()
  claims = {}
  models = {}
  for nm, literals in rows.items():
    copy = {p: json.loads(next(body)) for p in FIELDS}
    calc = rational(copy)
    check(calc == rational(literals), "Modifier or quantity disagreement")
    sort = admissible(calc)
    reasons[sort] += 1
    claims[nm] = dict(status=sort, expressions=fingerprint(copy))
    if sort == "selected":
      models[nm] = rating(calc)
  residual = []
  for nm in selected:
    z = rational(rows[nm])
    for t in SUPPLY:
      for k in ("capFunT", "EIRFunT"):
        ref = float(next(body))
        value = float(curve(z[k], F(COOL, 100), F(t, 100)))
        check(math.isfinite(ref) and abs(ref - value) < 1e-12, "Inconsistent biquadratic result")
        residual.append(abs(ref - value))
  check(next(body, None) is None and set(selected) == models.keys(), "Unexpected observations")
  order = sorted(models, key=lambda n: (models[n]["reference_w"], n))
  return dict(
    format="texsys.cold.map/1",
    origins={n: dict(url=ORIGIN + url, source=key) for n, (url, key) in SOURCES.items()},
    image=IMAGE,
    version=json.loads(response[0]),
    method=file_sha(Path(__file__)),
    commands=digest(script.encode()),
    answers=fingerprint(response),
    catalogue=claims,
    summary=dict(reasons),
    coordinates=dict(cold_centi_c=COOL, entering_centi_c=SUPPLY),
    modifiers=len(rows) * len(FIELDS),
    function_calls=len(residual),
    max_absolute_error=max(residual),
    order=order,
    machines=[models[k] for k in order],
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  w = p.parse_args().home.resolve()
  book = collect(w)
  path = w / "catalogue.json"
  if not path.exists():
    write(path, book)
  check(fingerprint(book) == fingerprint(load(path)), "Changed equipment")
  print(book["summary"], book["modifiers"], book["function_calls"], book["max_absolute_error"], file_sha(path))
