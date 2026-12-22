"""Re-extract the project facts from the council's Annex 13, without OCR or online services."""

import csv
import hashlib
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SOURCES = {
  "annex": (860, "0563839532a6a16b9102b332ba7443193051bdd889b0af4a2ffcaf6083fac22b"),
  "plans": (868, "a54772faa2f6b0f5fe400491a43d9103a4482e72a2025bb949ca2792a4f218e2"),
  "bill": (879, "22fcf2baef5d348d34511e5c92f46099b674a6efcface992a4845a1141ea9c35"),
}


def number(value):
  return float(value.replace(".", "").replace(",", "."))


def read_pdf(folder, name):
  doc, expected = SOURCES[name]
  path = folder / f"{name}.pdf"
  if not path.exists():
    path = folder / f"{doc}docpub.pdf"
  if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
    raise ValueError(f"{path}: check the revision against the council source")
  return path


def extract(folder):
  for name in SOURCES:
    read_pdf(folder, name)
  text = subprocess.check_output(
    ["pdftotext", "-layout", "-f", "80", "-l", "91", str(read_pdf(folder, "annex")), "-"], encoding="utf-8"
  )
  design, observations, circuits = [], [], []
  for page, raw in enumerate(text.rstrip("\f").split("\f"), 80):
    table = "\n".join(" ".join(line.split()) for line in raw.splitlines())
    panel, circuit = re.search(r"CENTRO DE MANDO (\d). CIRCUITO (\d)", table).groups()
    code = f"C{panel}{circuit}"
    rows = re.findall(
      r"^(\d+) (?:(de|R\d+|\d+\.\d+|13) )?(R\d+|\d+\.\d+|13) (\d+) Cu(?:/([.\d]+))? Ent.Bajo Tubo RV-K 3 Unp. "
      r"([\d,]+) (?:(\d+) )?(?:(\d+)/(\d+) )?(\d+)x(\d+) (\d+)/(\d+) (\d+)\b",
      table,
      re.M,
    )
    nodes = dict(
      (key, (number(w), number(v), number(pct)))
      for key, v, pct, w in re.findall(
        r"^(R\d+|\d+\.\d+|13) -[\d,]+ ([\d,]+) ([\d,]+)\*? \(-?([\d.,]+) W\)", table, re.M
      )
    )
    # Right-hand short-circuit column. Join on BOTH the terminal and the line number.
    faults = {}
    for idx, src, dest, *_ in rows:
      key = " ".join(x for x in (idx, src, dest) if x)
      match = re.search(
        r"(?:^| )" + re.escape(key) + r" ([\d,]+) (?:15 )?([.\d,]+)(?: ([\d,]+))?(?: 10;.*)?$", table, re.M
      )
      if match:
        start, end, duration = match.groups()
        faults[idx, dest] = (number(start), number(end), number(duration) if duration else "")
    if not (len(rows) == len(nodes) == len(faults) == table.count("RV-K")):
      raise ValueError(
        (
          page,
          len(rows),
          len(nodes),
          len(faults),
          table.count("RV-K"),
          set((r[0], r[2]) for r in rows) - faults.keys(),
          nodes.keys() - set(r[2] for r in rows),
        )
      )
    if not all(s in table for s in ("Trifásica 400, Monofásica 230", "máx.(%): 3", "0,9", "12 15 ", "XLPE, EPR: 20")):
      raise ValueError((page, "unexpected design basis"))
    source = number(re.search(r"0 400 0 \(([\d.,]+) W\)", table).group(1))
    rating, rcd, ma = rows[0][6:9]
    curves = re.search(r"10;([^\n]*)", table)[1].strip()
    circuits.append([code, page, 400, 230, 0.9, 3, 20, rating, rcd, ma, 12, 15, curves, source])
    for idx, src, dest, length, xu, amps, _, _, _, cores, section, capacity, factor, tube in rows:
      watts, volts, pct = nodes[dest]
      design.append(
        [
          code,
          idx,
          src if src and src != "de" else "CM",
          dest,
          length,
          "Cu",
          "RV-K",
          cores,
          section,
          xu,
          capacity,
          factor,
          tube,
          watts,
        ]
      )
      observations.append([code, idx, number(amps), volts, pct, *faults[idx, dest]])
  if len(circuits) != 12:
    raise ValueError("Missing pages")
  return {
    "circuits": [
      [
        "net",
        "page",
        "u_ll",
        "u_ln",
        "pf",
        "limit_pct",
        "temp_c",
        "breaker_a",
        "rcd_a",
        "rcd_ma",
        "fault_ka",
        "breaking_ka",
        "curves",
        "source_w",
      ],
      *circuits,
    ],
    "spans": [
      [
        "net",
        "line",
        "start",
        "end",
        "length_m",
        "metal",
        "cable",
        "cores",
        "mm2",
        "xu_mohm_m",
        "ampacity_a",
        "factor",
        "tube_mm",
        "load_w",
      ],
      *design,
    ],
    "observed": [
      ["net", "line", "amps", "volts", "drop_pct", "fault_start_ka", "fault_end_a", "thermal_s"],
      *observations,
    ],
  }


if __name__ == "__main__":
  import io

  for name, rows in extract(Path(sys.argv[1])).items():
    stream = io.StringIO()
    csv.writer(stream, lineterminator="\n").writerows(rows)
    output = HERE / f"{name}.csv"
    if "--write" in sys.argv[2:]:
      output.write_text(stream.getvalue(), encoding="utf-8")
    elif output.read_text(encoding="utf-8") != stream.getvalue():
      raise SystemExit(f"Mismatch against {output}")
