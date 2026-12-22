"""Thin adapters to QMK info, VIA v3 and KLE. The compiler never imports product code."""

from __future__ import annotations
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
import os
from itertools import batched
from time import perf_counter
import subprocess
import sys
import re

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import contacts  # noqa:E402
import intake  # noqa:E402
from intake import encode, digest, file_sha  # noqa:E402
from texsys.strict_json import load, loads  # noqa:E402

MANIFEST = "sha256:b43c9cc34d263090d58ad65784778dcd3afa0cc81b816e731dd571c22ed2dcdc"
KEEP = (
  "keyboard_name",
  "manufacturer",
  "keyboard_folder",
  "usb",
  "layouts",
  "layout_aliases",
  "matrix_size",
  "matrix_pins",
  "diode_direction",
  "matrix_custom",
  "split",
  "processor",
  "parse_errors",
  "parse_warnings",
)


def check(ok, error):
  if not ok:
    raise ValueError(error)


def save(path, value):
  path.parent.mkdir(exist_ok=True, parents=True)
  data = encode(value) + b"\n"
  if path.exists():
    check(file_sha(path) == digest(data), "Changed output")
  else:
    with path.open("xb") as fp:
      fp.write(data)
  return digest(data)


def release():
  files = [HERE / name for name in ("readers.py", "parse_via.mjs", "package.json", "bun.lock")]
  files.extend(HERE.parent / name for name in ("intake.py", "contacts.py", "uv.lock", "pyproject.toml"))
  files.append(intake.ROOT / "src/texsys/strict_json.py")
  check(file_sha(intake.STUDY / "sources.json") == MANIFEST, "Unexpected source revision")
  return dict(
    manifest=MANIFEST,
    methods={str(p.relative_to(intake.ROOT)): file_sha(p) for p in files},
    bun=subprocess.check_output(["bun", "--version"], text=True).strip(),
    python=list(sys.version_info[:3]),
  )


def sources(folder, kind):
  check(kind in ("qmk", "via"), "Unknown source")
  check(file_sha(intake.STUDY / "sources.json") == MANIFEST, "Unpinned materials")
  link = intake.read_study()[1][kind]
  root = folder / link["repo"].split("/")[1]
  package = root.with_suffix(".tgz")
  check(file_sha(package) == "sha256:" + link["sha256"], "Archive mismatch")
  size = intake.materialize(package, root, link["commit"])
  paths = sorted(
    p.relative_to(root).as_posix()
    for p in (root / link["prefix"]).rglob("keyboard.json" if kind == "qmk" else "*.json")
  )
  return root, paths, dict(**link, members=size)


def hexfield(value):
  if type(value) is int and 0 <= value <= 65535:
    return value
  if type(value) is str and re.fullmatch("0[xX][0-9A-Fa-f]{1,4}", value):
    return int(value, 16)
  return None


def address(value):
  if type(value) is not dict:
    return None
  vid = hexfield(value.get("vid"))
  pid = hexfield(value.get("pid"))
  return None if vid is None or pid is None else 65536 * vid + pid


def firmware(args):
  root, member = args
  slug = Path(member).parent.relative_to("keyboards").as_posix()
  check(re.fullmatch(r"[A-Za-z0-9_./-]+", slug), "Unsupported identifier")
  with open(os.devnull, "w", encoding="utf-8") as stream, redirect_stdout(stream), redirect_stderr(stream):
    try:
      with contacts.qmk_api(root) as read:
        info = read(slug)
      details = {k: info[k] for k in KEEP if k in info}
      # Warnings and parse errors may contain absolute paths. Bind their counts, keep upstream validity.
      for key in ("parse_errors", "parse_warnings"):
        details[key] = len(info.get(key, []))
      item = dict(key=address(details.get("usb")), metadata=details)
      encode(item)
      return item
    except (Exception, SystemExit) as exc:
      return dict(key=None, error=type(exc).__name__)


def layouts(paths):
  rows = []
  result = {}
  for path in paths:
    try:
      obj = load(path)
    except (ValueError, UnicodeError):
      result[path] = dict(key=None, rejected="invalid_json")
    else:
      rows.append((path, obj))
  if rows:
    buf = encode([v for _, v in rows])
    call = subprocess.run(["bun", str(HERE / "parse_via.mjs")], input=buf, capture_output=True, timeout=120, check=True)
    responses = loads(call.stdout.decode("utf-8"))
    for (path, obj), res in zip(rows, responses, strict=True):
      key = address(dict(vid=obj.get("vendorId"), pid=obj.get("productId"))) if isinstance(obj, dict) else None
      output = res["address"].get("value")
      result[path] = dict(key=key if key is not None and key == output else None, metadata=res)
  return [result[path] for path in paths]


def extract(root, names, kind, out, workers):
  atlas = {}

  def record(member, value):
    key = digest((kind + "/" + member).encode())[7:]
    atlas[member] = dict(
      raw=file_sha(root / member), key=value["key"], token=key, view=save(out / kind / (key + ".json"), value)
    )

  if kind == "qmk":
    with ProcessPoolExecutor(max_workers=workers) as executor:
      rows = executor.map(firmware, ((root, name) for name in names), chunksize=16)
      for name, res in zip(names, rows, strict=True):
        record(name, res)
  else:
    for block in batched(names, 256):
      for name, res in zip(block, layouts([root / name for name in block]), strict=True):
        record(name, res)
  check(set(names) == set(atlas), "Missing observation")
  check(
    not names or any(v["key"] is not None for v in atlas.values()),
    "No usable addresses. Check reader environment before publishing a cohort.",
  )
  return atlas


def main(corpus, kind, out, workers, reverse):
  start = perf_counter()
  pinned = release()
  folder, names, origin = sources(corpus, kind)
  t1 = perf_counter()
  result = extract(folder, names[::-1] if reverse else names, kind, out, workers)
  t2 = perf_counter()
  check(release() == pinned, "Reader changed")
  pin = save(
    out / (kind + ".json"),
    dict(format="texsys.keyboard.projections/1", source=origin, reader=pinned, kind=kind, entries=result),
  )
  save(
    out / (kind + "-cost.json"),
    dict(
      receipt=pin,
      workers=workers,
      files=len(names),
      seconds=dict(materialize=t1 - start, parse=t2 - t1),
      human_seconds=None,
    ),
  )
  print(kind, len(names), pin, round(t2 - start, 3), flush=True)


if __name__ == "__main__":
  from argparse import ArgumentParser

  p = ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("kind", choices=("qmk", "via"))
  p.add_argument("out", type=Path)
  p.add_argument("--workers", type=int, default=6)
  p.add_argument("--reverse", action="store_true")
  a = p.parse_args()
  main(a.corpus.resolve(), a.kind, a.out.resolve(), a.workers, a.reverse)
