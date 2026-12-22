"""Read only the data-driven part of QMK. Product text is never imported, built or evaluated."""

from argparse import ArgumentParser
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal
from io import BytesIO
from pathlib import Path, PurePosixPath
import json
import os
import re
import sys
import tarfile
from tempfile import TemporaryDirectory

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME))
from intake import digest, encode  # noqa:E402
from contacts import qmk_api  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

ARCHIVE = "sha256:c3121e0ff4583a63e9d8bc80989dad76d14e525050b0af0af362fa6b1282ff73"
PREFIX = "qmk_firmware-8c04f471f6ddb0aefb06230c090d297ef00cfdda/"
INPUTS = (
  "layouts",
  "layout_aliases",
  "matrix_size",
  "matrix_pins",
  "split",
  "diode_direction",
)


class Unsupported(ValueError):
  pass


def need(flag, reason):
  if not flag:
    raise Unsupported(reason)


def framework(path, dest):
  # Use only the pinned Python reader and its data. Never extract keyboard implementations.
  need(not path.is_symlink() and path.is_file() and path.stat().st_size < 64 * 1024**2, "untrusted_framework")
  raw = path.read_bytes()
  need(digest(raw) == ARCHIVE, "untrusted_framework")
  with tarfile.open(fileobj=BytesIO(raw), mode="r|gz") as tar:
    for f in tar:
      need(f.name.startswith(PREFIX) or f.name == PREFIX[:-1], "unknown_archive")
      name = f.name[len(PREFIX) :]
      if f.isdir() or not name.startswith(("data/", "lib/python/")):
        continue
      p = PurePosixPath(name)
      need(f.isreg() and not p.is_absolute() and ".." not in p.parts and str(p) == name, "unsafe_framework")
      file = dest / name
      file.parent.mkdir(exist_ok=True, parents=True)
      with file.open("xb") as stream:
        stream.write(tar.extractfile(f).read())


def project(info):
  need(not info.get("parse_errors") and not info.get("parse_warnings"), "framework_diagnostic")
  need(bool(info.get("layouts")), "no_merged_layout")
  return {k: info[k] for k in INPUTS if k in info}


def inspect_layer(qmk, path):
  import jsonschema

  obj = qmk.json_load(path.parent / "source")
  # An explicit {} can inherit every field. Whitespace or comments alone cannot declare a layer.
  need(type(obj) is dict and (obj or (path.parent / "source").read_text().strip().startswith("{")), "missing_document")
  encode(obj)
  need(
    not (obj.keys() & {"interfaces", "parse_warnings", "parse_errors", "matrix", "vendorId", "productId"}),
    "ambiguous_declaration",
  )
  other = None
  try:
    qmk.validate(obj, "qmk.keyboard.v1")
  except jsonschema.ValidationError as exc:
    other = str(next(iter(exc.absolute_path), "root"))[:72]
  # This is a layout question, not a firmware build. Keep the out-of-scope schema diagnostic visible.
  fields = {k: obj[k] for k in INPUTS if k in obj}
  if type(fields.get("split")) is dict:
    fields["split"] = {k: v for k, v in fields["split"].items() if k == "enabled"}
  names = {}
  for k in ("manufacturer", "keyboard_name"):
    if k in obj:
      x = obj[k]
      names[k] = x.strip() if type(x) is str and x.isprintable() and 0 < len(x.strip()) <= 256 else None
  return fields, dict(fields=sorted(fields), other_schema=other, names=names)


def relative_frame(projections):
  # This scope uses only differences. A single exact translation must apply to all variants and layers.
  sites = []
  for projection in projections:
    layouts = projection.get("layouts", {})
    need(type(layouts) is dict, "layout_dictionary")
    for variant in layouts.values():
      need(type(variant) is dict and type(variant.get("layout")) is list, "layout_sequence")
      sites.extend(variant["layout"])
  need(all(type(v) is dict for v in sites), "layout_entry")
  delta = []
  for key in ("x", "y"):
    coords = [site[key] for site in sites if key in site]
    need(all(type(c) in (float, int) and -256 <= c <= 256 for c in coords), "coordinate_extent")
    offset = -min([0, *coords])
    if offset:
      need(all(not s.get("r", 0) for s in sites), "rotated_reference")
      for site in sites:
        if key in site:
          exact = Decimal(str(site[key])) + Decimal(str(offset))
          need(Decimal(str(float(exact))) == exact and 0 <= exact <= 256, "inexact_translation")
          site[key] = float(exact)
    delta.append(offset)
  return delta


def validate_layer(qmk, path, fields):
  import jsonschema

  try:
    qmk.validate(fields, "qmk.keyboard.v1")
  except jsonschema.ValidationError as exc:
    key = next(iter(exc.absolute_path), "root")
    raise Unsupported("schema_" + str(key)[:72]) from exc
  with path.open("xb") as stream:
    stream.write(encode(fields))
  need(qmk.json_load(path) == fields, "projection_changed")


def read_chain(qmk, token, documents):
  need(1 <= len(documents) <= 6, "unsupported_hierarchy")
  need(re.fullmatch("[0-9a-f]{64}", token), "invalid_identity")
  lineage = Path("keyboards") / ("g" + token)
  sources = []
  checks = []
  projections = []
  for j, text in enumerate(documents):
    if j:
      lineage = lineage / "part"
    p = lineage / "info.json"
    p.parent.mkdir(exist_ok=True, parents=True)
    need(type(text) is str and 0 < len(text.encode()) <= 4194304, "unsupported_encoding")
    with (p.parent / "source").open("xb") as stream:
      stream.write(text.encode())
    fields, notes = inspect_layer(qmk, p)
    checks.append(notes)
    projections.append(fields)
    sources.append(p)
  offset = relative_frame(projections)
  for p, projection in zip(sources, projections, strict=True):
    validate_layer(qmk, p, projection)
  slug = lineage.relative_to("keyboards").as_posix()
  found = qmk.find_info_json(slug)
  need(len(found) == len(sources) and set(found) == set(sources), "incomplete_context")
  need(found == sources[::-1], "unexpected_precedence")
  data = dict(layouts={}, parse_errors=[], parse_warnings=[])
  merged = qmk.merge_info_jsons(slug, data)
  facts = project(merged)
  names = {}
  for p in found:
    names.update(checks[sources.index(p)]["names"])
  title = [names.get(k) for k in ("manufacturer", "keyboard_name")]
  return dict(
    status="pass",
    order=[sources.index(p) for p in found],
    layers=checks,
    offset=offset,
    model=title if all(title) else None,
    declaration=facts,
  )


def read_many(archive, requests):
  os.environ.pop("SKIP_SCHEMA_VALIDATION", None)
  result = {}
  with TemporaryDirectory() as tmp, open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
    home = Path(tmp)
    framework(archive, home)
    with qmk_api(home):
      import qmk.info as qmk

      for key, rows in requests.items():
        try:
          value = read_chain(qmk, key, rows)
          encode(value)
        except Unsupported as exc:
          value = dict(status="indeterminate", reason=str(exc))
        except (ValueError, UnicodeError, RecursionError, SystemExit) as exc:
          value = dict(status="indeterminate", reason="invalid_document_" + type(exc).__name__)
        except (TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
          value = dict(status="error", reason="upstream_" + type(exc).__name__)
        result[key] = value
  return result


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("archive", type=Path)
  args = parser.parse_args()
  inputs = loads(sys.stdin.buffer.read().decode())
  print(
    json.dumps(
      read_many(args.archive.absolute(), inputs),
      ensure_ascii=False,
      sort_keys=True,
      separators=(",", ":"),
      allow_nan=False,
    )
  )
