"""Small positive, adverse, and boundary cases for power roles. These are not products."""

from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from before import lab, app, file_sha, check, dump, read  # noqa:E402

# Each expectation is an independently authored tuple of role, local object, phase, printed watts.
# A printed limiting value is used only as a study input for that local clause.
CASES = {
  "total": (["Total IT power: 3.0 MW"], [("it", "unspecified", "unspecified", 3000000)]),
  "installed": (["Installed IT capacity: 3 MW"], [("it", "unspecified", "installed", 3000000)]),
  "distinct_stages": (
    ["Initial IT load: 3 MW", "Planned IT load: 9 MW"],
    [("it", "unspecified", "initial", 3000000), ("it", "unspecified", "planned", 9000000)],
  ),
  "distinct_objects": (
    ["Block A: 27 MW IT", "Block B: 18 MW IT"],
    [("it", "blocka", "unspecified", 27000000), ("it", "blockb", "unspecified", 18000000)],
  ),
  "same_number": (
    ["Current IT load: 3 MW", "Future IT load: 3 MW"],
    [("it", "unspecified", "current", 3000000), ("it", "unspecified", "future", 3000000)],
  ),
  "two_values": (["IT power: 3 MW", "IT power: 9 MW"], []),
  "supply": (["Installed electrical power: 3 MW"], []),
  "backup": (["Emergency generator power: 3 MW"], []),
  "ambiguous": (["3 MW capacity"], []),
  "potential": (["Potential expansion to 40 MW"], []),
  "mva": (["Total IT power: 3 MVA"], []),
  "mwh": (["IT load: 15 MWh"], []),
  "milli": (["IT load: 15 mW"], []),
  "negative": (["IT load: -3 MW"], []),
  "invalid_grouping": (["IT power: 1,250 MW"], []),
  "bad_suffix": (["IT capacity: 8 MW per rack"], []),
  "bad_prefix": (["No IT capacity: 8 MW"], []),
  "invisible": (["!Total IT power: 3 MW"], []),
  "estimate": (["IT load: 3 MW + 2 MW planned"], []),
  "not_a_limit": (["Rack density of 5 kW"], []),
  "peak": (["Up to 55 kW per cabinet"], [("rack", "cabinet", "unspecified", 55000)]),
  "small_peak": (["Power density up to 8.6kW per rack"], [("rack", "rack", "unspecified", 8600)]),
  "explicit_peak": (["Max density per rack 15 kW"], [("rack", "rack", "unspecified", 15000)]),
  "nominal": (["Average rack density of 5 kW"], []),
  "negated": (["Cannot support up to 15 kW per rack"], []),
  "nominal_mismatch": (["Average up to 15 kW per rack"], []),
  "not_now": (["Planned rack density up to 20 kW"], [("rack", "rack", "planned", 20000)]),
  "bound_plus": (["Capable of 20+ kW per cabinet"], []),
  "rack_duplicate": (["Up to 15 kW per rack", "Up to 15 kW per rack"], [("rack", "rack", "unspecified", 15000)]),
  "rack_conflict": (["Up to 15 kW per rack", "Up to 25 kW per rack"], []),
  "conflict_hidden": (["Up to 15 kW per rack", "!Up to 25 kW per rack"], []),
  "visibility": (["!Up to 15 kW per rack"], []),
  "per_floor": (["IT load: 2 MW per floor"], [("it", "perfloor", "unspecified", 2000000)]),
  "module": (["6 x 4 MW IT modules"], []),
  "unbound": (["Up to 25 kW per rack", "/ battery enclosure"], []),
  "inconsistent_unit": (["Up to 25 MW per rack"], []),
  "ambiguous_voltage": (["Up to 15 kVA per rack"], []),
  "mixed": (
    ["IT load: 3 MW", "Up to 15 kW per cabinet", "Generator: 20 MW"],
    [("it", "unspecified", "unspecified", 3000000), ("rack", "cabinet", "unspecified", 15000)],
  ),
}


def fixture(lines):
  """A single-page ASCII document in a fixed test font. ! is invisible text for the optical negative."""
  commands = []
  y = 740
  for text in lines:
    invisible = text.startswith("!")
    text = text.removeprefix("!")
    check(text.isascii() and set(text).isdisjoint("()\\\r\n"), "Unsupported test text")
    if text.startswith("/"):
      y += 23
    commands.append(f"BT /F 15 Tf {3 if invisible else 0} Tr 42 {y} Td ({text}) Tj ET")
    y -= 42
  stream = ("\n".join(commands) + "\n").encode()
  objects = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F 4 0 R >> >> /Contents 5 0 R >>",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream",
  ]
  out = bytearray(b"%PDF-1.4\n")
  starts = []
  for i, b in enumerate(objects, 1):
    starts.append(len(out))
    out.extend(f"{i} 0 obj\n".encode() + b + b"\nendobj\n")
  x = len(out)
  out.extend(b"xref\n0 6\n0000000000 65535 f \n")
  for offset in starts:
    out.extend(f"{offset:010} 00000 n \n".encode())
  out.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
  return bytes(out)


def create(root):
  for k, (lines, _) in CASES.items():
    folder = root / k
    folder.mkdir(exist_ok=True, parents=True)
    f = folder / "source"
    if not f.exists():
      f.write_bytes(fixture(lines))
    check(f.read_bytes() == fixture(lines), "Changed diagnostic")
  check({f.name for f in root.iterdir()} == CASES.keys(), "Wrong controls")


def run(w):
  start = monotonic()
  root = w / "probes"
  raw = root / "raw"
  create(raw)
  out = root / "legacy"
  p = app.build(raw, out, workers=4, engine=lab.EPOCH)
  folder, _, index = app.trusted(out, p["receipt"], app.freeze(), raw)
  data = read(folder / "evidence.json")
  check(data.keys() == CASES.keys(), "Lost diagnostic")
  answers = {}
  for k, v in index["groups"].items():
    a = next(iter(data[k]["details"].values()), {})
    answers[k] = dict(
      source=file_sha(raw / k / "source"),
      expected=CASES[k][1],
      observations=a.get("claims", {}),
      tasks=v["tasks"],
      admission=v["admission"],
    )
    if v["tasks"] or a.get("claims"):
      print(k, len(v["tasks"]), [z["scope"] for z in a.get("claims", {}).values()], flush=True)
  record = dict(
    format="texsys.capacity.probes/1",
    code=file_sha(HERE / "probes.py"),
    receipt=p,
    rows=answers,
    seconds=round(monotonic() - start, 5),
  )
  print(dump(w / "controls.json", record), json.dumps(p["summary"])[:100])


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("work", type=Path)
  run(a.parse_args().work.resolve())
