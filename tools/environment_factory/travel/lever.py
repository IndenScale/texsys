"""Quasistatic lever and elastic gauge dimensioning. Exact rational evaluation of finite measured supports."""

from fractions import Fraction
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as fingerprint

STUDY = {
  "arms_mm": [14, 17, 20, 23, 26, 29, 32],
  "max_span_mm": 52,
  "lever_fee": 2,
  "min_arm_per_stroke": 4,
  "heads": [
    [100000, 900, 350, 85],
    [160000, 1300, 600, 98],
    [230000, 1900, 850, 109],
    [330000, 2400, 1200, 122],
    [450000, 3500, 1800, 161],
  ],
  "stages": [
    [3200, 3300, 1700, 240, 85],
    [4200, 2500, 2000, 325, 98],
    [5300, 1900, 2360, 420, 116],
    [6300, 2600, 2800, 600, 159],
    [4600, 3900, 3100, 650, 168],
  ],
  "readout": [[12, 12], [6, 32], [2, 63]],
  "force_error_mgf": 1200,
  "position_error_um": 5,
  "load_percent": 110,
  "mn_factor": [196133, 20000000],
}
RULES = (
  "span",
  "swing",
  "gauge_range",
  "thrust",
  "force_accuracy",
  "position_accuracy",
  "carriage",
  "energy_reservoir",
  "cycle_loss",
  "station_order",
)


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"field", "family", "study", "observed"}
    and r["field"] == "instrument"
    and r["family"] == "lever"
    and fingerprint(r["study"]) == fingerprint(STUDY),
    "lever laboratory",
  )
  f = r["observed"]
  require(
    type(f) is dict and set(f) == {"travel_um", "peak_mgf", "loss_2", "gap_um", "stroke", "energy", "separation"},
    "physical support",
  )

  def bounded(v, a, b):
    return type(v) is int and a <= v <= b

  require(
    bounded(f["travel_um"], 1000, 7000)
    and bounded(f["peak_mgf"], 5001, 400000)
    and bounded(f["loss_2"], 1, 10**14)
    and bounded(f["gap_um"], 25, 25),
    "measurement limits",
  )
  T = f["travel_um"]
  P = f["peak_mgf"]
  for name, domain in (
    ("stroke", ((0, T), (0, P))),
    ("energy", ((-(10**14), 10**14), (0, P**2))),
    ("separation", ((25, T), (-P, P))),
  ):
    points = f[name]
    require(type(points) is list and 1 <= len(points) <= 1024, "support length")
    require(
      all(
        type(v) is list and len(v) == 2 and all(bounded(x, *limits) for x, limits in zip(v, domain, strict=True))
        for v in points
      ),
      "support coordinate",
    )
    sign = 1 if name == "separation" else -1
    require(all(sign * (b[0] - a[0]) > 0 and a[1] < b[1] for a, b in zip(points, points[1:])), "support order")
  require(
    f["stroke"][0][0] == T
    and f["stroke"][-1][1] == P
    and f["energy"][-1][1] == P**2
    and f["energy"][0][0] >= f["loss_2"],
    "retained extrema",
  )


def measurements(f, study, plan):
  a, b, i, j, k = plan
  scale = Fraction(a, b)
  span, K, U, head_cost = study["heads"][i]
  travel, thrust, capacity, loss, stage_cost = study["stages"][j]
  pitch, encoder_cost = study["readout"][k]
  conversion = Fraction(*study["mn_factor"])
  inflated = f["peak_mgf"] * Fraction(study["load_percent"], 100) / scale
  position = max(x * scale + F / (scale * K) for x, F in f["stroke"])
  # With F in mgf and displacement in micrometres, multiply by mN/mgf and divide by 1000 for microjoules.
  stock = max((w + q / (K * scale**2)) * conversion / 2000 for w, q in f["energy"])
  gap = min(dx * scale - drop / (scale * K) for dx, drop in f["separation"])
  measures = [
    (a + b, study["max_span_mm"], "mm"),
    (Fraction(f["travel_um"] * study["min_arm_per_stroke"], 1000), b, "mm"),
    (inflated, span, "mgf"),
    (inflated * conversion, thrust, "mN"),
    (U * scale, study["force_error_mgf"], "mgf"),
    ((Fraction(pitch, 2) + Fraction(U, K)) / scale, study["position_error_um"], "um"),
    (position, travel, "um"),
    (stock, capacity, "uJ"),
    (f["loss_2"] * conversion / 2000, loss, "uJ"),
    (pitch + Fraction(2 * U, K), gap, "um"),
  ]
  return measures, (a + b) * study["lever_fee"] + head_cost + stage_cost + encoder_cost


def assess(r, plan):
  need(type(plan) is list and len(plan) == 5 and all(type(x) is int for x in plan), "five integer choices required")
  study = r["study"]
  need(all(x in study["arms_mm"] for x in plan[:2]), "arm catalogue")
  need(
    all(0 <= x < len(study[which]) for x, which in zip(plan[2:], ("heads", "stages", "readout"), strict=True)),
    "measurement option",
  )
  rows, price = measurements(r["observed"], study, plan)
  checks = []

  def pair(value):
    return [value.numerator, value.denominator]

  for key, (wanted, provided, unit) in zip(RULES, rows, strict=True):
    checks.append(
      dict(
        rule=key,
        status="pass" if wanted <= provided else "fail",
        required=pair(wanted),
        available=pair(provided),
        margin=pair(provided - wanted),
        unit=unit,
      )
    )
  passed = all(row["status"] == "pass" for row in checks)
  return checks, dict(value=price, direction="min", metric="fixture_cost") if passed else None
