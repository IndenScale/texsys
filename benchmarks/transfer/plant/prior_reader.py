"""Project the exact media under anonymous filenames and run the frozen mixed reader across every received PDF."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from inventory import declared, read, file_sha, sign, check, STAGES  # noqa:E402
import incumbent as old  # noqa:E402

ENGINE = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"

INDEX = "sha256:6c0c799e6901ab649be468a185e7ec3d690d054b47e745c3204079d38c5301b6"
ACQUIRED = "sha256:ace150f768c168b41935f8eacb6e4776010b6f9e61f9a7f8f862360d18c080e3"


def files(home, create=False):
  check(
    file_sha(home / "registered.json") == INDEX and file_sha(home / "received.json") == ACQUIRED, "Unregistered cohort"
  )
  spec = declared(home)
  check(read(home / "registered.json") == spec, "Different source choice")
  rx = read(home / "received.json")
  check(rx["origin"] == INDEX and rx["delivery"].keys() == spec["sources"].keys(), "Missing input")
  data = {}
  for uid, t in rx["delivery"].items():
    r = spec["sources"][uid]
    phase = r["phase"]
    check(
      t["id"] == uid
      and t["source"] == INDEX
      and dict(read(home / "media" / (uid + ".json")), canonical=t["canonical"]) == t,
      "Wrong transfer",
    )
    raw = home / "media" / (uid + ".pdf")
    rec = dict(
      phase=phase,
      old=r["old"],
      publication=r["publication"],
      canonical=t["canonical"],
      digest=t["digest"],
      status=t["status"],
    )
    if t["status"] == "acquired":
      canonical = rx["delivery"][t["canonical"]]
      check(
        not raw.is_symlink()
        and t["digest"] == file_sha(raw) == canonical["digest"]
        and canonical["canonical"] == t["canonical"],
        "Original changed",
      )
      # Project even duplicates separately to measure any effects of presentation or directory order.
      loc = home / "originals" / phase / uid / "f000.pdf"
      if create:
        loc.parent.mkdir(parents=True, exist_ok=False)
        with loc.open("xb") as f:
          f.write(raw.read_bytes())
      check(not loc.is_symlink() and file_sha(loc) == t["digest"], "Changed anonymous file")
    else:
      check(not raw.exists() and t["canonical"] is None, "Unissued file")
    data[uid] = rec
  expected = {home / "originals" / r["phase"] / k / "f000.pdf" for k, r in data.items() if r["digest"]}
  check({p for p in (home / "originals").rglob("*") if p.is_file()} == expected, "Undeclared media")
  return data


def summary(meta, rows):
  result = old.report(list(rows.values()))
  result["canonical"] = sum(meta[k]["canonical"] == k for k in rows)

  def by(items):
    return {meta[k]["publication"] for k in items}

  result["series"] = len(by(rows))
  for scope in ["obtained", "observed", "solved", "tasks"]:
    items = [k for k, v in rows.items() if (meta[k]["digest"] if scope == "obtained" else v[scope])]
    result["series_" + scope] = len(by(items))
  result["transfer"] = dict(Counter(meta[k]["status"] for k in rows))
  return result


def run(work):
  check(old.factory.fingerprint(old.factory.freeze()) == ENGINE, "Incumbent changed")
  meta = files(work, True)
  seals = {}
  for phase in STAGES:
    rows = {k: v for k, v in meta.items() if v["phase"] == phase}
    received = [k for k, r in rows.items() if r["digest"]]
    _, res, info = old.shard(work, ENGINE, phase, received)
    for k, r in rows.items():
      if not r["digest"]:
        res[k] = dict(
          admission="indeterminate",
          issues=[r["status"]],
          observed=False,
          verified=False,
          solved=False,
          tasks=[],
          routes=[],
          roles={},
        )
    check(rows.keys() == res.keys(), "Unmeasured group")
    doc = dict(
      phase=phase,
      engine=ENGINE,
      acquisition=ACQUIRED,
      info=info,
      records=res,
      summary=summary(rows, res),
      unseen=summary(rows, {k: v for k, v in res.items() if not rows[k]["old"]}),
    )
    seals[phase] = sign(work / "before" / (phase + ".json"), doc)
    print(phase, len(received), info["status"], round(info["ms"]), flush=True)
  check(meta == files(work) and old.factory.fingerprint(old.factory.freeze()) == ENGINE, "Inputs changed while running")
  receipt = dict(
    format="texsys.plant.baseline/1",
    index=INDEX,
    acquired=ACQUIRED,
    engine=ENGINE,
    program=file_sha(Path(__file__)),
    runtime=file_sha(Path(old.__file__)),
    phases=seals,
  )
  print(sign(work / "before.json", receipt), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  run(p.parse_args().home.resolve())
