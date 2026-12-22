"""Register repeated bounded white regions in a rendered plan sheet to material aperture centres."""

from __future__ import annotations
from dataclasses import dataclass
from itertools import product
import math
import cv2 as cv
import numpy as np
import pypdfium2 as pdf
from scipy.spatial import cKDTree
from scipy.spatial.distance import pdist
from fixture_paths import Outside, require, digest

RASTER = 3600
cv.setNumThreads(1)
# CAD and printed sheet axes may differ in origin, orientation and handedness, but not aspect ratio.
MATRICES = tuple(np.array(((a, 0), (0, b)))[:, ::direction] for direction, a, b in product((1, -1), repeat=3))


@dataclass
class Sheet:
  seal: str
  centers: np.ndarray
  step: float
  diameter: float
  distance: np.ndarray


@dataclass
class Fit:
  sheet: Sheet
  matrix: np.ndarray
  scale: float
  offset: np.ndarray
  members: dict
  error: float

  def pixels(self, coords):
    return coords @ self.matrix * self.scale + self.offset

  def report(self):
    return dict(
      source=self.sheet.seal,
      squares=len(self.sheet.centers),
      matches=len(self.members),
      matrix=self.matrix.tolist(),
      pixels_per_sheet_unit=round(self.scale, 8),
      offset_millipixels=[round(float(x) * 1e3) for x in self.offset],
      max_residual_um=math.ceil(self.error * 1e3),
    )


def render(raw):
  require(0 < len(raw) <= 32 * 1024**2 and raw.startswith(b"%PDF-") and b"%%EOF" in raw[-2048:], "not_complete_pdf")
  try:
    with pdf.PdfDocument(raw) as doc:
      require(len(doc) == 1, "multiple_plan_sheets")
      page = doc[0]
      w, h = page.get_size()
      require(50 <= min(w, h) and max(w, h) <= 30000 and min(w, h) * 3 >= max(w, h), "unsupported_sheet_dimensions")
      image = page.render(scale=RASTER / max(w, h), grayscale=True)
      out = image.to_numpy().copy()
      image.close()
      page.close()
      return out
  except pdf.PdfiumError as exc:
    raise Outside("unreadable_pdf") from exc


def detect(raw):
  gray = render(raw)
  _, mask = cv.threshold(gray, 190, 255, cv.THRESH_BINARY)
  curves, _ = cv.findContours(mask, cv.RETR_TREE, cv.CHAIN_APPROX_SIMPLE)
  require(len(curves) <= 80000, "raster_edge_limit")
  white = []
  for c in curves:
    area = -cv.contourArea(c, oriented=True)
    if area < 180:
      continue
    (x, y), (w, h), _ = cv.minAreaRect(c)
    if 14 <= min(w, h) and max(w, h) <= 310 and 0.89 < w / h < 1.13 and area > 0.93 * w * h:
      white.append((x, y, (w + h) / 2))
  require(10 <= len(white) <= 1400, "too_few_or_too_many_boxes")
  candidates = np.array(white, dtype=float)
  widths = candidates[:, 2]
  weights = (abs(widths[None, :] - widths[:, None]) <= np.maximum(widths[:, None] * 0.047, 1.5)).sum(axis=1)
  peak = widths[np.argmax(weights)]
  similar = candidates[abs(widths - peak) <= max(2.1, peak * 0.07)]
  require(10 <= len(similar) <= 450, "no_repeated_square_pattern")
  centers = similar[:, :2]
  typical = float(np.median(similar[:, 2]))
  dist = pdist(centers)
  regular = dist[(dist >= typical * 1.20) & (dist <= typical * 1.56)]
  require(len(regular) >= 6, "not_a_pitched_drawing")
  modal = np.argmax(np.bincount(np.rint(regular).astype(int)))
  votes = regular[abs(regular - modal) <= 1.5]
  require(len(votes) >= max(6, len(similar) * 0.18), "weak_raster_spacing")
  step = float(np.median(votes))
  distance = cv.distanceTransform(mask, cv.DIST_L2, cv.DIST_MASK_PRECISE)
  return Sheet(digest(raw), centers, step, typical, distance)


def refine(data, sheet, tree, scale, move):
  """Estimate a scalar zoom and shift. Never deform one plate to fit another."""
  for tolerance in (2.0, 0.85, 0.55):
    errors, index = tree.query(data * scale + move)
    matched = errors < scale * tolerance
    if matched.sum() < max(9, len(data) * 0.67):
      return None
    idx = index[matched]
    if len(np.unique(idx)) != matched.sum():
      return None
    x = data[matched]
    y = sheet.centers[idx]
    dx = x - x.mean(axis=0)
    scale = float(np.sum(dx * (y - y.mean(axis=0))) / np.sum(dx * dx))
    if not 0 < scale < 100:
      return None
    move = y.mean(axis=0) - x.mean(axis=0) * scale
  errors, index = tree.query(data * scale + move)
  keep = errors <= 0.50 * scale
  if keep.sum() < max(9, len(data) * 0.72):
    return None
  if np.any(np.ptp(data[keep], axis=0) < 0.75 * np.ptp(data, axis=0)):
    return None
  pairs = dict(zip(np.flatnonzero(keep).tolist(), index[keep].tolist(), strict=True))
  if len(set(pairs.values())) != len(pairs):
    return None
  return scale, move, pairs, float(np.max(errors[keep]) / scale)


def fit(panel, sheet):
  tree = cKDTree(sheet.centers)
  scale = sheet.step / panel.pitch
  solutions = []
  local = panel.centers - panel.origin
  for matrix in MATRICES:
    oriented = local @ matrix
    differences = (sheet.centers[None, :, :] - oriented[:, None, :] * scale).reshape(-1, 2)
    for fraction in (0.0, 0.5):
      spacing = sheet.step * 0.21
      bins = np.floor(differences / spacing + fraction).astype(np.int64)
      # Integer vote for each translation. A square aperture grid often has many repeated offsets.
      side = (bins[:, 1].max() - bins[:, 1].min()) + 1
      code = (bins[:, 0] - bins[:, 0].min()) * side + bins[:, 1] - bins[:, 1].min()
      ids, counts = np.unique(code, return_counts=True)
      for pos in np.argsort(-counts, kind="stable")[:5]:
        if counts[pos] < max(6, len(local) * 0.35):
          break
        move = np.median(differences[code == ids[pos]], axis=0)
        result = refine(oriented, sheet, tree, scale, move)
        if result:
          z, d, pairs, res = result
          if abs(z / scale - 1) > 0.028:
            continue
          solutions.append(Fit(sheet, matrix, z, d, pairs, res))
  if not solutions:
    return []
  solutions.sort(key=lambda x: (-len(x.members), x.error))
  out = []
  for candidate in solutions:
    if len(candidate.members) < len(solutions[0].members) - 1:
      break
    if any(
      np.array_equal(candidate.matrix, p.matrix) and np.linalg.norm(candidate.offset - p.offset) < p.scale for p in out
    ):
      continue
    out.append(candidate)
  return out
