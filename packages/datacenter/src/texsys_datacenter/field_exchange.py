"""Portable VTU of *sampled* NGSolve fields. No graphics session, mesh conversion or smoothing."""

from __future__ import annotations

from contextlib import contextmanager
from threading import RLock
import xml.etree.ElementTree as xml

import numpy as np


_solver_lock = RLock()


@contextmanager
def serial_fields():
  """Use a repeatable reduction order for published fields, then release the worker setting."""
  import ngsolve as ng

  with _solver_lock:
    previous = ng.GetNumThreads()
    # GetNumThreads may report one outside of TaskManager even with a parallel factorisation.
    ng.SetNumThreads(1)
    try:
      yield
    finally:
      ng.SetNumThreads(previous)


def sample_fields(mesh, fields):
  """Sample continuous variables at corner nodes and discontinuous quantities at element centres."""
  import ngsolve as ng

  points = np.asarray([v.point for v in mesh.vertices], dtype=float)
  cells = np.asarray([[v.nr for v in e.vertices] for e in mesh.Elements(ng.VOL)], dtype=np.int64)
  if (
    cells.shape != (mesh.ne, 4)
    or points.shape != (mesh.nv, 3)
    or not mesh.ne
    or cells.min() < 0
    or cells.max() >= len(points)
    or not np.isfinite(points).all()
  ):
    raise ValueError("expected tetrahedral mesh")
  corners = points[cells]
  # VTK_TETRA has a positive reference Jacobian. Do not mirror physical fields.
  det = np.linalg.det(corners[:, 1:] - corners[:, :1])
  if not np.isfinite(det).all() or np.any(det == 0):
    raise ValueError("degenerate tetrahedron")
  swap = det < 0
  cells[swap, :2] = cells[swap, 1::-1]
  at_nodes = mesh(*np.ascontiguousarray(points.T))
  at_centres = mesh(*np.ascontiguousarray(corners.mean(axis=1).T))
  grid = {
    "Points": {"xyz_m": points},
    "Cells": {
      "connectivity": cells,
      "offsets": 4 * np.arange(1, mesh.ne + 1),
      "types": np.full(mesh.ne, 10, dtype=np.uint8),
    },
    "PointData": {},
    "CellData": {},
  }
  for key, field in fields.items():
    nodal = key in {"temperature_C", "voltage_V", "displacement_m"}
    locations = at_nodes if nodal else at_centres
    values = np.asarray(field(locations))
    if len(values) != len(locations) or not np.isfinite(values).all():
      raise ValueError("field sampling failed: " + key)
    grid["PointData" if nodal else "CellData"][key] = values
  return grid


def vtu(mesh, fields):
  """Linearised geometry only. FE integrals and extremal values come from the original field."""
  data = sample_fields(mesh, fields)
  root = xml.Element("VTKFile", type="UnstructuredGrid", version="1.0", byte_order="LittleEndian")
  piece = xml.SubElement(
    xml.SubElement(root, "UnstructuredGrid"), "Piece", NumberOfPoints=str(mesh.nv), NumberOfCells=str(mesh.ne)
  )
  for group in ("PointData", "CellData", "Points", "Cells"):
    part = xml.SubElement(piece, group)
    for key, arr in data[group].items():
      kind = "Float64" if group != "Cells" else ("UInt8" if key == "types" else "Int64")
      attributes = {"type": kind, "Name": key, "format": "ascii"}
      if group != "Cells" and arr.ndim > 1:
        attributes["NumberOfComponents"] = str(arr.shape[1])
      field = xml.SubElement(part, "DataArray", attrib=attributes)
      fmt = ".11g" if kind == "Float64" else "d"
      field.text = "\n" + " ".join(format(v, fmt) for v in arr.ravel()) + "\n"
  xml.indent(root)
  return xml.tostring(root, encoding="utf-8", xml_declaration=True)
