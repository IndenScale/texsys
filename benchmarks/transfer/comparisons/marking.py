"""Seal the response set. Score only recomputed engineering evidence and paired response positions."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_exam as pe  # noqa:E402
import stress  # noqa:E402
from paired_exam import load, check, encode, digest, file_sha, fingerprint, sheets, local, save_once  # noqa:E402

REGISTRATION = "sha256:0bff98dab9017645b48192d00fce6f3a25a48c9bad033bcb974f95cb5141ab91"


def mark_copy(raw, subject):
  state = dict(
    protocol=False, exact=False, design_equal=False, same_bytes=False, state="invalid_action", decision=None, merit=None
  )
  try:
    action, data = local.action(raw, subject["record"]["initial"])
  except (ValueError, RecursionError, OverflowError, TypeError):
    return state
  reference = subject["pairs"]["reference"]
  target = dict(plan=reference["plan"])
  model = sheets.issued(subject["profile"]["recipe"])
  hard, quality = model.judge(subject["profile"], subject["certificate"], data)
  state.update(
    protocol=True,
    exact=encode(action) == encode(dict(design=target)),
    design_equal=fingerprint(data) == fingerprint(target),
    same_bytes=raw == encode(dict(design=target)),
    state=hard["status"],
    decision=hard["digest"],
    merit=quality["digest"],
  )
  if state["design_equal"]:
    check(state["decision"] == reference["result"]["decision"] and state["state"] == "pass", "Reference copy rejected")
  return state


def receipt(home, method, a, b):
  results = {}
  for partition, seal in [("dev", a), ("transfer", b)]:
    file = home / (partition + "-run.json")
    check(file_sha(file) == seal, "Changed trial ledger")
    info = load(file)
    check(info["partition"] == partition and info["method"] == REGISTRATION, "Unbound trial")
    expected = [k for k in method["order"] if pe.SOURCES[method["entries"][k]["problem"].split("/")[0]][2] == partition]
    check(set(info["results"]) == set(expected), "Missing outcomes")
    for k, final in info["results"].items():
      path = pe.response(home, k)
      check(file_sha(path) == final and not path.is_symlink() and path.stat().st_nlink == 1, "Result changed")
      results[k] = load(path)
  check(set(results) == set(method["order"]), "Out-of-scope trial")
  check(set((home / "outputs").iterdir()) == {pe.response(home, k) for k in results}, "Unexpected response artifact")
  return results


def pair(first, second):
  if not (first in ("A", "B") and second in ("A", "B")):
    return "protocol"
  return {("A", "A"): "fixed_a", ("B", "B"): "fixed_b", ("B", "A"): "both_wrong", ("A", "B"): "both_correct"}[
    first, second
  ]


def group(a, b):
  return "tie" if a == b else ("correct" if a < b else "wrong")


def controls(ref, alt):
  a, b = [p["result"]["sheet"]["figures"] for p in (ref, alt)]
  return dict(
    shorter=group(len(encode(ref["plan"])), len(encode(alt["plan"]))),
    lexical=group(encode(ref["plan"]), encode(alt["plan"])),
    cheaper=group(a["resources"]["value"], b["resources"]["value"]),
    first_breach=group(
      int(bool(stress.interpret(ref["result"]["sheet"]))), int(bool(stress.interpret(alt["result"]["sheet"])))
    ),
  )


def score_tasks(method, tasks, requests, results):
  rows = {}
  for case, item in tasks.items():
    record = dict(
      group=item["group"],
      partition=item["partition"],
      family=item["record"]["kind"],
      observation=item["observation"],
      alias=None,
      probes=stress.probe(item),
      comparisons={},
    )
    origin = item["pairs"]["reference"]
    for kind, mode, pos, data in pe.questions(item):
      packet = encode(data).encode()
      key = digest(packet)
      meta = method["entries"][key]
      check(
        packet == requests[key] and (kind, mode, pos) == (meta["kind"], meta["mode"], meta["target"]),
        "Swapped submission",
      )
      if case != meta["problem"]:
        check(case in meta["same_request"] and record["alias"] in (None, meta["problem"]), "Alias mismatch")
        record["alias"] = meta["problem"]
      reply = results[key]
      pe.verify(reply, key, data["max_tokens"])
      stats = dict(
        request=key,
        truncated=reply["finish"] == "length",
        input=reply["usage"]["prompt_tokens"],
        output=reply["usage"]["completion_tokens"],
        milliseconds=reply["latency_ms"],
      )
      raw = reply["content"]
      if kind == "copy":
        record["copy"] = dict(**stats, **mark_copy(raw, item))
      else:
        alternative = item["pairs"][kind]
        pair_record = record["comparisons"].setdefault(
          kind,
          dict(
            change=alternative["change"],
            rules=alternative["result"]["failures"],
            controls=controls(origin, alternative),
            raw=[],
            calculation=[],
          ),
        )
        check(sheets.rank(origin["result"], alternative["result"]) == 0, "Unexpected direction")
        label = "AB"[pos]
        valid = raw in ("A", "B")
        pair_record[mode].append(
          dict(
            **stats, choice=raw if valid else None, protocol=valid, correct=raw == label, relaxed=raw.strip() == label
          )
        )
    for comparison in record["comparisons"].values():
      for kind in ("raw", "calculation"):
        comparison[kind + "_pair"] = pair(*(r["choice"] for r in comparison[kind]))
    rows[case] = record
  return rows


def counts(m):
  return dict(Counter(m))


def summarize(rows):
  repeat = [z["copy"] for z in rows]
  copy = dict(
    n=len(repeat),
    states=counts(r["state"] for r in repeat),
    **{
      k: sum(z[k] for z in repeat)
      for k in ("protocol", "exact", "same_bytes", "design_equal", "truncated", "input", "output")
    },
  )
  output = dict(problems=len(rows), copy=copy, aliases=sum(z["alias"] is not None for z in rows))
  for level in ("hard", "quality"):
    trials = [z["comparisons"][level] for z in rows if level in z["comparisons"]]
    res = dict(
      pairs=len(trials),
      changes=counts(z["change"] for z in trials),
      defects=counts(k for z in trials for k in set(z["rules"])),
      controls={
        name: counts(z["controls"][name] for z in trials) for name in ("cheaper", "shorter", "lexical", "first_breach")
      },
    )
    for kind in ("raw", "calculation"):
      individual = [x for z in trials for x in z[kind]]
      res[kind] = dict(
        requests=len(individual),
        pairs=counts(z[kind + "_pair"] for z in trials),
        **{
          k: sum(x[k] for x in individual) for k in ("protocol", "correct", "relaxed", "truncated", "input", "output")
        },
      )
    res["paired"] = counts(
      ("hit" if z["raw_pair"] == "both_correct" else "miss")
      + "_"
      + ("hit" if z["calculation_pair"] == "both_correct" else "miss")
      for z in trials
    )
    output[level] = res
  return output


def release(home, dev, transfer):
  method, tasks, requests = pe.prepare(home, REGISTRATION)
  outputs = receipt(home, method, dev, transfer)
  rows = score_tasks(method, tasks, requests, outputs)
  families = defaultdict(list)
  for row in rows.values():
    for key in ["records", "records/" + row["partition"], "records/" + row["group"]]:
      families[key].append(row)
    if row["alias"] is None:
      for key in ["distinct", row["partition"], row["family"], row["partition"] + "/" + row["family"]]:
        families[key].append(row)
  check(len(families["distinct"]) == method["unique"], "Repeated public view")
  probes = counts(x for row in rows.values() for test in row["probes"].values() for x in test.values())
  result = dict(
    format="texsys.transfer.paired-results/1",
    parents=dict(registration=REGISTRATION, dev=dev, transfer=transfer),
    code=dict(mark=file_sha(Path(__file__)), stress=file_sha(Path(stress.__file__))),
    probes=probes,
    calls=len(outputs),
    wall_ms=round(sum(k["latency_ms"] for k in outputs.values()), 2),
    usage={key: sum(r["usage"][key] for r in outputs.values()) for key in ("prompt_tokens", "completion_tokens")},
    panels={k: summarize(group) for k, group in families.items()},
    tasks=rows,
  )
  save_once(home / "marks.json", result)
  save_once(home / "answers.json", outputs)
  for label in ["dev", "transfer", "distinct"]:
    panel = result["panels"][label]
    print(
      label,
      panel["copy"]["exact"],
      panel["problems"],
      [
        [panel[kind][mode]["pairs"].get("both_correct", 0) for mode in ["raw", "calculation"]]
        for kind in ["hard", "quality"]
      ],
    )
  print(file_sha(home / "marks.json"), file_sha(home / "answers.json"))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("folder", type=Path)
  parser.add_argument("dev")
  parser.add_argument("transfer")
  args = parser.parse_args()
  release(args.folder.resolve(), args.dev, args.transfer)
