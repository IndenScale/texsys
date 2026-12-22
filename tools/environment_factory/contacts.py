"""Logical switch addresses from supported firmware declarations. Never infer physical nets from matrix dimensions."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import sys

from intake import digest, encode, file_sha, configure

configure()
from texsys.strict_json import load  # noqa: E402


class Unsupported(ValueError):
  """An unambiguous circuit interpretation would require more evidence."""


def checked(rows, cols, sites):
  if any(type(n) is not int or not 0 < n <= 128 for n in (rows, cols)) or not 1 <= len(sites) <= 512:
    raise Unsupported("matrix_bounds")
  occupied = set()
  for pair in sites:
    if (
      not isinstance(pair, list)
      or len(pair) != 2
      or any(type(v) is not int for v in pair)
      or not 0 <= pair[0] < rows
      or not 0 <= pair[1] < cols
    ):
      raise Unsupported("contact_outside_matrix")
    t = tuple(pair)
    if t in occupied:
      raise Unsupported("overlapping_logical_switches")
    occupied.add(t)
  return dict(rows=rows, columns=cols, sites=sites)


def compact(corpus, paths):
  return {path.relative_to(corpus).as_posix(): file_sha(path) for path in sorted(set(paths)) if path.is_file()}


def strip_comments(text):
  return re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)


@contextmanager
def qmk_api(root):
  """QMK is a pinned framework. Its info API parses metadata and C declarations, without building firmware."""
  base = Path.cwd()
  orig = os.environ.get("ORIG_CWD")
  home = root.resolve()
  if "qmk" in sys.modules and not Path(sys.modules["qmk"].__file__).resolve().is_relative_to(home):
    raise ValueError("Cannot change QMK revision in a running worker.")
  os.environ["ORIG_CWD"] = str(home)
  sys.path.insert(0, str(home / "lib/python"))
  os.chdir(home)
  try:
    from qmk.info import info_json

    yield info_json
  finally:
    os.chdir(base)
    sys.path.pop(0)
    if orig is None:
      os.environ.pop("ORIG_CWD", None)
    else:
      os.environ["ORIG_CWD"] = orig


def qmk(path, corpus, archive):
  root = corpus / archive
  slug = path.relative_to(root / "keyboards").as_posix()
  if not re.fullmatch(r"[A-Za-z0-9_./-]+", slug):
    raise Unsupported("path_syntax")
  with qmk_api(root) as read:
    info = read(slug)
  if info["parse_errors"]:
    raise Unsupported("firmware_framework_error")
  layouts = info.get("layouts", {})
  aliases = info.get("layout_aliases", {})
  refs, macro = [], None
  for base in [path, *path.parents]:
    if base == root / "keyboards":
      break
    refs.extend(p for p in base.iterdir() if p.suffix in {".json", ".h", ".c", ".mk"})
    default = base / "keymaps/default/keymap.c"
    if macro is None and default.is_file():
      refs.append(default)
      calls = re.findall(r"\b(LAYOUT\w*)\s*\(", strip_comments(default.read_text()))
      macro = next((aliases.get(c, c) for c in calls if aliases.get(c, c) in layouts), None)
  if not layouts:
    raise Unsupported("missing_layout")
  # The first declared layout is a named study variant, not a claim about the shipped layout.
  name = macro or next(iter(layouts))
  data = layouts[name]["layout"]
  size = info.get("matrix_size", {})
  obj = checked(size.get("rows"), size.get("cols"), [k.get("matrix") for k in data])
  pins = info.get("matrix_pins", {})
  direct = pins.get("direct")
  split = bool(info.get("split", {}).get("enabled"))
  if direct:
    scan = "direct"
  elif pins.get("custom") or pins.get("custom_lite") or info.get("matrix_custom"):
    scan = "custom"
  elif split:
    scan = "split"
  elif pins.get("rows") and pins.get("cols"):
    scan = "grid"
  else:
    scan = "unresolved"
  direction = info.get("diode_direction")
  obj.update(
    layout=name,
    variant="default_macro" if macro else "declared_option",
    scan=scan,
    direction=direction,
    layout_options=len(layouts),
    split=split,
    processor=info.get("processor"),
    rotary_feature=bool(info.get("features", {}).get("encoder")),
    pins=pins,
    xy_u=[{k: v for k, v in key.items() if k in ("x", "y", "w", "h", "r", "rx", "ry")} for key in data],
  )
  if direct and not split:
    for r, c in obj["sites"]:
      if r >= len(direct) or c >= len(direct[r]) or not direct[r][c]:
        raise Unsupported("direct_contact_missing_pin")
  return obj, dict(
    files=compact(corpus, refs), selector="qmk.info.info_json/layouts/" + name, warnings=info["parse_warnings"]
  )


def via(path, corpus, archive):
  """VIA layout option zero. No geometrical transformations or guesses based on display legends."""
  src = load(path)
  matrix = src["matrix"]
  labels = src["layouts"].get("labels", [])
  sites, source_slots = [], []
  for row_index, row in enumerate(src["layouts"]["keymap"]):
    if not isinstance(row, list):
      raise Unsupported("via_kle_row")
    for col_index, token in enumerate(row):
      if isinstance(token, dict):
        continue
      if not isinstance(token, str):
        raise Unsupported("via_legend_shape")
      fields = token.split("\n")
      if len(fields) > 3 and fields[3].strip():
        option = re.fullmatch(r"(\d+),(\d+)", fields[3].strip())
        if not option or int(option[1]) >= len(labels):
          raise Unsupported("via_option")
        if int(option[2]) != 0:
          continue
      if not fields[0].strip() and not any(x.strip() for x in fields):
        continue
      pair = re.fullmatch(r"(\d+),(\d+)", fields[0].strip())
      if not pair:
        raise Unsupported("via_non_switch_legend")
      sites.append([int(pair[1]), int(pair[2])])
      source_slots.append([row_index, col_index])
  obj = checked(matrix["rows"], matrix["cols"], sites)
  obj.update(
    layout="keymap", variant="option_zero", scan="logical", options=[0] * len(labels), source_slots=source_slots
  )
  return obj, dict(files=compact(corpus, [path]), selector="/layouts/keymap", warnings=[])


def zmk(path, corpus, archive):
  """An explicit ZMK RC map identifies logical positions. Do not evaluate preprocessor macros or offsets."""
  inputs = sorted([*path.glob("*.dtsi"), *path.glob("*.overlay")])
  maps = []
  for p in inputs:
    text = strip_comments(p.read_text())
    for m in re.finditer(r"([A-Za-z_]\w*)\s*:\s*[\w-]+\s*\{([^{}]+)\}\s*;", text):
      if not re.search(r'compatible\s*=\s*"zmk,matrix-transform"', m[2]):
        continue
      dims = [re.search(k + r"\s*=\s*<(\d+)>\s*;", m[2]) for k in ("rows", "columns")]
      tokens = re.search(r"\bmap\s*=\s*<(.*?)>\s*;", m[2], re.S)
      if not all(dims) or not tokens:
        raise Unsupported("zmk_transform_expression")
      rc = r"RC\(\s*(\d+)\s*,\s*(\d+)\s*\)"
      if re.sub(rc, "", tokens[1]).strip():
        raise Unsupported("zmk_transform_expression")
      sites = [[int(a), int(b)] for a, b in re.findall(rc, tokens[1])]
      maps.append((p, m[1], checked(int(dims[0][1]), int(dims[1][1]), sites)))
  if not maps:
    raise Unsupported("zmk_missing_explicit_transform")
  declared = [data for data in maps if data[1] == "default_transform"]
  if len(maps) > 1 and len(declared) != 1:
    raise Unsupported("zmk_multiple_transforms")
  p, name, obj = (declared or maps)[0]
  obj.update(layout=name, scan="transform", variant="declared_option", layout_options=len(maps))
  return obj, dict(files=compact(corpus, inputs), selector=p.name + "#" + name + "/map", warnings=[])


READERS = {"qmk": qmk, "via": via, "zmk": zmk}


def extract(corpus, item):
  reader = READERS[item["source"]]
  facts, evidence = reader(corpus / item["path"], corpus, item["archive"])
  if not evidence["files"]:
    raise Unsupported("untraceable_layout")
  evidence["semantic_digest"] = digest(encode(facts))
  return dict(matrix=facts), evidence
