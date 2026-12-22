"""显式限定的绝热直管核验域，仅用于数值验证，不可替代机房切片。"""

from pathlib import Path

PROBES = ((0.23, 0.31, 0.61), (0.61, 0.49, 0.61), (1.13, 0.91, 0.61), (0.73, 0.52, 3.21), (0.65, 0.48, 3.47))


def apply_geometry(case: Path, r: int, u: float, heat: float, prior_probes: tuple) -> None:
  """Replace the room geometry only in the isolated verification case."""

  def update(rel, old, new):
    path = case / rel
    src = path.read_text()
    if src.count(old) != 1:
      raise ValueError(f"unexpected template: {rel} {old}")
    path.write_text(src.replace(old, new))

  path = case / "system/fvSolution"
  path.write_text(
    path.read_text()
    .replace("tolerance       1e-6;", "tolerance       1e-12;")
    .replace("relTol          0.05;", "relTol          0.001;")
  )
  mesh = case / "system/blockMeshDict"
  mesh.write_text(
    mesh.read_text().split("vertices")[0]
    + """
vertices
(
  (0 0 0) (1.4 0 0) (1.4 1.2 0) (0 1.2 0)
  (0 0 3.6) (1.4 0 3.6) (1.4 1.2 3.6) (0 1.2 3.6)
);
blocks
(
  hex (0 1 2 3 4 5 6 7) (%d %d %d) simpleGrading (1 1 1)
);
edges ();
boundary
(
  cold_supply { type patch; faces ((0 3 2 1)); }
  hot_return { type patch; faces ((4 5 6 7)); }
  walls { type wall; faces ((0 1 5 4) (1 2 6 5) (2 3 7 6) (3 0 4 7)); }
);
mergePatchPairs ();
"""
    % (7 * r, 4 * r, 18 * r)
  )
  # A 0.2 m source upstream and 2.2 m source downstream at the same heat density.
  update(
    "system/topoSetDict",
    "box     (1.4 0.0 0.2) (2.6 1.2 2.2);",
    """box     (0 0 0.2) (1.4 1.2 0.4);
    }
    {
        name rackCells;
        type cellSet;
        action add;
        source boxToCell;
        box (0 0 0.8) (1.4 1.2 3.0);""",
  )
  update("0/U", "uniform (0.1 0 0.1);", f"uniform (0 0 {u});")

  update(
    "constant/fvOptions", str(heat / (1.18 * 1005 * (1.2 * 1.2 * 2.0))), str(heat / (1.18 * 1005 * (1.4 * 1.2 * 2.4)))
  )
  for old, xyz in zip(prior_probes, PROBES, strict=True):
    update("system/controlDict", "(%.2f %.2f %.2f)" % old, "(%.2f %.2f %.2f)" % xyz)
