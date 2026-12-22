"""Choose one instrument for two or more complete load cycles in each declared source directory."""

from __future__ import annotations
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, BadZipFile
import sys
from xml.etree.ElementTree import ParseError
from defusedxml.common import DefusedXmlException
import numpy as np
import openpyxl
from python_calamine import CalamineWorkbook, CalamineError

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import rig  # noqa: E402
from rig import kernel, proof, recipe, solve, packet, equivalence, judge, stroke, reader  # noqa: E402
from travel_paths import lib, require, check, digest, Outside, fingerprint, source_batch  # noqa: E402
import material_sets as lots  # noqa: E402

__all__ = ["kernel", "proof", "recipe", "solve", "packet", "equivalence", "judge"]
SCOPE = dict(
  rig.SCOPE,
  project="repeat-rig",
  version="14.1.0",
  title="Dimension a single measurement stand for a set of observed cycles",
)


def dependencies():
  return dict(parent=source_batch.freeze(rig), common=lib.file_sha(Path(lots.__file__)))


def axes(rows):
  title = ["No.", "Force", "Unit", "Displacement", "Unit", "Judge"]
  headers = [(i, j) for i, row in enumerate(rows[:12]) for j in range(len(row)) if list(row[j : j + 6]) == title]
  require(len(headers) == 1, "unresolved_companion_header")
  i, j = headers[0]
  x = []
  f = []
  done = False
  for row in rows[i + 1 :]:
    seq = list(row[j : j + 6])
    if all(v in (None, "") for v in seq):
      done = True
      continue
    require(
      not done and len(seq) == 6 and seq[0] == len(x) + 1 and seq[2] == "gf" and seq[4] == "mm" and seq[5] == "OK",
      "companion_record",
    )
    require(all(type(seq[k]) in (int, float) for k in (0, 1, 3)), "derived_or_text_axis")
    x.append(reader.exact(seq[3], 1000))
    f.append(reader.exact(seq[1], 1000))
  require(100 <= len(x) <= reader.ROWS, "companion_count")
  return reader.checksum(x, f)


def companion(blob):
  # The raw reader has already bounded all archive members. Parse no macros, formulas or external targets.
  try:
    with ZipFile(BytesIO(blob)) as archive:
      require(
        not any("vba" in s.lower() or s.startswith("xl/externalLinks/") for s in archive.namelist()),
        "external_workbook",
      )
    with CalamineWorkbook.from_filelike(BytesIO(blob)) as book:
      require(book.sheet_names[0].strip().casefold() == "rawdata", "unresolved_companion")
      data = book.get_sheet_by_index(0)
      require(data.end[0] < 30000 and data.end[1] < 96, "companion_shape")
      first = axes(data.to_python(skip_empty_area=False))
    other = openpyxl.load_workbook(BytesIO(blob), read_only=True, data_only=False, keep_links=False)
    try:
      sheet = other.worksheets[0]
      require(
        sheet.title.strip().casefold() == "rawdata" and 0 < sheet.max_row <= 30000 and 0 < sheet.max_column <= 96,
        "missing_companion_range",
      )
      second = axes(list(sheet.iter_rows(values_only=True)))
      require(first == second, "companion_reader_mismatch")
    finally:
      other.close()
    return first
  except Outside:
    raise
  except (
    OSError,
    BadZipFile,
    IndexError,
    AttributeError,
    KeyError,
    TypeError,
    ValueError,
    RuntimeError,
    CalamineError,
    ParseError,
    DefusedXmlException,
    openpyxl.utils.exceptions.InvalidFileException,
  ) as exc:
    raise Outside("invalid_companion") from exc


def union(facts):
  require(len(facts) >= 2 and all(q["gap_um"] == stroke.DISTANCE for q in facts), "insufficient_or_mixed_cycles")

  def combined(label):
    values = np.asarray([v for f in facts for v in f[label]], dtype=np.int64).T
    return stroke.skyline(values) if label == "separation" else stroke.maxima(*values)

  result = dict(
    travel_um=max(f["travel_um"] for f in facts),
    peak_mgf=max(f["peak_mgf"] for f in facts),
    loss_2=max(f["loss_2"] for f in facts),
    gap_um=stroke.DISTANCE,
    stroke=combined("stroke"),
    energy=combined("energy"),
    separation=combined("separation"),
  )
  kernel.validate(recipe(result))
  return result


def project(doc):
  blob = doc.read(reader.LENGTH)
  try:
    run = reader.read(blob)
  except Outside as e:
    if str(e) != "derived_workbook_out_of_scope":
      raise
    return dict(kind="companion", pairs=companion(blob)), None
  path = stroke.convert(run)
  observations = stroke.supports(path)
  return dict(
    kind="cycle", pairs=run.trace["raw_pairs"], series=run.trace, loop=path.meta, observation=fingerprint(observations)
  ), observations


def extract_set(documents):
  require(len(documents) <= 96 and sum(d.size for d in documents) <= 128 * 1024**2, "duty_set_budget")
  audit = {}
  records = {}
  blockers = []
  for doc in documents:
    item = audit[doc.key] = dict(raw=doc.seal)
    try:
      details, values = project(doc)
      item.update(details)
      if values:
        if details["pairs"] in records:
          check(records[details["pairs"]] == values, "Conflicting sample reduction")
        records[details["pairs"]] = values
    except Outside as exc:
      item["blocker"] = str(exc)
      blockers.append(str(exc))
  copies = [v["pairs"] for v in audit.values() if v.get("kind") == "companion"]
  result = dict(
    documents=audit, cycles=len(records), comparisons=len(copies), matched=sum(x in records for x in copies)
  )
  if blockers:
    return dict(result, blocker=blockers[0] if len(set(blockers)) == 1 else "unresolved_members"), []
  if any(v not in records for v in copies):
    return dict(result, blocker="companion_conflict"), []
  if len(records) < 2:
    return dict(result, blocker="requires_two_distinct_cycles"), []
  facts = union(list(records.values()))
  prior = [proof.solve(recipe(v))[0] for v in records.values()]
  if not all(prior):
    return dict(result, blocker="unsupported_individual_cycle"), []
  shared = proof.solve(recipe(facts))[0]
  result["common"] = lots.common(prior, shared)
  if not result["common"]:
    return dict(result, blocker="no_common_stand"), []
  result["individual_optima"] = [v["value"] for v in prior]
  result["common_optimum"] = shared["value"]
  result["supports"] = fingerprint(facts)
  ref = fingerprint(sorted(records))
  return result, [(ref, dict(observed=facts, group=ref, report=result))]


def observe(raw):
  item = rig.loads(raw.decode())
  body = item["body"]
  result = body["report"]
  facts = body["observed"]
  check(
    item["format"] == source_batch.FORMAT
    and body["group"] == item["member"]
    and item["dependency"] == fingerprint(result)
    and result["supports"] == fingerprint(facts),
    "Invalid combined measurement",
  )
  keys = {p["pairs"] for p in result["documents"].values() if p["kind"] == "cycle"}
  check(
    len(keys) == result["cycles"] >= 2
    and fingerprint(sorted(keys)) == body["group"]
    and result["comparisons"] == result["matched"],
    "Incomplete measurement set",
  )
  return facts, dict(
    source=digest(raw),
    facts=fingerprint(facts),
    membership=item["source"],
    group=item["member"],
    method=item["engine"],
    evidence=item["dependency"],
  )


def prompt(record):
  return """Dimension ONE stand for all measured cycles in the source group. The supports
below are the union constraints. Do not change arms or instruments between
cycles. Work storage and dissipation limits apply to each cycle separately
with recovery between tests.\n\n""" + rig.prompt(record).replace(
    "one measured switch or spring cycle", "the recorded switch or spring cycles"
  )


if __name__ == "__main__":
  raise SystemExit(lots.cli(sys.modules[__name__]))
