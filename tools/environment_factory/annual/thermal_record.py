"""Extract static water-to-water data by querying OpenModelica. No source from a design is executable."""

from __future__ import annotations
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from annual_rows import lib, check, digest, require, file_sha, fingerprint  # noqa:E402

IMAGE = "docker.io/openmodelica/openmodelica@sha256:a7f9f5f747a6a2ee98bbace787a6946e03d61282fee8ac1058ee71adce05b89d"
SOURCE = "https://raw.githubusercontent.com/lbl-srg/modelica-buildings/v13.0.0/Buildings/Fluid/HeatPumps/ModularReversible/Data/TableData2D/EN14511/WAMAK_WaterToWater_220kW.mo"
REFERENCE = "sha256:a619ac9e74944dff6249c1a3398f2f6382fae093c001914f777cd8a257948042"
ATTRIBUTES = (
  "tabUppBou",
  "tabPEle",
  "tabQCon_flow",
  "use_TEvaOutForTab",
  "use_TConOutForTab",
  "mEva_flow_nominal",
  "mCon_flow_nominal",
  "dpEva_nominal",
  "dpCon_nominal",
)
BOUND = "GenericHeatPump"


def table(field):
  compact = field.strip()
  require(
    compact[0] == "[" and compact[-1] == "]" and re.fullmatch(r"[0-9.\s,;\-]+", compact[1:-1]), "non_literal_table"
  )
  rows = [[F(v.strip()) for v in row.split(",")] for row in compact[1:-1].split(";")]
  require(len(rows) > 1 and len(set(map(len, rows))) == 1, "ragged_table")
  return rows


def whole(n):
  require(n.denominator == 1, "non_integral_grid")
  return int(n)


def temperature(k):
  return whole(k - F("273.15"))


def constants(pairs):
  fields = dict(pairs)
  check(len(fields) == len(ATTRIBUTES) and set(fields) == set(ATTRIBUTES), "Missing device parameters")
  require((fields["use_TEvaOutForTab"], fields["use_TConOutForTab"]) == ("false", "true"), "temperature_axes")
  out = {}
  for k in ["Eva", "Con"]:
    raw = fields["m" + k + "_flow_nominal"].replace(" ", "")
    term = re.fullmatch(r"([0-9.]+)/3600\*997", raw)
    require(term, "mass_flow_basis")
    out[k] = dict(rate_lh=whole(F(term[1]) * 1000), pressure_pa=whole(F(fields["dp" + k + "_nominal"])))
    require(0 < out[k]["rate_lh"] <= 10**6 and 0 < out[k]["pressure_pa"] <= 10**6, "invalid_hydraulics")
  bounds = [(temperature(x), temperature(y)) for x, y in table(fields["tabUppBou"])]
  require(all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(bounds, bounds[1:])), "invalid_envelope")
  p = table(fields["tabPEle"])
  q = table(fields["tabQCon_flow"])
  require(p[0] == q[0] and p[0][0] == 0 and [v[0] for v in p] == [v[0] for v in q], "different_grid")
  inlet = [temperature(t) for t in p[0][1:]]
  outlet = [temperature(r[0]) for r in p[1:]]
  require(inlet == sorted(set(inlet)) and outlet == sorted(set(outlet)), "repeated_axis")
  usable = []
  omitted = []
  for cold, i in enumerate(inlet, 1):
    permitted = [y for x, y in bounds if x <= i]
    for hot, t in enumerate(outlet, 1):
      loss = whole(p[hot][cold])
      heat = whole(q[hot][cold])
      require(0 <= loss <= heat and (heat == 0 or heat > loss > 0), "invalid_heat_balance")
      if not permitted or i > bounds[-1][0] or t > permitted[-1] or not heat:
        omitted.append([i, t, loss, heat])
        continue
      require(t > i, "negative_lift")
      usable.append([i, t, loss, heat])
  require(usable, "empty_grid")
  return dict(
    bounds=[list(z) for z in bounds],
    flows=out,
    rows=usable,
    excluded=omitted,
    columns=["inlet_c", "outlet_c", "electric_w", "thermal_w"],
    density_kg_m3=997,
  )


def extract(raw):
  check(digest(raw) == REFERENCE, "Changed equipment source")
  head, _, body = raw.decode().partition("\n")
  check(re.fullmatch(r"within [\w.]+;", head), "Unverified namespace")
  name = re.match(r"record (\w+)\s", body)[1]
  parent = re.search(r"extends\s+([\w.]+)\(", body)[1]
  check(parent.rsplit(".", 1)[1] == BOUND, "Different device model")
  script = ["getVersion();", 'loadFile("/study/record.mo");', "getClassNames();"]
  script.extend(f"getExtendsModifierValue({name},{parent},{attribute});" for attribute in ATTRIBUTES)
  script.append("getErrorString();")
  entry = "\n".join(script) + "\n"
  with TemporaryDirectory(dir=Path.cwd().resolve().parent) as tmp:
    path = Path(tmp)
    (path / "record.mo").write_text(body)
    (path / "read.mos").write_text(entry)
    command = [
      "podman",
      "run",
      "--pull=never",
      "--network",
      "none",
      "--rm",
      "--read-only",
      "--cap-drop=all",
      "--pids-limit",
      "120",
      "--security-opt=no-new-privileges",
      "--memory",
      "1024m",
      "--tmpfs",
      "/tmp:rw,size=256m",
      "--env",
      "HOME=/tmp",
      "-v",
      f"{path}:/study:ro",
      "-w",
      "/tmp",
      IMAGE,
      "omc",
      "/study/read.mos",
    ]
    compiler = subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
    response = compiler.stdout.strip().splitlines()
  check(
    response[0] == '"OpenModelica 1.27.1"'
    and response[1:3] == ["true", "{" + name + "}"]
    and response[-1] == '""'
    and len(response) == 4 + len(ATTRIBUTES),
    "Unresolved Modelica properties",
  )
  fields = dict(zip(ATTRIBUTES, response[3:-1], strict=True))
  view = constants(fields)
  original = {}
  for key in ATTRIBUTES:
    pattern = rf"\b{key}(?:\(displayUnit=\"kPa\"\))?\s*=\s*(\[[^\]]+\]|[a-z0-9.*/]+)"
    (token,) = re.findall(pattern, body)
    original[key] = token
  check(constants(original) == view, "OpenModelica and literal record disagree")
  return dict(
    format="texsys.plant.water_map/1",
    origin=SOURCE,
    raw=REFERENCE,
    engine=IMAGE,
    version=response[0].strip('"'),
    instrument=file_sha(Path(__file__)),
    class_name=name,
    command=entry,
    answers=fields,
    result=fingerprint(fields),
    data=view,
  )


def checked(source, attestation, pin):
  check(file_sha(source) == REFERENCE and file_sha(attestation) == pin, "Changed plant or record")
  result = lib.load(attestation)
  check(
    result["raw"] == REFERENCE
    and result["engine"] == IMAGE
    and result["instrument"] == file_sha(Path(__file__))
    and result["result"] == fingerprint(result["answers"])
    and result["data"] == constants(result["answers"]),
    "Changed map",
  )
  return result["data"]


if __name__ == "__main__":
  root = Path(sys.argv[1]).resolve()
  case = extract((root / "links/record.mo").read_bytes())
  dest = root / "water.json"
  if not dest.exists():
    lib.write(dest, case)
  check(fingerprint(lib.load(dest)) == fingerprint(case), "Record replay differs")
  print(case["version"], len(case["data"]["rows"]), len(case["data"]["excluded"]), file_sha(dest))
