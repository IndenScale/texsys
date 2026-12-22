"""Recover the name denominator for all groups, including those that did not issue a task."""

from collections import defaultdict
from pathlib import Path
from argparse import ArgumentParser
import subprocess
import sys
from unicodedata import normalize

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publication as shipping  # noqa:E402
from publication import a  # noqa:E402

triage = a.engine.triage
inventory = a.inventory
DOCS = Path(__file__).resolve().parents[1] / "evidence"


def model(value):
  if value and all(triage.reader.labelled(x) for x in value):
    normalized = ["".join(c for c in normalize("NFKC", x).casefold() if c.isalnum()) for x in value]
    if all(normalized):
      return normalized
  return None


def title(path):
  d, _ = triage.reader.baseline.yaml_fields(path.read_text(encoding="utf-8-sig"), ("manufacturer", "model"))
  return [d.get("manufacturer"), d.get("model")]


def wireless(w, inputs):
  archive = w.parent / "corpus/qmk_firmware.tgz"
  cmd = [
    "uv",
    "run",
    "--offline",
    "--locked",
    "--project",
    str(triage.HOME),
    "python",
    "-B",
    "-I",
    str(triage.WORKER),
    str(archive),
  ]
  payload = {a.fingerprint(k)[7:]: [f.read_text(encoding="utf-8-sig") for f in docs] for k, docs in inputs.items()}
  op = subprocess.run(cmd, input=triage.batch.lib.encode(payload), capture_output=True, check=True, timeout=240)
  result = triage.batch.traced.loads(op.stdout.decode())
  a.check(result.keys() == payload.keys(), "Wireless identity mismatch")
  return {k: result[a.fingerprint(k)[7:]].get("model") for k in inputs}


def records(w, pool):
  stock = a.pinned(w.parent / "views21/pool.json", inventory.OLD["views21/pool.json"])
  machines = a.pinned(w.parent / "planes43/population.json", inventory.OLD["planes43/population.json"])["entries"]
  pending = {}
  history = defaultdict(set)
  rows = {}
  qnames = {}
  for name in pool["batches"]:
    inventory.verify(w / "raw" / name, pool, name)
  for k, r in pool["sources"].items():
    kind = r["kind"]
    paths = [w / "raw" / r["batch"] / k / n for n in sorted(r["files"])]
    if kind == "qmk":
      rec = stock["members"]["qmk"][r["identity"]]
      m = a.pinned(w.parent / "views21/catalog/qmk" / (rec["token"] + ".json"), rec["view"])["metadata"]
      value = [m.get("manufacturer"), m.get("keyboard_name")]
      qnames[r["identity"]] = model(value)
    elif kind == "wireless":
      pending[k] = paths
      continue
    elif kind in ("declaration", "module"):
      (one,) = paths
      value = title(one)
    else:
      a.check(kind == "ports", "Different source")
      value = machines[r["identity"]]["identity"][:2]
    rows[k] = model(value)
  for k, name in wireless(w, pending).items():
    rows[k] = model(name)
  a.check(rows.keys() == pool["sources"].keys(), "Incomplete name census")
  previous = {}

  def read(name):
    f = DOCS / name
    previous[name] = a.file_sha(f)
    return a.pinned(f, previous[name])

  strict = read("transfer-37/firmware.json")["configurations"]
  for phase in shipping.PHASES:
    groups = read("transfer-21/indexed-" + phase + "/study.json")["groups"]
    for k, r in groups.items():
      if r.get("task"):
        for file in stock["groups"][k]["firmware"]:
          v = qnames[file]
          if v:
            history["keyboard"].add(tuple(v))
    tiers = read("transfer-37/tiers/" + phase + ".json")["coverage"]["cases"]
    positions = read("transfer-37/release/" + phase + ".json")
    registered = {
      k for k, z in positions["joins"].items() if "key" in z and positions["group"]["entries"][z["key"]].get("task")
    }
    for k, case in tiers.items():
      if case["nominal"] or case["registered"] or k in registered:
        v = model(strict[k]["name"])
        if v:
          history["keyboard"].add(tuple(v))
    ports = read("transfer-43/results/" + phase + ".json")["rows"]
    for k, r in ports.items():
      if not r["task"]:
        continue
      src = machines[k]
      if r["kind"] == "ports":
        name = model(src["identity"][:2])
        if name:
          history["platform"].add(tuple(name))
      else:
        (n,) = src["files"]
        f = w.parent / "planes43/originals" / src["batch"] / k / n
        a.check(a.file_sha(f) == src["files"][n]["sha"], "Unmatched template")
        name = model(title(f))
        if name:
          history["equipment"].add(tuple(name))
  return dict(records=rows, known={k: sorted(v) for k, v in history.items()}, history=previous)


def main(w, ref):
  a.check(a.pinned(w / "register.json", ref) == shipping.register(w), "Wrong previous register")
  pool, _ = a.setup(w, shipping.METHOD)
  data = records(w, pool)
  print("named", sum(bool(v) for v in data["records"].values()), {k: len(v) for k, v in data["known"].items()})
  print(a.dump(w / "entities.json", dict(**data, code=a.file_sha(Path(__file__)), register=ref)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("register")
  args = p.parse_args()
  main(args.root.resolve(), args.register)
