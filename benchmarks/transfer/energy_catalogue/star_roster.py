"""Freeze two complete anonymous public exports, check row bytes, and partition by owner before reading tests."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from io import BytesIO, StringIO
from pathlib import Path
import csv
import sys
import unicodedata

import networkx as nx
from pyarrow import string
from pyarrow.csv import ConvertOptions, ParseOptions, read_csv

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "support"))
from origins import check, digest, emit, pin, load  # noqa: E402
from guide_baseline import mixed, tables, TOOLS  # noqa: E402

CATALOGUES = {
  "ups": (
    "ifxy-2uty",
    875,
    "1b52d46ce6e742d36c08758be8584934cc34331d0d98282674a5014560c04be1",
    "fa466c311e94983acf4fe8744e59148321825d71bb59b86bb9429287a76c0a43",
  ),
  "server": (
    "qifb-fcj2",
    446,
    "0094a1b3cac99896150e00a55ee357e4e2b60d7fea6b5f43a9f1ecc1a9c14ba9",
    "a8e61b5ce15922719ca7dace57ee58c8cbb494855c9d3d5805113ac26f1e9cc0",
  ),
}
PHASES = ("dev", "first", "second")
RATIO = dict(zip(PHASES, [3, 1, 1], strict=True))


def clean(s):
  return "".join(k for k in unicodedata.normalize("NFKC", s).casefold() if k.isalnum())


def chunks(blob):
  # split only on CR and LF inside UTF-8, consuming all physical lines of a quoted record
  stream = StringIO(blob.decode("utf-8"), newline="")
  parts = stream.readlines()
  rows = csv.reader(parts, strict=True)
  lo = 0
  for row in rows:
    hi = rows.line_num
    yield row, "".join(parts[lo:hi]).encode("utf-8")
    lo = hi
  check(lo == len(parts), "Trailing fragment")


def check_two(blob):
  records = list(chunks(blob))
  header = records[0][0]
  check(
    len(header) == len(set(header)) and b"".join(raw for _, raw in records) == blob,
    "Duplicate column or changed spelling",
  )
  table = read_csv(
    BytesIO(blob),
    parse_options=ParseOptions(newlines_in_values=True, ignore_empty_lines=False),
    convert_options=ConvertOptions(
      column_types=dict.fromkeys(header, string()), strings_can_be_null=False, quoted_strings_can_be_null=False
    ),
  )
  check(table.column_names == header and table.num_rows == len(records) - 1, "Column or row disagreement")
  for idx, r in enumerate(table.to_pylist(), 1):
    check([r[k] for k in header] == records[idx][0], "Cell disagreement")
  return records


def distribute(rows):
  owners = nx.Graph()
  for key, r in rows.items():
    owners.add_node(key)
    owners.add_edges_from((key, "owner/" + v) for v in sorted(set([r["partner"], r["brand"]])) if v)
  parts = []
  for g in nx.connected_components(owners):
    keys = sorted(k for k in g if k in rows)
    parts.append((len(keys), digest("\t".join(keys).encode()), keys))
  total = Counter(v["kind"] for v in rows.values())
  assigned = defaultdict(Counter)
  families = {}
  for size, name, keys in sorted(parts, key=lambda t: (-t[0], t[1])):
    add = Counter(rows[k]["kind"] for k in keys)

    def gap(phase):
      def delta(kind):
        scale = total[kind]
        residual = 5 * assigned[phase][kind] - RATIO[phase] * scale
        return Fraction((residual + 5 * add[kind]) ** 2 - residual**2, 25 * scale**2)

      return sum(delta(kind) for kind in total)

    best = min(PHASES, key=gap)
    assigned[best].update(add)
    families[name] = dict(phase=best, counts=dict(add), size=size)
    for k in keys:
      rows[k].update(phase=best, family=name)
  return families, assigned


def obtain(w):
  rows = {}
  receipts = {}
  bytes_by_id = {}
  for kind, (handle, count, signature, dictionary) in CATALOGUES.items():
    source = w / "input" / (handle + ".csv")
    meta = w / "input" / (handle + "-meta.json")
    check(pin(source) == "sha256:" + signature and pin(meta) == "sha256:" + dictionary, "Source changed")
    data = source.read_bytes()
    doc = load(meta)
    (header, prefix), *records = check_two(data)
    check(
      doc["id"] == handle
      and [c["name"] for c in doc["columns"]] == header
      and len(records) == count == int(doc["columns"][0]["cachedContents"]["count"]),
      "Dataset coverage disagreement",
    )
    check(
      [c["fieldName"] for c in doc["columns"][:5]]
      == ["pd_id", "energy_star_partner", "brand_name", "model_name", "model_number"],
      "Changed identity semantics",
    )
    check(len({r[0] for r, _ in records}) == count, "Colliding public identifiers")
    receipts[kind] = dict(
      source=pin(source),
      dictionary=pin(meta),
      url="https://data.energystar.gov/api/v3/views/" + handle + "/export.csv",
      header=digest(prefix),
      columns=len(header),
      count=count,
      as_of=doc["rowsUpdatedAt"],
    )
    bytes_by_id[kind] = data
    for j, (r, b) in enumerate(records):
      handle_id = r[0]
      check(handle_id.isascii() and handle_id.isdecimal(), "Unexpected row identifier")
      label = "R" + digest((kind + ":" + handle_id).encode())[7:31]
      check(label not in rows, "Aliased row")
      row_bytes = prefix + b
      bytes_by_id[label] = row_bytes
      rows[label] = dict(
        kind=kind,
        entry=handle_id,
        index=j,
        raw=digest(b),
        sha=digest(row_bytes),
        partner=clean(r[1]),
        brand=clean(r[2]),
        model=clean(r[4]),
      )
  families, counts = distribute(rows)
  identity = Counter((r["kind"], r["brand"], r["model"]) for r in rows.values() if r["brand"] and r["model"])
  subjects = dict(
    format="texsys.energy.materials/1",
    sources=receipts,
    records=rows,
    models=Counter(x[0] for x in identity),
    multiple=Counter(x[0] for x, v in identity.items() if v > 1),
    families=families,
    counts=counts,
    script=pin(Path(__file__)),
    protocol=pin(HERE / "protocol.md"),
    runner=pin(HERE.parent / "support" / "guide_baseline.py"),
    common=pin(HERE.parent / "support" / "origins.py"),
    old=TOOLS,
  )
  return subjects, bytes_by_id


def ordered(registry, phase):
  if phase == "original":
    return {k: dict(sha=v["source"]) for k, v in registry["sources"].items()}
  check(phase in PHASES, "Wrong population")
  return {k: r for k, r in registry["records"].items() if r["phase"] == phase}


def seal(w):
  doc, blobs = obtain(w)
  for phase in ("original", *PHASES):
    for label in ordered(doc, phase):
      f = w / "blind" / phase / label / "table.csv"
      f.parent.mkdir(parents=True, exist_ok=True)
      if not f.exists():
        f.write_bytes(blobs[label])
      check(pin(f) == digest(blobs[label]), "Reused wrong slice")
  stamp = emit(w / "roster.json", doc)
  print(stamp, doc["counts"], len(doc["families"]), doc["models"], doc["multiple"], flush=True)


def verify(w, ref):
  doc, blobs = obtain(w)
  check(pin(w / "roster.json") == ref and load(w / "roster.json") == doc, "Inventory mismatch")
  for phase in ("original", *PHASES):
    area = w / "blind" / phase
    index = ordered(doc, phase)
    check(not area.is_symlink() and {d.name for d in area.iterdir()} == index.keys(), "Missing or extra items")
    for label in index:
      path = area / label
      check(
        not path.is_symlink()
        and list(path.iterdir()) == [path / "table.csv"]
        and pin(path / "table.csv") == index[label]["sha"] == digest(blobs[label]),
        "Changed row evidence",
      )
  return doc


def baseline(w, ref, mode, phase):
  from time import monotonic

  doc = verify(w, ref)
  rows = ordered(doc, phase)
  t = monotonic()
  block = (mixed if mode == "mixed" else tables)(w, w / "blind" / phase, w / "old" / phase / mode, phase, rows)
  elapsed = round(monotonic() - t, 6)
  check(doc == verify(w, ref) and rows.keys() == block["groups"].keys(), "Lost inputs during old path")
  counts = Counter(r["admission" if mode == "mixed" else "status"] for r in block["groups"].values())
  token = emit(
    w / "old" / phase / (mode + ".json"),
    dict(roster=ref, phase=phase, mode=mode, method=TOOLS[mode], seconds=elapsed, states=counts, **block),
  )
  print(token, mode, phase, counts, elapsed, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("seal", *TOOLS))
  p.add_argument("pin", nargs="?")
  p.add_argument("phase", nargs="?", choices=("original", *PHASES))
  a = p.parse_args()
  if a.action == "seal":
    seal(a.home.resolve())
  else:
    baseline(a.home.resolve(), a.pin, a.action, a.phase)
