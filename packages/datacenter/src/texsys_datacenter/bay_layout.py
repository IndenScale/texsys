"""Use structural axis references to place the same racks across disciplines."""

from pathlib import Path

from texsys.formal import _load_json
from texsys.layouts import GeneratedLayout, LayoutGenerator, load_project_layout
from texsys.project import inspect_project
from texsys_spatial import AxisGrid

RACK_LAYOUT = "racks.placement.json"
RACK_OWNER = "system.sdl.json#HybridUnit"
RACK_FRAME = {"reference": "unit-bay", "units": "m", "up_axis": "Z"}


def rack_plan(design, source: Path | None = None, root: Path | None = None):
  grid = AxisGrid(design["frame"], design["axes"]["x"], design["axes"]["y"])
  corner_a, corner_b = (grid.point(*axes) for axes in design["bay"])
  bounds = tuple(b - a for a, b in zip(corner_a, corner_b, strict=True))
  placements = {
    name: {
      "origin_m": tuple(p - a for p, a in zip(grid.point(*placement["anchor"], placement["offset_m"]),
                                             corner_a, strict=True)),
      "size_m": placement["size_m"],
    }
    for name, placement in sorted(design["rack_placements"].items())
  }
  if source is not None and (source / RACK_LAYOUT).is_file():
    layout = load_project_layout(root or source.parent, source, RACK_LAYOUT)
    if layout["component"] != RACK_OWNER or layout["frame"]["reference"] != RACK_FRAME["reference"]:
      raise ValueError("Rack bay layout must place HybridUnit instances in the unit-bay frame.")
    placed = layout["placements"]
    missing = sorted(placements.keys() - placed.keys())
    if missing:
      raise ValueError(f"Rack is not placed in {RACK_LAYOUT}: {', '.join(missing)}.")
    extra = sorted(placed.keys() - placements.keys())
    if extra:
      raise ValueError(f"Rack layout places unknown rack instances: {', '.join(extra)}.")
    for name in placements:
      pose = placed[name]
      if pose["state"] != "fixed" or pose["rotation_deg"] != 0 or abs(pose["position"][2]) > 1e-8:
        raise ValueError(f"{name}: rack layout requires a fixed, unrotated floor-level placement.")
      placements[name]["origin_m"] = (pose["position"][0], pose["position"][1])
  return grid.frame, corner_a, bounds, placements


def rack_bay_generator() -> LayoutGenerator:
  """Generate explicit per-rack placements from the structural axis study."""
  def run(root: Path) -> GeneratedLayout:
    project = inspect_project(root)
    if project is None:
      raise ValueError("Initialize the project before generating a rack layout.")
    relative = f"{project.source}/floor.study.json"
    design = _load_json((root / relative).read_text(encoding="utf-8"))
    _, _, _, placements = rack_plan(design)
    records = {
      name: {"state": "fixed", "position": [round(record["origin_m"][0], 9), round(record["origin_m"][1], 9), 0]}
      for name, record in placements.items()
    }
    return GeneratedLayout(records, (relative,))

  return LayoutGenerator(
    "rack-bay",
    RACK_LAYOUT,
    RACK_OWNER,
    RACK_FRAME,
    run,
    description="Place unit racks from structural bay axes and offsets in floor.study.json.",
  )
