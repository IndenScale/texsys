"""Record the experiment before using the independent presentation groups. Replay is deterministic."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = LAB.parents[1]
FACTORY = ROOT / "tools/environment_factory"
sys.path[:0] = [str(FACTORY / "triads"), str(LAB / "comparisons"), str(LAB / "crossviews")]
import contrast as c  # noqa:E402
import layout  # noqa:E402
import paired_exam as pe  # noqa:E402
import enrollment as original  # noqa:E402
from paired_exam import check, load, file_sha, fingerprint, digest, encode, save_once, sheets  # noqa:E402

EARLIER = "sha256:0bff98dab9017645b48192d00fce6f3a25a48c9bad033bcb974f95cb5141ab91"
SESSIONS = {
  "dev": "edcde19ed007f4a50e325322167fc6ee473416a1d54991eb2b3d06062f6ac939",
  "first": "f4f8fabe67dc0fb33029d4be7c4ec87d3fa7bbe1ccaa2388aff0cddd1f60e9c7",
  "second": "7ba8bb66bb63f80dc0528481b9b2efa8b575ca5885e60dce5fb04ea3fbab2466",
}
BOARDS = {
  "first": "eddf61c6ac21a22c05d1c308df2f97b79b4a063f8d339537bbf5a3695d1ccb28",
  "second": "075a2505669bbb063d99bf7b07091720f9f96d9f0093a9b2c2bdc6e101ec3edd",
}
SALT = "texsys/triads/27/"
PANELS = ("dev", "transfer", "board", "session")


def method(base):
  paths = [Path(p.__file__).resolve() for p in (c, layout, c.neighbors, pe, original)]
  paths.extend([Path(__file__), HERE / "protocol.md", FACTORY / "time_series/uv.lock"])
  register = base / "read26/method.json"
  check(file_sha(register) == EARLIER, "Previous registration moved")
  previous = load(register)["implementation"]
  check(all(file_sha(ROOT / p) == pin for p, pin in previous.items()), "Previous generator changed")
  return dict(
    format="texsys.transfer.triad-plan/1",
    salt=SALT,
    before=EARLIER,
    subjects=original.INDEXED,
    power=SESSIONS,
    omit=BOARDS,
    model=pe.MODEL,
    implementation={p.relative_to(ROOT).as_posix(): file_sha(p) for p in paths},
  )


def extra_heads(base):
  home = base / "views21"
  excluded = set()
  for label, pin in BOARDS.items():
    p = home / ("indexed-" + label) / "study.json"
    check(file_sha(p) == "sha256:" + pin, "Changed exclusion")
    excluded.update(x["form"] for x in load(p)["groups"].values() if "task" in x)
  study = original.snapshot(home, "dev", "indexed", original.INDEXED)
  selected = {}
  for _, entry, item in original.packets(home, study):
    identity = entry["form"]
    if identity in excluded:
      continue
    incumbent = selected.get(identity)
    if incumbent is None or incumbent["name"] > item["name"]:
      selected[identity] = item
  check(len(selected) >= 120, "Incomplete task stock")
  for form in sorted(selected, key=lambda f: digest((SALT + f).encode()))[:120]:
    v = selected[form]
    word = "# " + v["name"] + "\n\n" + sheets.indexed.prompt(v["record"]) + "\n\n" + pe.delivery.CONTRACT
    facts, body = pe.observation.view(v["record"], word, v["name"])
    yield (
      "board/" + v["name"],
      dict(
        group="board",
        partition="board",
        observation=fingerprint([facts, body]),
        profile=v["profile"],
        certificate=v["certificate"],
        plan=v["choices"]["reference"]["plan"],
      ),
    )


def extra_power(base):
  for panel, stamp in SESSIONS.items():
    home = base / "power20" / ("audit-" + panel)
    path = home / "review.json"
    check(file_sha(path) == "sha256:" + stamp, "Unverified review")
    for group, notes in sorted(load(path)["groups"].items()):
      folder = home / "harbor" / group / "primary"
      check(fingerprint(pe.harbor_pack.inventory(folder)) == notes["dataset"], "Dataset differs")
      for name in sorted(notes["actions"]):
        task = folder / "tasks" / name
        data = load(task / "environment/public/record.json")
        fact, word = pe.observation.view(data, (task / "instruction.md").read_text(), name)
        profile = load(task / "tests/contract.json")
        check(all(fact[k] == profile["recipe"][k] for k in ["study", "observed"]), "Wrong input")
        yield (
          group + "/" + name,
          dict(
            group=group,
            partition="session",
            observation=fingerprint([fact, word]),
            profile=profile,
            certificate=load(task / "tests/certificate.json"),
            plan=load(task / "solution/design.json")["plan"],
          ),
        )


def groups(base):
  _, first, _ = pe.prepare(base / "read26", EARLIER)
  for key, item in first.items():
    v = {k: item[k] for k in ("group", "partition", "observation", "profile", "certificate")}
    yield key, dict(v, plan=item["pairs"]["reference"]["plan"])
  yield from extra_heads(base)
  yield from extra_power(base)


def make(source):
  rows = {}
  known = {}
  duplicates = {}
  visits = Counter()
  for key, item in source:
    obs = item["observation"]
    case = item["partition"]
    visits[case] += 1
    if obs in known:
      duplicates[key] = known[obs]
      continue
    known[obs] = key
    triple = c.choices(item)
    record = dict(
      partition=case,
      family=item["profile"]["recipe"]["family"],
      contract=item["profile"]["digest"],
      observation=obs,
      selected=False,
      contrast=triple,
    )
    rows[key] = record
  for partition in PANELS:
    ids = sorted(
      (k for k, v in rows.items() if v["partition"] == partition and v["contrast"]["status"] == "pass"),
      key=lambda k: rows[k]["observation"],
    )
    for name in ids[:60] if partition in ("board", "session") else ids:
      rows[name]["selected"] = True
  return rows, duplicates, visits


def questions(payload, rule):
  for level, mode, pos, doc in layout.all_pairs(payload, rule):
    question = encode(doc) + "\nSelect A or B."
    data = pe.packet(layout.INSTRUCTION, question, 16)
    yield level, mode, pos, encode(data).encode()


def issue(home, pin):
  check(
    file_sha(home / "method.json") == pin and load(home / "method.json") == method(home.parent),
    "Different registration",
  )
  sources = dict(groups(home.parent))
  actual, overlaps, counts = make(sources.items())
  check(counts == dict(dev=71, transfer=74, board=120, session=161), "Changed input counts")
  assignments = {}
  requests = {}
  for tag, row in actual.items():
    if not row["selected"]:
      continue
    rule = sources[tag]["profile"]["recipe"]
    triplet = row["contrast"]
    row["probes"] = layout.stress(rule, triplet)
    for level, mode, position, raw in questions(triplet, rule):
      key = digest(raw)
      if key in requests:
        alias = assignments[key]
        check(
          requests[key] == raw and alias["position"] == position and alias["level"] == level and alias["mode"] == mode,
          "Conflicting projection",
        )
        alias["same"].append(tag)
      else:
        assignments[key] = dict(case=tag, mode=mode, position=position, level=level, same=[])
        requests[key] = raw
  n = sum(v["selected"] for v in actual.values())
  check(sum(1 + len(x["same"]) for x in assignments.values()) == 18 * n, "Missing comparison")
  return dict(
    format="texsys.transfer.triad-questions/1",
    method=pin,
    inputs=dict(counts),
    identical=overlaps,
    subjects=actual,
    order=sorted(requests, key=lambda k: (PANELS.index(actual[assignments[k]["case"]]["partition"]), k)),
    requests=assignments,
  ), requests


def freeze(home, pin):
  registry, _ = issue(home, pin)
  for k in PANELS:
    v = [r for r in registry["subjects"].values() if r["partition"] == k]
    print(
      k,
      len(v),
      sum(item["selected"] for item in v),
      Counter(r["contrast"].get("lexical", r["contrast"].get("reason")) for r in v),
      flush=True,
    )
  save_once(home / "questions.json", registry)
  print(len(registry["order"]), file_sha(home / "questions.json"), flush=True)


def read(home, pin):
  path = home / "questions.json"
  check(file_sha(path) == pin, "Response set not registered")
  return load(path, max_bytes=96 * 1024 * 1024)


def run(home, pin):
  reg = read(home, pin)
  check(
    load(home / "method.json") == method(home.parent) and file_sha(home / "method.json") == reg["method"],
    "Modified generator",
  )
  request_map = {}
  for key, desc in reg["subjects"].items():
    if not desc["selected"]:
      continue
    for i, j in ((0, 1), (1, 0), (0, 2), (2, 0), (1, 2), (2, 1)):
      book = desc["contrast"]["options"]
      docs = [dict(plan=book[z]["plan"], figures=book[z]["proof"]["sheet"]["figures"]) for z in [i, j]]
      for mode in layout.MODES:
        doc = layout.display(docs, mode)
        query = pe.packet(layout.INSTRUCTION, encode(doc) + "\nSelect A or B.", 16)
        raw = encode(query).encode()
        sha = digest(raw)
        record = reg["requests"][sha]
        check(
          key in [record["case"], *record["same"]] and record["position"] == int(i > j) and record["mode"] == mode,
          "Presentation differs",
        )
        request_map[sha] = raw
  check(set(reg["order"]) == set(request_map) == set(reg["requests"]), "Request count drift")
  results = {}
  for j, k in enumerate(reg["order"], 1):
    path = pe.response(home, k)
    if not path.exists():
      save_once(path, pe.complete(request_map[k]))
    pe.verify(load(path), k, 16)
    results[k] = file_sha(path)
    if j == 1 or not j % 25:
      print(j, len(request_map), flush=True)
  save_once(home / "replies.json", dict(questions=pin, results=results))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("phase", choices=["method", "build", "run"])
  parser.add_argument("--pin")
  opts = parser.parse_args()
  home = opts.home.resolve()
  if opts.phase == "method":
    save_once(home / "method.json", method(home.parent))
    print(file_sha(home / "method.json"))
  elif opts.phase == "build":
    freeze(home, opts.pin)
  else:
    run(home, opts.pin)
