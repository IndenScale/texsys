"""Compare independent editions of an announcement using their own original contracts and test boundaries."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study as st  # noqa:E402
from offline import REG, SOURCES  # noqa:E402
import edition  # noqa:E402
import comparison  # noqa:E402


def extract(home, key):
  split, pin, _ = SOURCES[key]
  path = home / (key + "-report.json")
  st.check(st.file_sha(path) == pin, "Incorrect study")
  data = st.read(path)
  run, _, _ = st.bound(home, split, key, data["receipt"])
  base = run / "work/notice/review/release"
  tasks = st.read(base / "report.json")["tasks"]
  pool = st.read(home / "panel/pool.json")["records"]
  table = {}
  for gid, v in data["records"].items():
    if v["kind"] != "declaration":
      continue
    label = pool[gid]["info"]["url"]
    st.check(label not in table, "Repeated carrier")
    records = {}
    for k in v["tasks"]:
      info = data["tasks"][k]
      tag = info["task"]
      role = info["family"]
      item = st.read(base / "parts" / tasks[tag]["entry"] / (tag + ".json"))
      name, profile, pub, _, checks = item["job"]
      st.check(
        tag == name
        and profile["digest"] == pub["contract"] == info["contract"]
        and role == profile["recipe"]["family"],
        "Contract drift",
      )
      st.check(role not in records, "Ambiguous claim")
      study = profile["recipe"]
      controls = {}
      for label2, design in item["choices"].items():
        hard, grade = edition.check_one(profile, item["certificate"], design)
        st.check(hard["digest"] == checks[label2]["digest"] and grade == item["decisions"][label2], "Failed recheck")
        controls[label2] = dict(
          status=hard["status"], candidate=hard["candidate"], quality=grade["value"], objective=grade["rewards"]
        )
      facts = {k: v for k, v in pub.items() if k not in ("code", "contract", "origin", "subject")}
      st.check(facts["observed"] == study["observed"] and facts["study"] == study["study"], "Broken public facts")
      records[role] = (
        profile,
        dict(
          visible=st.fingerprint(facts),
          recipe=st.fingerprint(study),
          form=info["form"],
          bound=item["certificate"]["lower"],
          controls=controls,
        ),
      )
    table[label] = (v, records)
  return table


def sweep(a, b):
  f = a["recipe"]
  if f != b["recipe"] or f["family"] != "recovery":
    return None
  limit = f["study"]["max_per_type"] + 1
  dim = len(f["observed"]["equipment"])
  st.check(limit**dim <= 100000, "Grid too large")
  stats = Counter()
  least = None
  digest = []
  for options in product(range(limit), repeat=dim):
    proposed = dict(plan=[list(options)])
    expected = comparison.calculate(f, proposed)
    hard = [edition.judge(c, proposed) for c in (a, b)]
    observed = [(h["status"], h["quality"]["value"] if h["quality"] else None) for h in hard]
    gold = ("pass" if expected is not None else "fail", expected)
    stats["attempts"] += 1
    stats[gold[0]] += 1
    stats["unequal"] += int(observed[0] != observed[1])
    stats["unmatched"] += int(any(s != gold for s in observed))
    if expected is not None and (least is None or least > expected):
      least = expected
    digest.append([list(options), gold, observed])
  return dict(**stats, bound=least, digest=st.fingerprint(digest))


def compare(home):
  st.require(home, REG)
  before, after = [extract(home, key) for key in ("first", "paired")]
  st.check(before.keys() == after.keys(), "Unmatched origin")
  counts = Counter()
  rows = {}
  for url, (one, old) in before.items():
    two, new = after[url]
    counts["pairs"] += 1
    counts["state_match"] += int(one["state"] == two["state"])
    counts["issues_match"] += int(one["issues"] == two["issues"])
    counts["both_issued"] += int(bool(old and new))
    counts["both_deferred"] += int(not old and not new)
    a, b = (v.get("projection") for v in (one, two))
    claims = (a["claims"] == b["claims"]) if a and b else None
    counts["claims_compared"] += int(claims is not None)
    counts["claims_match"] += int(claims is True)
    details = {}
    for key in old.keys() & new.keys():
      (c1, left), (c2, right) = old[key], new[key]
      equal = left == right
      checked = sweep(c1, c2)
      counts["paired_contracts"] += 1
      counts["equivalent_contracts"] += int(equal)
      counts["proposals"] += checked["attempts"] if checked else 0
      counts["control_pairs"] += len(left["controls"])
      counts["mismatch"] += int(
        not equal or not checked or checked["unmatched"] or checked["unequal"] or checked["bound"] != left["bound"]
      )
      details[key] = dict(
        original=c1["digest"], alternate=c2["digest"], equal=equal, first=left, second=right, grid=checked
      )
    rows[one["key"]] = dict(
      url=url,
      groups=[one["group"], two["group"]],
      admission=[one["state"], two["state"]],
      issues=[one["issues"], two["issues"]],
      claims_equal=claims,
      families=[sorted(old), sorted(new)],
      decisions=details,
    )
  return dict(
    format="texsys.portfolio.carriers/1",
    frozen=REG,
    reports=[SOURCES[k][1] for k in ("first", "paired")],
    method=st.file_sha(Path(__file__)),
    summary=dict(counts),
    pairs=rows,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  a = p.parse_args()
  result = compare(a.home.resolve())
  print(st.save(a.home / "carriers.json", result), result["summary"])
