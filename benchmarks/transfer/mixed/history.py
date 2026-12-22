"""A wider exposure audit across earlier executable releases, separate from the precommitted comparison."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study as st  # noqa:E402
from offline import REG, SOURCES  # noqa:E402

REFERENCE = {
  "packets2": "sha256:49623ce7afd4755b296a55bd0dd557f2e5ae01f7382b1997ebe3bdfa87b01c2a",
  "intake7/dev-03": st.BASE["dev-03"],
  "intake7/trial-1": st.BASE["trial-1"],
  "intake7/frozen/declarations": "sha256:2d92cae7b06dfb29f7b6179cffa78251f23e115e881340b9f5aa0435f4f3e09d",
  "intake7/frozen/documents": "sha256:325aef07784d5225dae0930e63434cd0b1d5ae55bbea6865497cd83f2cc81e87",
  "intake7/frozen/native": "sha256:79a8fbab79c1074a241fcefb64da372940058ffcdc5b013ecafe9366d790ed55",
  "intake7/frozen/paired": "sha256:440e5dee5a19e8c290c2a8aa906bb05e265b5ecac127ae82c93963b155811b56",
  "intake7/frozen/standalone": "sha256:e34a29b1847eb73669a6b0abc13e276aed7c359090469f911cf345bfc1be6dbd",
  "physical8/dev-01": "sha256:f45346b95f7ee81f21ca06153fbb5b660f08aa40d6420eb26cb8ce85d977dbca",
  "physical8/first": "sha256:ab1e686ac9af5c9f2214fd03493bd67da3c61865e195263945938516f8aeebfc",
  "physical8/named-dev": "sha256:f66cd37dead8b91c5a5818fe33c90ff501eec774b800eeefcc20419dcdcdc87f",
  "physical8/named-reserve": "sha256:6a627ea0a6a52ac1e7a9b5d84bcbb37b9eaa958a59212e330f339ac7872f4058",
  "public9/merit-dev": "sha256:a785b2f580eb512eceff15601cab7f5eb4dcd1198a79d7f16e5f2d9ba770bda4",
  "public9/merit-reserve": "sha256:2c5289c5348079e9eb18e2d78b3feefaa6df8035fdfefc11fe7f3a3247b1acc4",
  "mixed18/r1": SOURCES["r1"][1],
}


def early(root, known):
  index = root / "catalog.json"
  st.check(st.file_sha(index) == REFERENCE["packets2"], "Unbound document collection")
  d = st.read(index)
  signatures = {}
  for key, v in d["tasks"].items():
    doc = root / "tasks" / (key + ".zip")
    st.check(st.file_sha(doc) == v["archive"], "Missing package")
    with zipfile.ZipFile(doc) as stream:
      profile = json.loads(stream.read("contract.json"))
    st.check(profile["digest"] == v["contract"], "Changed contract")
    value = st.aggregate.signature(profile["recipe"])
    signatures[key] = value
  st.check(
    len(set(signatures.values())) == 561
    and all(signatures[k] == signatures[v["equivalent"]] for k, v in d["tasks"].items()),
    "Equivalence drift",
  )
  known.update(v["seal"] for v in d["subjects"].values() if v.get("seal"))
  return signatures


def past(root):
  ledger = defaultdict(dict)
  known = set()
  totals = {}
  for name, pin in REFERENCE.items():
    folder = root / name
    keys = {}
    if name == "packets2":
      keys = early(folder, known)
    elif name == "mixed18/r1":
      st.check(st.file_sha(root / "mixed18/r1-report.json") == pin, "Pilot changed")
      info = st.read(root / "mixed18/r1-report.json")
      keys = {k: v["form"] for k, v in info["tasks"].items()}
      known.update(
        f
        for v in st.read(root / "mixed18/panel/pool.json")["records"].values()
        if v["split"] == "dev"
        for f in v["members"]
      )
    else:
      src = folder / "release"
      st.check(
        st.read(folder / "receipt.json")["content"] == pin == st.lib.dossier.pipeline.identity(src),
        "Release changed " + name,
      )
      if name.startswith("intake7/"):
        for k, v in st.read(src / "tasks.json")["items"].items():
          profile = st.read(src / "compiled" / k / "contract.json")
          st.check(profile["digest"] == v["contract"], "Intake contract lost")
          keys[k] = st.aggregate.signature(profile["recipe"])
        known.update(v["seal"] for v in st.read(src / "inputs.json")["entries"].values())
      elif name.startswith("physical8/"):
        for k, v in st.read(src / "catalog.json")["tasks"].items():
          profile = st.read(src / "parts" / v["scope"] / "jobs" / (k + ".json"))[1]
          st.check(profile["digest"] == v["contract"], "Inventory contract lost")
          keys[k] = st.aggregate.signature(profile["recipe"])
      elif name.startswith("public9/"):
        for k, v in st.read(src / "report.json")["tasks"].items():
          keys[k] = st.aggregate.decision("notice", v, st.read(src / "parts" / v["entry"] / (k + ".json"))["job"][1])
      else:
        raise ValueError(name)
    totals[name] = dict(
      receipt=pin, contracts=len(keys), classes=len(set(keys.values())), extra=len(set(keys.values()) - ledger.keys())
    )
    for k, v in keys.items():
      ledger[v].setdefault(name, k)
  return dict(ledger), known, totals


def compare(home):
  st.require(home, REG)
  ledger, materials, totals = past(home.parent)
  path = home / "first-report.json"
  st.check(st.file_sha(path) == SOURCES["first"][1], "Wrong release")
  issued = st.read(path)
  subjects = st.read(home / "panel/pool.json")["records"]
  forms = {}
  reduced = {}
  by_type = defaultdict(Counter)
  for k, v in issued["tasks"].items():
    sig = v["form"]
    if v["task"] == v["representative"]:
      st.check(sig not in forms, "Unexpected duplicate")
      forms[sig] = dict(
        tag=k,
        package=Path(v["package"]).name,
        family=v["family"],
        registered_seen=v["seen_form"],
        prior=ledger.get(sig, {}),
      )
      by_type[v["family"]]["total"] += 1
      by_type[v["family"]]["new"] += int(sig not in ledger)
    st.check(not v["seen_form"] or sig in ledger, "Lost prior equivalent")
  for k, v in issued["records"].items():
    labels = {issued["tasks"][tag]["form"] for tag in v["tasks"]}
    reduced[k] = dict(
      key=v["key"],
      kind=v["kind"],
      contracts=len(v["tasks"]),
      forms=len(labels),
      fresh=len(labels - ledger.keys()),
      published=v["released"],
      prior_files=[h for h in subjects[k]["members"] if h in materials],
    )
  counts = dict(
    registered=len(forms),
    comparison=len(ledger),
    before=sum(r["registered_seen"] for r in forms.values()),
    seen=len(set(forms) & ledger.keys()),
    fresh=len(set(forms) - ledger.keys()),
    with_new=sum(bool(r["fresh"]) for r in reduced.values()),
    overlap_material=sum(bool(r["prior_files"]) for r in reduced.values()),
  )
  return dict(
    format="texsys.portfolio.history/1",
    original=st.file_sha(path),
    method=st.file_sha(Path(__file__)),
    counts=counts,
    pools=totals,
    by_family={k: dict(v) for k, v in by_type.items()},
    forms=forms,
    groups=reduced,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  a = p.parse_args()
  result = compare(a.home.resolve())
  print(st.save(a.home / "precedents.json", result), result["counts"], result["by_family"])
