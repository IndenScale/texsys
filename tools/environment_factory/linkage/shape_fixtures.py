"""Independent analytic cases for KiCad contour topology and area. Units are millimetres on an integer grid."""


def shapes():
  for width, height in [(30, 20), (44, 37), (138, 80), (16, 12)]:
    outline = [[0, 0], [width, 0], [width, height], [0, height]]
    aperture = [[4, 5], [4, 8], [8, 8], [8, 5]]
    other = [[10, 2], [10, 6], [14, 6], [14, 2]]
    nominal = width * height
    # Boolean expected is validity of a single simple material polygon with disjoint strictly internal cutouts.
    examples = [
      ("solid", [outline], True, nominal),
      ("window", [outline, aperture], True, nominal - 12),
      ("two", [outline, aperture, other], True, nominal - 28),
      ("cross", [[outline[j] for j in (0, 2, 1, 3)]], False, None),
      ("breakout", [outline, [[-1, 1], [3, 1], [3, 3], [-1, 3]]], False, None),
      ("overlap", [outline, aperture, [[7, 6], [7, 9], [11, 9], [11, 6]]], False, None),
      ("outside", [outline, [[width + 2, 1], [width + 2, 5], [width + 5, 5], [width + 5, 1]]], False, None),
      ("inside_hole", [outline, aperture, [[5, 6], [6, 6], [6, 7], [5, 7]]], False, None),
    ]
    for name, rings, valid, area in examples:
      for rot in range(4):
        for invert in (False, True):
          x = []
          for n, ring in enumerate(rings):
            points = ring[rot:] + ring[:rot]
            if invert and (n > 0 or len(rings) == 1):
              points = points[::-1]
            x.append([[a + rot * 37, b - rot * 11] for a, b in points])
          yield dict(category=name, rings=x, valid=valid, area=area)


def run():
  import pcbnew
  import json

  def loop(points):
    ring = pcbnew.SHAPE_LINE_CHAIN()
    for x, y in points:
      ring.Append(x * 1000000, y * 1000000)
    ring.SetClosed(True)
    return ring

  result = []
  for design in shapes():
    seq = design["rings"]
    poly = pcbnew.SHAPE_POLY_SET()
    poly.AddOutline(loop(seq[0]))
    for h in seq[1:]:
      poly.AddHole(loop(h), 0)
    result.append(dict(area=poly.Area() / 10**12, crossing=poly.IsSelfIntersecting()))
  print(json.dumps(dict(source=pcbnew.GetBuildVersion(), measurements=result), allow_nan=False))


if __name__ == "__main__":
  run()
