"""回读 NGSolve 的二维 VTU 原始附加数组。只接受本工程导出的未压缩小端格式。"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import struct
from xml.etree import ElementTree


def _require(test, message):
  if not test:
    raise ValueError(f"invalid NGSolve field: {message}")


def inspect_plane_vtu(
  path: Path, *, magnitudes: tuple[str, ...], peak_c: float, background_c: float | None = None
) -> dict:
  """Bind the actual bytes, mesh connectivity and nodal extrema to the solver record."""
  raw = path.read_bytes()
  header, sep, body = raw.partition(b'<AppendedData encoding="raw">')
  _require(sep and body.lstrip().startswith(b"_"), "missing appended data")
  payload = memoryview(body.lstrip())[1:]
  vtk = ElementTree.fromstring(header + b"</VTKFile>")
  _require(
    vtk.get("type") == "UnstructuredGrid"
    and vtk.get("byte_order") == "LittleEndian"
    and vtk.get("header_type", "UInt32") == "UInt32"
    and "compressor" not in vtk.attrib,
    "unsupported format",
  )
  pieces = vtk.findall("UnstructuredGrid/Piece")
  _require(len(pieces) == 1, "piece count")
  piece = pieces[0]
  points, cells = int(piece.attrib["NumberOfPoints"]), int(piece.attrib["NumberOfCells"])
  _require(points > 0 and cells > 0, "empty field")
  data = {}
  pos = 0
  expected = {
    "Points": ("Points", "Float64", 3),
    "connectivity": ("Cells", "Int32", 1),
    "offsets": ("Cells", "Int32", 1),
    "types": ("Cells", "UInt8", 1),
    **{k: ("PointData", "Float64", 1) for k in ("temp_c", *magnitudes)},
  }
  for group in piece:
    for item in group:
      name = item.attrib["Name"]
      _require(
        name in expected and name not in data and item.tag == "DataArray" and item.get("format") == "appended",
        f"unexpected or duplicate array {name}",
      )
      _require((group.tag, item.get("type"), int(item.get("NumberOfComponents", 1))) == expected[name], name)
      _require(int(item.attrib["offset"]) == pos and pos + 4 <= len(payload), f"{name} byte offset")
      (size,) = struct.unpack_from("<I", payload, pos)
      pos += 4
      fmt = {"Float64": "d", "Int32": "i", "UInt8": "B"}[item.attrib["type"]]
      width = struct.calcsize("<" + fmt)
      _require(size > 0 and size % width == 0 and pos + size <= len(payload), f"{name} length")
      data[name] = struct.unpack_from(f"<{size // width}{fmt}", payload, pos)
      _require(all(math.isfinite(v) for v in data[name]), f"nonfinite {name}")
      pos += size
  _require(
    bytes(payload[pos:]).strip().replace(b"\n", b"") == b"</AppendedData></VTKFile>", "truncated or trailing data"
  )
  _require(data.keys() == expected.keys(), "missing array")
  coords = data["Points"]
  connectivity = data["connectivity"]
  _require(len(coords) == 3 * points and all(z == 0 for z in coords[2::3]), "plane geometry")
  _require(len(data["offsets"]) == len(data["types"]) == cells, "cell metadata")
  _require(min(connectivity) >= 0 and max(connectivity) < points and len(set(connectivity)) == points, "connectivity")
  mask = data.get("copper_mask")
  if mask is not None:
    _require(
      len(mask) == len(data["temp_c"]) == len(data["abs_J_a_mm2"]) == points and set(mask) == {0.0, 1.0}, "copper mask"
    )
    _require(
      all(
        t == background_c and j == 0.0
        for t, j, m in zip(data["temp_c"], data["abs_J_a_mm2"], mask, strict=True)
        if not m
      ),
      "non-conductor field",
    )
  first = 0
  area = 0.0
  copper_area = 0.0
  for last, kind in zip(data["offsets"], data["types"], strict=True):
    indices = connectivity[first:last]
    _require(
      kind in (5, 9) and last - first == len(indices) == len(set(indices)) == (3 if kind == 5 else 4), "cell topology"
    )
    twice = math.fsum(
      coords[3 * i] * coords[3 * j + 1] - coords[3 * j] * coords[3 * i + 1]
      for i, j in zip(indices, indices[1:] + indices[:1], strict=True)
    )
    _require(math.isfinite(twice) and twice != 0, "degenerate cell")
    area += abs(twice) * 0.5
    if mask is not None:
      _require(len({mask[i] for i in indices}) == 1, "mixed copper cell")
      copper_area += abs(twice) * 0.5 * mask[indices[0]]
    first = last
  _require(first == len(connectivity), "orphan connectivity")
  values = {}
  for name in ("temp_c", *magnitudes):
    array = data[name]
    _require(len(array) == points, f"point count {name}")
    lo, hi = min(array), max(array)
    _require(lo > -273.15 if name == "temp_c" else lo >= 0, f"unphysical {name}")
    values[name] = {"min": lo, "max": hi}
  measured = values["temp_c"]["max"] if mask is None else max(t for t, m in zip(data["temp_c"], mask, strict=True) if m)
  delta = abs(peak_c - measured)
  _require(math.isfinite(delta) and delta < 0.25, "temperature peak mismatch")
  return {
    "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
    "points": points,
    "cells": cells,
    "area_m2": area,
    "copper_area_m2": copper_area if mask is not None else None,
    "extrema": values,
    "temperature_peak_difference_k": delta,
    "scope": "exported samples, not stress qualification",
  }
