"""Exercise the actual public CLI against prior releases and segregated, deliberately stale copies."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[2] / "tools/environment_factory/optimality"
sys.path[:0] = [str(HERE.parent / "mixed"), str(LIB)]
from study import save  # noqa:E402
import overlay as opt  # noqa:E402


def main(home, pin):
  mixed = home.parent / "mixed18"
  raw = mixed / "panel/raw/reserve"
  src = mixed / "first"
  dest = home / "previous-a"
  report, run, rows = opt.original(raw, src, dest, pin)
  names = sorted(report["contracts"])
  key = next(k for k in names if report["contracts"][k]["improved"])
  job = rows["tasks"][key]
  proof = opt.read(dest / "release" / report["contracts"][key]["proof_file"])
  profile, reference = opt.local(run / "work", job)
  answer = dict()
  with TemporaryDirectory(dir=home) as tmp:
    cwd = Path(tmp)
    test_file = cwd / "design.json"

    def run_one(label, material, publication, name, code, reason=""):
      cmd = [
        sys.executable,
        "-B",
        "-I",
        str(LIB / "overlay.py"),
        "score",
        str(material),
        str(src),
        str(publication),
        name,
        str(test_file),
        "--expect",
        pin,
      ]
      call = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
      opt.require(call.returncode == code, f"{label} returned {call.returncode}: {call.stderr[-250:]}")
      if reason:
        opt.require(not call.stdout and reason in call.stderr, "Unexpected rejection " + call.stderr[-250:])
        answer[label] = dict(code=call.returncode, blocked=reason)
      else:
        obj = json.loads(call.stdout)
        hard, merit = opt.attainment.assess(profile, proof, test_file.read_bytes() if test_file.exists() else None)
        opt.require(
          obj["receipt"] == pin
          and obj["source"] == report["source"]
          and obj["status"] == hard["status"]
          and obj["decision"] == hard
          and obj["efficiency"] == merit
          and not obj["product_release"],
          "CLI score diverged",
        )
        answer[label] = dict(
          code=code, decision=hard["digest"], status=hard["status"], merit=merit["digest"], rewards=merit["rewards"]
        )
      print(label, code, flush=True)

    run_one("absent", raw, dest, key, 3)
    for label, candidate, expected in (
      ("malformed", b"<?", 2),
      ("forged", dict(proof["witness"], quality=1), 1),
      ("reference", reference, 0),
      ("optimum", proof["witness"], 0),
      ("repeat", proof["witness"], 0),
    ):
      test_file.write_bytes(candidate if type(candidate) is bytes else opt.attainment.encode(candidate))
      run_one(label, raw, dest, key, expected)
    opt.require(
      answer["repeat"] == answer["optimum"]
      and answer["reference"]["rewards"]["efficiency"] < 1
      and answer["optimum"]["rewards"]["at_bound"] == 1,
      "Frozen candidate replay failed",
    )
    run_one("external", raw, dest, sorted(report["excluded"])[0], 1, "own specialist evaluator")
    snapshot = cwd / "raw"
    shutil.copytree(raw, snapshot)
    subject = snapshot / report["contracts"][key]["physical_group"][0]
    with sorted(subject.iterdir())[0].open("ab") as stream:
      stream.write(b" ")
    run_one("changed_source", snapshot, dest, key, 1, "Change since material intake")
    out = cwd / "overlay"
    shutil.copytree(dest, out)
    (out / "release" / report["contracts"][key]["proof_file"]).write_bytes(b"{}")
    run_one("changed_proof", raw, out, key, 1, "Changed or unbound publication")
  opt.original(raw, src, dest, pin)
  result = dict(
    format="texsys.optimality.exercise/1",
    method=opt.file_digest(Path(__file__)),
    release=pin,
    contract=profile["digest"],
    key=key,
    tests=answer,
  )
  print(save(home / "exercise.json", result))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  main(a.home.resolve(), a.pin)
