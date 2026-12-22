"""Executed only by the offline KiCad runtime, with exactly one input. No project or component library imports."""

from pathlib import Path
from hashlib import sha256
import json
import subprocess
import pcbnew

BOARD = Path("/source/item.kicad_pcb")
WORK = Path("/work")


def chain(line):
  if not line.IsClosed() or not 3 <= line.PointCount() <= 40000:
    raise ValueError("not_closed")
  points = []
  for i in range(line.PointCount()):
    v = line.CPoint(i)
    points.append([v.x, v.y])
  return points


def profile():
  board = pcbnew.LoadBoard(str(BOARD))
  if not board:
    return dict(status="indeterminate", reason="native_load")
  polygon = pcbnew.SHAPE_POLY_SET()
  if not board.GetBoardPolygonOutlines(polygon):
    return dict(status="indeterminate", reason="open_outline")
  count = polygon.OutlineCount()
  if count != 1:
    return dict(status="indeterminate", reason="multiple_or_missing_outer", bodies=count)
  if polygon.VertexCount() > 60000 or polygon.HoleCount(0) > 1000:
    return dict(status="indeterminate", reason="outline_limits")
  reported_intersection = polygon.IsSelfIntersecting()
  outer = chain(polygon.COutline(0))
  holes = [chain(polygon.CHole(0, i)) for i in range(polygon.HoleCount(0))]
  settings = board.GetDesignSettings()
  return dict(
    status="pass",
    reported_intersection=reported_intersection,
    outer=outer,
    holes=holes,
    area_mm2=polygon.Area() / 10**12,
    error_nm=settings.m_MaxError,
    board_thickness_nm=settings.GetBoardThickness(),
    footprints=len(board.GetFootprints()),
    copper_layers=board.GetCopperLayerCount(),
  )


def main():
  raw = BOARD.read_bytes()
  stem = dict(source="sha256:" + sha256(raw).hexdigest(), system=pcbnew.GetBuildVersion())
  try:
    r = profile()
  except (OSError, RuntimeError):
    r = dict(status="indeterminate", reason="native_load")
  except ValueError as exc:
    if str(exc) != "not_closed":
      raise
    r = dict(status="indeterminate", reason="not_closed")
  if r["status"] == "pass":
    dest = WORK / "edges.dxf"
    args = [
      "kicad-cli",
      "pcb",
      "export",
      "dxf",
      "--mode-single",
      "--output-units",
      "mm",
      "--drill-shape-opt",
      "0",
      "--layers",
      "Edge.Cuts",
      "--exclude-refdes",
      "--exclude-value",
      "-o",
      str(dest),
      str(BOARD),
    ]
    result = subprocess.run(args, timeout=55, check=False)
    if result.returncode != 0 or not dest.is_file() or not (0 < dest.stat().st_size <= 64 * 1024**2):
      r = dict(status="indeterminate", reason="native_projection")
    else:
      r["projected"] = "sha256:" + sha256(dest.read_bytes()).hexdigest()
  with (WORK / "profile.json").open("x") as fp:
    json.dump({**stem, **r}, fp, sort_keys=True, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
  main()
