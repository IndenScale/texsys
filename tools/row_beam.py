"""等抗弯刚度、均布重力、自由端的连续管段。只求反力和弯矩，刚度未知时不输出位移。"""

from itertools import combinations
import math


def _solve(matrix):
  """对小型无量纲增广矩阵作列主元消元。"""
  size = len(matrix)
  for col in range(size):
    pivot = max(range(col, size), key=lambda i: abs(matrix[i][col]))
    matrix[pivot], matrix[col] = matrix[col], matrix[pivot]
    d = matrix[col][col]
    if abs(d) < 1e-12:
      raise ArithmeticError("singular-or-ill-conditioned-support-system")
    matrix[col] = [z / d for z in matrix[col]]
    for i in range(size):
      if i != col:
        factor = matrix[i][col]
        matrix[i] = [v - factor * w for v, w in zip(matrix[i], matrix[col], strict=True)]
  return [line[-1] for line in matrix]


def _flexibility(stations, contacts):
  # 向下为正。D = EI v/(q L⁴)，支点反力按 qL 归一化，x 为相对站位。
  xs = [stations[i] for i in contacts]
  matrix = [[-(max(x - s, 0) ** 3) / 6 for s in xs] + [1, x, -(x**4) / 24] for x in xs]
  matrix.extend([[1.0] * len(xs) + [0, 0, 1], xs + [0, 0, 0.5]])
  *forces, a, b = _solve(matrix)
  react = dict(zip(contacts, forces, strict=True))

  def deflection(x):
    return a + b * x + x**4 / 24 - math.fsum(r * max(x - s, 0) ** 3 / 6 for s, r in zip(xs, forces, strict=True))

  return [react.get(i, 0.0) for i in range(len(stations))], [deflection(x) for x in stations]


def _audit(stations, R, D):
  """从左端截面静力平衡重建 M，再用各站位挠度与曲率积分分别反算左右转角。"""

  def moment(x):
    return math.fsum(r * max(x - s, 0) for s, r in zip(stations, R, strict=True)) - x * x / 2

  jumps = []
  last = None
  cuts = set(stations)
  for i, (lo, hi) in enumerate(zip(stations, stations[1:])):
    h = hi - lo
    a, b, c = moment(lo), moment((lo + hi) / 2), moment(hi)
    slope = (D[i + 1] - D[i]) / h
    left = slope + h * (a + 2 * b) / 6
    right = slope - h * (2 * b + c) / 6
    if last is not None:
      jumps.append(abs(left - last))
    last = right
    # 端截面和跨内剪力零点是弯矩极值的全部候选。
    x = math.fsum(R[: i + 1])
    if lo < x < hi:
      cuts.add(x)
  return max(jumps, default=0.0), sorted((moment(x), x) for x in cuts)


def continuous(stations, length_m, weight_n, lost=None):
  """一个支座退出指该站管托失去接触。其余支点不允许向下拉住管道。"""
  if not isinstance(stations, (tuple, list)) or not 2 <= len(stations) <= 9:
    raise ValueError("expected-two-to-nine-stations")
  if any(type(x) not in (int, float) or not math.isfinite(x) for x in [length_m, weight_n, *stations]):
    raise ValueError("nonfinite-or-nonnumeric-static-input")
  if min(length_m, weight_n) <= 0 or not math.isfinite(length_m * weight_n):
    raise ValueError("invalid-weight-or-length")
  if stations[0] != 0 or stations[-1] != 1 or any(b - a < 1e-3 for a, b in zip(stations, stations[1:])):
    raise ValueError("invalid-or-unresolved-station-spacing")
  if lost is not None and (type(lost) is not int or not 0 <= lost < len(stations)):
    raise ValueError("unknown-seat")
  available = [i for i in range(len(stations)) if i != lost]
  if len(available) < 2 or not stations[available[0]] < 0.5 < stations[available[-1]]:
    return {"status": "fail", "reason": "no-stable-bearing-pair", "lost": lost}

  bilateral, _ = _flexibility(stations, available)
  for size in range(len(available), 1, -1):
    for contacts in combinations(available, size):
      if not stations[contacts[0]] < 0.5 < stations[contacts[-1]]:
        continue
      R, D = _flexibility(stations, contacts)
      if any(R[i] < 0 for i in contacts) or any(D[i] > 1e-12 for i in available if i not in contacts):
        continue
      jump, cuts = _audit(stations, R, D)
      residuals = {
        "force_fraction": abs(math.fsum(R) - 1),
        "moment_fraction": abs(math.fsum(r * s for r, s in zip(R, stations, strict=True)) - 0.5),
        "normalized_contact_displacement": max(abs(D[i]) for i in contacts),
        "normalized_rotation_jump": jump,
      }
      if any(not math.isfinite(v) or v > 1e-10 for v in residuals.values()):
        raise ArithmeticError("beam-equilibrium-or-rotation-mismatch")
      return {
        "status": "pass",
        "scope": "uniform-gravity-equilibrium-only",
        "lost": lost,
        "contact_indices": list(contacts),
        "lifted_indices": [i for i in available if i not in contacts and D[i] < -1e-12],
        "bilateral_reactions_n": [r * weight_n for r in bilateral],
        "reactions_n": [r * weight_n for r in R],
        "normalized_deflections": D,
        "residuals": residuals,
        "moment_extrema": {
          name: {"station_m": x * length_m, "moment_nm": m * weight_n * length_m}
          for name, (m, x) in (("min", cuts[0]), ("max", cuts[-1]))
        },
      }
  raise ArithmeticError("no-resolved-contact-set")
