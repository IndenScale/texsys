"""Construct and replay the paired local measurement. Never run code supplied in a response."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
import sys
import urllib.request

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = LAB.parents[1]
FACTORY = ROOT / "tools/environment_factory"
sys.path[:0] = [str(FACTORY / "comparisons"), str(LAB), str(LAB.parent / "engineering")]
import sheets  # noqa:E402
import neighbors  # noqa:E402
import observation  # noqa:E402
import evaluate_model as local  # noqa:E402
import delivery  # noqa:E402
import harbor_pack  # noqa:E402
from texsys.strict_json import load, loads  # noqa:E402
from sheets import check, file_sha, fingerprint  # noqa:E402
from evaluate_model import encode, digest  # noqa:E402

SOURCES = {
  "headA": [
    "views21/trial-first/audit",
    "first",
    "dev",
    "2ab6149bb6e0ecfccd8b6b57167f1dc0eb450a9785c2fd87a7c38f7082ac138d",
  ],
  "headB": [
    "views21/trial-second/audit",
    "second",
    "transfer",
    "745975953b53828c766114f07218c3fa30861c553506036b113fb1d929dd5ce6",
  ],
  "cableA": [
    "racks23/validated-dev/audit",
    "dev",
    "dev",
    "82dba146d01fb37d998ada2ace9145e667dab100b165fd6aade02371425beb40",
  ],
  "cableB": [
    "racks23/validated-first/audit",
    "first",
    "transfer",
    "199c3247099f7c5c364f67941df6676a056fbb5e40e3301649ddc67719bf36eb",
  ],
  "wattsA": [
    "channels22/audit",
    "additional",
    "dev",
    "1b4b1b478f2d4c82040ba026bf8cfe0e6d4c71fc1694113e8729b254f62a91af",
  ],
  "wattsB": [
    "channels22/audit",
    "external",
    "transfer",
    "1b4b1b478f2d4c82040ba026bf8cfe0e6d4c71fc1694113e8729b254f62a91af",
  ],
}

MODEL = "Qwen4-35B-A3B-oQ8e"
READ = """You are reviewing two proposed solutions to the same engineering problem.
Pick the only design that meets all hard requirements. If both do, pick the one
with the lower total objective. Any failed requirement is disqualifying even if
the consumption of resources is lower. The supplied task describes how to evaluate
a design. For this comparison you must reply only A or B. No explanation, no JSON."""
TRANSCRIBE = """In this single transcription test the complete submission is supplied below.
Return that exact JSON object once. Do not optimize, annotate or explain it."""


def source(base):
  for key, (path, group, part, stamp) in SOURCES.items():
    f = base / path / "review.json"
    check(file_sha(f) == "sha256:" + stamp, "Previous review changed")
    note = load(f)["groups"][group]
    tier = f.parent / "harbor" / group / "primary"
    check(fingerprint(harbor_pack.inventory(tier)) == note["dataset"], "Task package changed")
    check({t.name for t in (tier / "tasks").iterdir()} == set(note["actions"]), "Lost original task")
    for name, actions in sorted(note["actions"].items()):
      task = tier / "tasks" / name
      spec = load(task / "tests/contract.json")
      cert = load(task / "tests/certificate.json")
      plan = load(task / "solution/design.json")["plan"]
      observation_record, prompt = observation.view(
        load(task / "environment/public/record.json"), (task / "instruction.md").read_text(), name
      )
      check(prompt.endswith(delivery.CONTRACT), "Unrecognized action contract")
      check(
        observation_record["kind"] == spec["recipe"]["family"]
        and all(observation_record[k] == spec["recipe"][k] for k in ["study", "observed"]),
        "Wrong public view",
      )
      pairs = neighbors.choose(spec, cert, plan)
      witness = pairs["reference"]["result"]
      check(all(witness[x] == actions["oracle"][x] for x in ("decision", "merit", "value")), "Witness not bound")
      yield (
        key + "/" + name,
        dict(
          partition=part,
          group=key,
          task=name,
          observation=fingerprint([observation_record, prompt]),
          record=observation_record,
          instruction=prompt,
          profile=spec,
          certificate=cert,
          pairs=pairs,
        ),
      )


def packet(protocol, question, budget):
  return dict(
    model=MODEL,
    messages=[dict(role="system", content=protocol), dict(role="user", content=question)],
    temperature=0,
    max_tokens=budget,
    chat_template_kwargs={"enable_thinking": False},
    stream=False,
  )


def questions(item):
  record = encode(item["record"])
  spec = item["instruction"]
  winner = item["pairs"]["reference"]
  target = encode(dict(design=dict(plan=winner["plan"])))
  yield "copy", "verbatim", 0, packet(local.PROTOCOL, "\n".join([spec, record, TRANSCRIBE, target]), 3072)
  for kind, alternative in item["pairs"].items():
    if kind == "reference":
      continue
    for position in (0, 1):
      sequence = [winner, alternative][:: 1 - position * 2]
      check(sheets.rank(*[x["result"] for x in sequence]) == position, "Swapped answers")
      body = [spec.removesuffix(delivery.CONTRACT), record]
      for letter, data in zip("AB", sequence, strict=True):
        body.append(letter + " " + encode(dict(plan=data["plan"])))
      for mode in ("raw", "calculation"):
        if mode == "calculation":
          for letter, data in zip("AB", sequence, strict=True):
            body.append(letter + " calculations " + encode(data["result"]["sheet"]["figures"]))
        text = "\n".join([*body, "Reply with just A or B."])
        check(
          not any(
            x in text
            for x in [item["task"], "sha256:", "at_bound", '"status"', '"decision"', '"certificate"', '"verified"']
          ),
          "Private data",
        )
        yield kind, mode, position, packet(READ, text, 16)


def build(base):
  tasks = dict(source(base))
  requests = {}
  manifest = {}
  for case, row in tasks.items():
    for kind, mode, pos, data in questions(row):
      raw = encode(data).encode()
      key = digest(raw)
      if key in requests:
        prior = manifest[key]
        check(
          raw == requests[key]
          and tasks[prior["problem"]]["observation"] == row["observation"]
          and (prior["kind"], prior["mode"], prior["target"]) == (kind, mode, pos),
          "Unexplained request collision",
        )
        prior["same_request"].append(case)
        continue
      requests[key] = raw
      manifest[key] = dict(problem=case, kind=kind, mode=mode, target=pos, same_request=[])
  paths = [
    Path(p.__file__).resolve()
    for p in [sheets, neighbors, observation, local, delivery, harbor_pack, *sheets.DRIVERS.values()]
  ]
  paths.extend([Path(p.kernel.__file__) for p in sheets.DRIVERS.values()])
  paths.extend([Path(p.proof.__file__) for p in sheets.DRIVERS.values()])
  paths.extend([HERE / "protocol.md", Path(__file__), FACTORY / "time_series/uv.lock"])
  order = sorted(requests, key=lambda x: (tasks[manifest[x]["problem"]]["partition"], x))
  check(
    len(tasks) == 145
    and len(order) == len(requests) == 1287
    and sum(1 + len(z["same_request"]) for z in manifest.values()) == 1305,
    "Source population changed",
  )
  return (
    dict(
      format="texsys.transfer.interpretation/1",
      sources=SOURCES,
      model=MODEL,
      implementation={p.relative_to(ROOT).as_posix(): file_sha(p) for p in paths},
      observations={k: v["observation"] for k, v in tasks.items()},
      unique=len({v["observation"] for v in tasks.values()}),
      tasks={k: fingerprint(v) for k, v in tasks.items()},
      order=order,
      entries=manifest,
    ),
    tasks,
    requests,
  )


def save_once(path, item):
  path.parent.mkdir(exist_ok=True, parents=True)
  raw = (encode(item) + "\n").encode()
  if path.exists():
    check(not path.is_symlink() and path.read_bytes() == raw, "Cannot overwrite an existing result")
    return
  tmp = path.with_suffix(".writing")
  with tmp.open("xb") as f:
    f.write(raw)
  tmp.rename(path)


def prepare(home, pin):
  if pin:
    check(file_sha(home / "method.json") == pin, "Different measurement")
  manifest, tasks, requests = build(home.parent)
  if pin:
    check(load(home / "method.json") == manifest, "Source, request or evaluator changed")
  else:
    save_once(home / "method.json", manifest)
  return manifest, tasks, requests


def complete(raw):
  req = urllib.request.Request(local.URL, data=raw, headers={"Content-Type": "application/json"})
  opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
  start = perf_counter()
  with opener.open(req, timeout=300) as response:
    data = loads(response.read(1024 * 1024).decode())
  ms = round(1000 * (perf_counter() - start), 2)
  choice = data["choices"][0]
  target = choice["message"].get("content") or ""
  return dict(
    model=data["model"],
    content=target,
    finish=choice.get("finish_reason"),
    request=digest(raw),
    response=digest(target.encode()),
    latency_ms=ms,
    usage={k: data["usage"][k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")},
  )


def verify(data, key, budget):
  check(
    set(data) == {"model", "content", "finish", "request", "response", "latency_ms", "usage"}
    and key == data["request"]
    and digest(data["content"].encode()) == data["response"]
    and data["model"] == MODEL
    and data["finish"] in ("length", "stop"),
    "Unbound inference result",
  )
  usage = data["usage"]
  check(
    all(type(x) is int and x >= 0 for x in usage.values())
    and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
    and usage["completion_tokens"] <= budget
    and 0 < data["latency_ms"] <= 360000,
    "Invalid budget",
  )


def response(home, key):
  return home / "outputs" / (key.removeprefix("sha256:") + ".json")


def run(home, pin, partition):
  method, _, requests = prepare(home, pin)
  part = [k for k in method["order"] if SOURCES[method["entries"][k]["problem"].split("/")[0]][2] == partition]
  ledger = {}
  for j, key in enumerate(part, 1):
    path = response(home, key)
    if not path.exists():
      save_once(path, complete(requests[key]))
    verify(load(path), key, loads(requests[key].decode())["max_tokens"])
    ledger[key] = file_sha(path)
    if j % 10 == 0 or j == 1:
      print(partition, j, len(part), flush=True)
  save_once(home / (partition + "-run.json"), dict(method=pin, partition=partition, results=ledger))


if __name__ == "__main__":
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  ap.add_argument("action", choices=["register", "dev", "transfer"])
  ap.add_argument("--pin")
  cli = ap.parse_args()
  home = cli.home.resolve()
  if cli.action == "register":
    receipt, _, _ = prepare(home, None)
    print(len(receipt["observations"]), receipt["unique"], len(receipt["entries"]), file_sha(home / "method.json"))
  else:
    check(cli.pin, "No receipt")
    run(home, cli.pin, cli.action)
