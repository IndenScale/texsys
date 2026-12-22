"""Re-encode and rigidly translate complete drawing geometry. Re-run both paired readers on every drawing."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/fixtures"))
import fixture_lab as lab  # noqa: E402
from fixture_paths import file_sha, write, fingerprint, require, Outside  # noqa: E402
from material import regular  # noqa: E402
from texsys.strict_json import load  # noqa: E402
import tripod_proof  # noqa: E402


def shifted(data, dx, dy):
  doc = lab.planar.drawing(data)
  for e in doc.modelspace():
    if e.dxftype() in lab.planar.LINEAR | lab.planar.CURVED:
      e.translate(dx, dy, 0)
  with TemporaryDirectory() as tmp:
    target = Path(tmp) / "trial.dxf"
    doc.saveas(target)
    return target.read_bytes()


def inspect(folder, entry, home, dx, dy):
  records = {}
  refs = {k: Path(k).stem for k in entry["papers"]}
  sheets = {
    k: lab.register_sheet.detect(regular(folder / k)) for k, row in entry["papers"].items() if row["status"] == "pass"
  }
  for n, r in entry["drawings"].items():
    before = r["admission"]
    code = r["code"]
    source = folder / n
    require(file_sha(source) == r["source"], "Drawing changed")
    raw = regular(source)
    try:
      moved = shifted(raw, dx, dy)
      plan = lab.planar.extract(moved)
      choice = lab.webs.match(Path(n).stem, refs, sheets, len(entry["drawings"]) == 1)
      sites, extra = lab.refine(sheets, choice, plan, moved)
      frame = plan.panels[0].geometry()
      observed = dict(
        sites=sites,
        span_um=frame["span_um"],
        units=frame["unit_case"],
        pitch_um=frame["pitch_um"],
        apertures=frame["apertures"],
      )
      rule = dict(family="support", field="fixture", observed=observed, study=lab.tripod.CONDITION)
      lab.tripod.validate(rule)
      valid = tripod_proof.enumerate_valid(rule)
      require(len(set(valid.values())) >= 2, "no_design_freedom")
      if before != "pass":
        records[code] = dict(change="release", prior=r.get("blocker"))
        continue
      old = load(home / "parts" / code / "packet.json")
      original = old["profile"]["recipe"]["observed"]
      same = tripod_proof.describe(valid) == old["certificate"]["proof"]
      change = "same" if observed == original and same else "coordinate" if same else "ruling"
      records[code] = dict(
        change=change,
        current=fingerprint(observed),
        previous=fingerprint(original),
        retained=len(set(map(tuple, original["sites"])) & set(map(tuple, sites))),
        count=len(sites),
        proof=tripod_proof.describe(valid),
        coarse_fine_um=extra["sensitivity"]["max_gap_delta_um"],
      )
    except Outside as exc:
      records[code] = dict(change="blocked" if before != "pass" else "lost", new=str(exc), prior=r.get("blocker"))
  return records


def main(source, release, pin, out):
  home = lab.trusted(release, pin)
  scopes, index = lab.inventory(source)
  lab.check(index == load(home / "inputs.json"), "Changed folders")
  report = load(home / "report.json")
  shift = (200.0, -200.0)
  result = {}
  for k, entry in report["products"].items():
    result.update(inspect(scopes[k], entry, home, *shift))
  lab.trusted(release, pin)
  stats = Counter(r["change"] for r in result.values())
  write(out, dict(dataset=pin, version=file_sha(Path(__file__)), translation=shift, counts=dict(stats), results=result))
  print(dict(stats), file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("source", type=Path)
  p.add_argument("release", type=Path)
  p.add_argument("pin")
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.source.resolve(), a.release.resolve(), a.pin, a.out.resolve())
