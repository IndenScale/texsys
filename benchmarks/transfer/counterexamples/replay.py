"""Check one archived submission and its positive control, without an inference or container runtime."""

from argparse import ArgumentParser
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = HERE.parent / "evidence/counterexamples"
MANIFEST = "sha256:6348e835894792492c9d3ab5aff46fb849d36c2b5232bbc3b9583cd135589de1"
MODULES = {
  "indexed_head": ("detent", "detent_bound"),
  "auxiliary": ("coupled_limit", "coupled_bound"),
  "planes": ("plane_limit", "plane_bound"),
}
sys.path[:0] = [
  str(ROOT / "src"),
  *(str(ROOT / "tools/environment_factory" / p) for p in ("delivery", "crossviews", "coupling", "fabrics")),
]
import qualified  # noqa:E402
from texsys.strict_json import loads  # noqa:E402
from texsys.evidence import canonical_json_digest as pin  # noqa:E402


def check(ok, detail):
  if not ok:
    raise ValueError(detail)


def trusted(p, seal):
  check(not p.is_symlink() and p.is_file() and p.stat().st_size <= 262144, "Missing or oversized replay input")
  data = p.read_bytes()
  check("sha256:" + sha256(data).hexdigest() == seal, "Untrusted replay input")
  return loads(data.decode())


def read_pair(key, root=DATA):
  index = trusted(root / "manifest.json", MANIFEST)
  check(key in index, "Unknown replay input")
  item = trusted(root / (key + ".json"), index[key])
  check(item["format"] == "texsys.replay.pair/1" and item["trace"]["label"] == key, "Inconsistent provenance")
  return item


def comparison(rule, design, key):
  """An intentionally weakened test may miss this defect. Never used to grant a passing score."""
  x = design["plan"]
  obs = rule["observed"]
  if rule["family"] == "indexed_head":
    from fixture_faults import simulate

    result = simulate(obs, design)
    layouts = result["layouts"]
    if key == "time_only":
      weak = all(t["strokes"] + t["changes"] <= t["limit"] for t in layouts)
    elif key == "no_change_cost":
      weak = all(t["identifiable"] and t["strokes"] <= t["limit"] for t in layouts)
    else:
      raise ValueError("Unspecified shortcut")
    return dict(weakened=weak, admitted=result["admitted"], layouts=layouts)
  if rule["family"] == "auxiliary":
    from transfer_flow import inspect

    def route(w):
      return inspect(obs["stress_w"], rule["study"]["options"], x[2:], w, x[1] - 1)

    draw = obs["coolers"][x[0] - 1][3]
    result = route(draw)
    deficits = {k: min(d.values()) for k, d in result["deficits_w30"].items()}
    if key == "normal_only":
      weak = deficits["normal"] == 0
    elif key == "ignore_auxiliary":
      weak = route(0)["pass_all"]
    else:
      raise ValueError("Unspecified shortcut")
    return dict(weakened=weak, admitted=result["pass_all"], pump_w=draw, deficits_w30=deficits)
  check(rule["family"] == "planes" and key == "single_end", "Unknown fault family")
  t = rule["study"]
  classes = obs["classes"]
  check(all(a + b <= n for (_, n), a, b in zip(classes, x[::2], x[1::2], strict=True)), "Bad stock")
  planes = []
  for k in range(2):
    blocks = [links for (links, _), count in zip(classes, x[k::2], strict=True) for _ in range(count)]
    rates = [rate for block in blocks for rate in block]
    total = sum(rates)
    check(total >= t["normal_gbps"] and len(rates) <= t["max_ends"], "Invalid base reservation")
    planes.append(
      dict(ends=len(rates), nominal=total, logical=total - max(rates), correlated=total - max(map(sum, blocks)))
    )

  def enough(metric):
    return min(p[metric] for p in planes) >= t["after_loss_gbps"]

  index = sum(t["index_per_end"] * p["ends"] + t["index_per_gbps"] * p["nominal"] for p in planes)
  return dict(weakened=enough("logical"), admitted=enough("correlated"), planes=planes, index=index)


def review(item, *, rebind=False):
  original = item["profile"]
  rule = original["recipe"]
  key = item["trace"]["label"]
  kernel, bounds = map(import_module, MODULES[rule["family"]])
  current = qualified.bind(rule, original["source"], kernel)
  ticket = item["certificate"]
  if rebind:
    # A new name cannot turn an invalid old proof into a lower bound. earned() rechecks it.
    ticket = qualified.certificate(current, ticket["proof"], bounds)
  else:
    check(pin(original) == pin(current), "Evaluator differs from the archived contract")
  report = dict(
    case=key,
    task=item["trace"]["task"],
    origin=item["trace"]["origin"],
    contract=current["digest"],
    archived_contract=original["digest"],
    certificate=ticket["digest"],
    archived_certificate=item["certificate"]["digest"],
    mode="regrade" if rebind else "exact",
  )
  for label, expected in [("positive", True), ("negative", False)]:
    pair = item[label]
    design = pair["design"]
    hard = qualified.judge(current, kernel, json.dumps(design, allow_nan=False).encode())
    merit = qualified.earned(current, hard, ticket, bounds)
    if not rebind:
      check(hard["digest"] == pair["decision"], "Changed decision")
    check(
      hard["status"] == ("pass" if expected else "fail") and hard["product_release"] is False,
      "Unexpected hard decision",
    )
    check(
      merit["rewards"] == dict(at_bound=int(expected), reward=int(expected), efficiency=float(expected))
      and merit["quality_available"] is expected
      and bounds.calculate(rule, design) == merit["value"],
      "Unexpected quality",
    )
    cross = comparison(rule, design, key)
    check(
      cross["admitted"] is expected and cross["weakened"] is True, "Independent control did not isolate the shortcut"
    )
    if key == "single_end":
      check(cross["index"] == merit["bound"], "Not an equal-cost counterexample")
    failed = [x for x in hard["checks"] if x["status"] == "fail"]
    if not expected:
      check(failed and hard["quality"] is None and not hard["issue"], "Unrelated syntax or execution failure")
      if item["trace"]["origin"] == "archived_direct":
        trace = item["trace"]
        check(
          pin(design) == trace["action"]["candidate"] and (rebind or pin(failed) == pin(trace["feedback"]["issues"])),
          "Model trace differs",
        )
    report[label] = dict(
      decision=hard["digest"],
      archived_decision=pair["decision"],
      candidate=hard["candidate"],
      status=hard["status"],
      violations=failed,
      rewards=merit["rewards"],
      value=merit["value"],
      comparison=cross,
    )
  return report


def main():
  ap = ArgumentParser(description=__doc__)
  group = ap.add_mutually_exclusive_group(required=True)
  group.add_argument("--case", action="append", choices=tuple(trusted(DATA / "manifest.json", MANIFEST)))
  group.add_argument("--all", action="store_true")
  ap.add_argument(
    "--rebind",
    action="store_true",
    help="Grade the two frozen designs with current code. Preserve the old identifiers.",
  )
  args = ap.parse_args()
  names = trusted(DATA / "manifest.json", MANIFEST) if args.all else args.case
  for key in names:
    print(json.dumps(review(read_pair(key), rebind=args.rebind), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
  main()
