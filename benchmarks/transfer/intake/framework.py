"""Independent framework extraction from the complete pinned firmware tree, never run on user material."""

from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools/environment_factory"
sys.path.insert(0, str(FACTORY))
from intake import read_study, materialize, file_sha, write, digest, encode  # noqa: E402
from contacts import qmk_api  # noqa: E402


def checked(info):
  cols = info.get("matrix_size", {}).get("cols")
  rows = info.get("matrix_size", {}).get("rows")
  if info.get("parse_errors") or type(rows) is not int or type(cols) is not int:
    return None
  layouts = {}
  for name, data in info["layouts"].items():
    points = [entry.get("matrix") for entry in data["layout"]]
    if points and all(
      isinstance(v, list) and len(v) == 2 and type(v[0]) is type(v[1]) is int and 0 <= v[0] < rows and 0 <= v[1] < cols
      for v in points
    ):
      if len(set(map(tuple, points))) == len(points):
        layouts[name] = points
  if layouts:
    return layouts, rows, cols
  return None


def compare(reader, slug, source):
  try:
    info = reader(slug)
    ready = checked(info)
  except (Exception, SystemExit) as exc:
    return dict(state="framework_error", reason=type(exc).__name__)
  if not ready:
    return dict(state="framework_unresolved")
  layouts, rows, cols = ready
  if source is None:
    return dict(state="framework_only", layouts=len(layouts), size=[rows, cols])
  obs = source["facts"]["matrix"]
  title = obs["layout"]
  alias = info.get("layout_aliases", {}).get(title, title)
  points = layouts.get(alias)
  if points is None:
    return dict(state="outside_named_layout")
  match = points == obs["sites"]
  dims = [obs["rows"], obs["columns"]]
  extent = source["evidence"]["extents"]
  equal = dims == [rows, cols]
  if extent == "minimum_index_span":
    margins = (max(x for x, y in points) + 1, max(y for x, y in points) + 1)
    valid = list(margins) == dims
  else:
    valid = equal
  return dict(
    state="agree" if match and valid else "disagree",
    layout=title,
    contacts=len(points),
    framework_size=[rows, cols],
    file_size=dims,
    extent=extent,
    extent_same=equal,
    addresses_match=match,
    framework=digest(encode(points)),
    declaration=digest(encode(obs["sites"])),
  )


def audit(corpus, panel, split, result, dest):
  baseline = json.loads((HERE / "panel.json").read_bytes())
  if baseline != json.loads((panel / "panel.json").read_bytes()):
    raise ValueError("Wrong panel")
  compiled = result / "release/compiled"
  statuses = json.loads((compiled / "report.json").read_bytes())["subjects"]
  index = json.loads((result / "release/inputs.json").read_bytes())["entries"]
  _, archives = read_study()
  package = archives["qmk"]
  archive = corpus / "qmk_firmware.tgz"
  if file_sha(archive) != "sha256:" + package["sha256"]:
    raise ValueError("Unpinned framework")
  root = corpus / "qmk_firmware"
  materialize(archive, root, package["commit"])
  data = {}
  with qmk_api(root) as reader:
    for code, item in baseline["entries"].items():
      if item["kind"] != "qmk" or item["split"] != split:
        continue
      p = root / item["path"]
      meta = index[Path(item["member"]).name]
      if (
        file_sha(p) != item["seal"] or meta["seal"] != item["seal"] or file_sha(panel / item["member"]) != item["seal"]
      ):
        raise ValueError("Source mismatch")
      subject = meta["subject"]
      admitted = statuses[subject]["admission"] == "pass"
      source = json.loads((compiled / subject / "source.json").read_bytes()) if admitted else None
      slug = p.parent.relative_to(root / "keyboards").as_posix()
      data[code] = dict(admitted=admitted, **compare(reader, slug, source))
  counts = Counter(v["state"] for v in data.values())
  write(
    dest,
    dict(
      cases=data,
      counts=dict(counts),
      split=split,
      archive=file_sha(archive),
      content=json.loads((result / "receipt.json").read_bytes())["content"],
      reader=file_sha(HERE / "framework.py"),
    ),
  )
  print(counts)


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("panel", type=Path)
  p.add_argument("split", choices=["dev", "blind"])
  p.add_argument("out", type=Path)
  p.add_argument("dest", type=Path)
  a = p.parse_args()
  audit(a.corpus.resolve(), a.panel.resolve(), a.split, a.out.resolve(), a.dest.resolve())
