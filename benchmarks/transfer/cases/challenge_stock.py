"""Re-encode, translate, add foreign geometry or change the aperture inventory on every available cut drawing."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/flatstock"))
import stock  # noqa: E402
from stock import local, contours, batches, recipe  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from material import discover  # noqa: E402


def mutate(data, mode):
  doc = contours.P.drawing(data)
  source = doc.modelspace()
  if mode == "reencode":
    pass
  elif mode == "move":
    for obj in source:
      obj.translate(211.375, -181.875, 0)
  elif mode == "unit":
    doc.header["$INSUNITS"] = 0
  elif mode in ("open", "invisible", "multiple"):
    lines = contours.curves(contours.transformed(doc), 1, contours.COARSE)
    x, y = contours.sh.total_bounds(lines)[2:]
    if mode == "open":
      source.add_line((x + 1, y + 1), (x + 2, y + 1))
    else:
      e = source.add_circle((x + 4, y + 4), 1)
      if mode == "invisible":
        e.dxf.invisible = 1
  elif mode == "aperture":
    scale = 25.4 if doc.header["$INSUNITS"] == 1 else 1
    ls = contours.curves(contours.transformed(doc), scale, contours.COARSE)
    b = contours.sh.total_bounds(ls)
    origin = (b[:2] + b[2:]) / 2
    face = contours.project(ls, origin, contours.GRID).face
    p = face.representative_point()
    rad = min(p.distance(face.boundary) * 0.36, 1.25)
    local.require(rad >= 0.10, "no_clear_target")
    source.add_circle(((p.x + origin[0]) / scale, (p.y + origin[1]) / scale), rad / scale)
  else:
    raise ValueError(mode)
  with TemporaryDirectory() as temp:
    name = Path(temp) / "source.dxf"
    doc.saveas(name)
    return name.read_bytes()


def inspect(unit, mode, original, expected, policy):
  try:
    raw = mutate(unit.source.read(), mode)
  except local.Outside as e:
    return dict(status="unavailable", reason=str(e))
  try:
    observed, proof = contours.observe(raw)
  except local.Outside as e:
    return dict(
      status="ok" if mode in ("unit", "open", "invisible", "multiple") else "lost",
      reason=str(e),
      source=local.digest(raw),
    )
  receipt = dict(source=local.digest(raw), observation=local.fingerprint(observed))
  if mode in ("unit", "open", "invisible", "multiple"):
    return dict(status="incorrect_admission", **receipt)
  first = {tuple(q) for q in original["boxes"]}
  revised = {tuple(q) for q in observed["boxes"]}
  same = original == observed
  receipt.update(retained=len(first & revised), count=len(revised), before=len(first))
  if mode == "aperture":
    correct = (
      len(revised) == len(first) + 1
      and first < revised
      and unit.source.seal != receipt["source"]
      and proof["source"] == receipt["source"]
    )
    verdict = "updated" if correct else "stale_or_drift"
    if expected and correct:
      r = recipe(observed)
      challenge = stock.kernel.assess(r, expected["plan"])[1]
      value = stock.proof.calculate(r, expected)
      batches.check((challenge["value"] if challenge else None) == value, "Revalidation conflict")
      receipt["original_candidate"] = "still_covers" if value else "fails"
      lineage = dict(
        origin="urn:" + proof["source"],
        seal=proof["source"],
        extractor=policy,
        facts=proof["facts"],
        evidence=local.fingerprint(proof),
      )
      revised_contract = batches.qualified.bind(r, lineage, stock.kernel)
      receipt["recomputed"] = revised_contract["digest"]
    return dict(status=verdict, **receipt)
  return dict(status="same" if same else "changed", **receipt)


def experiment(source, release, pin, out):
  batches.check(not out.exists(), "Preserve previous measurements")
  home = batches.trusted(stock, release, pin)
  units, index = discover(source)
  batches.check(index == load(home / "inputs.json"), "Changed input")
  report = load(home / "report.json")
  records = {}
  counts = {}
  for code, row in report["subjects"].items():
    if row["stage"] == "input":
      continue
    directory = home / "parts" / code
    facts = load(directory / "observation.json")["facts"]
    packet = load(directory / "packet.json") if row["admission"] == "pass" else None
    answer = packet["choices"]["reference"] if packet else None
    cases = {}
    for mode in ("reencode", "move", "unit", "open", "multiple", "invisible", "aperture"):
      response = inspect(units[code], mode, facts, answer, report["engine"])
      if answer and response.get("recomputed"):
        batches.check(packet["profile"]["digest"] != response["recomputed"], "Unchanged contract")
      cases[mode] = response
      counts.setdefault(mode, Counter())[response["status"]] += 1
    records[code] = cases
  batches.trusted(stock, release, pin)
  result = dict(
    format="texsys.imaging.changes/1",
    snapshot=pin,
    version=local.file_sha(Path(__file__)),
    counts={k: dict(v) for k, v in counts.items()},
    measurements=records,
  )
  local.write(out, result)
  print(result["counts"], local.file_sha(out))


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("source", type=Path)
  cli.add_argument("release", type=Path)
  cli.add_argument("pin")
  cli.add_argument("out", type=Path)
  args = cli.parse_args()
  experiment(args.source, args.release, args.pin, args.out)
