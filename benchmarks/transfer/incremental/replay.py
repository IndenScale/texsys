"""Black-box replay of each final snapshot through the released CLI and the original evaluator."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import runpy
from types import SimpleNamespace
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
test = SimpleNamespace(**runpy.run_path(str(HERE / "measure.py")))
ref = test.ref
check, load, file_sha, fingerprint = ref.check, ref.load, ref.file_sha, ref.fingerprint

METHOD = "sha256:0d6a8d121810aca85f17999e82e33770e63d25115f6aa40cc8173f02b2c32437"
CLI = ref.ENGINE / "release.py"


def process(cmd, *args, rc):
  proc = subprocess.run([sys.executable, "-I", "-B", str(CLI), *cmd, *args], capture_output=True, timeout=180)
  if proc.returncode != rc or not proc.stdout:
    raise ValueError((args[0], rc, proc.returncode, proc.stderr[-300:], proc.stdout[-300:]))
  return json.loads(proc.stdout)


def refused(action):
  try:
    action()
  except ValueError as exc:
    return str(exc).splitlines()[0][:128]
  raise AssertionError("corrupted release was accepted")


def exercise(home, key, folder, archives):
  kind, phase = key.split("-")
  registry = home.parent / {"fixture": "views21", "meter": "channels22", "cable": "racks23"}[kind]
  gov, places, _, _ = ref.seal(home, key, test.PANELS)
  raw = ref.setup(folder, places, [])
  summary = home / "cost" / (key + ".json")
  d = load(summary)
  pinned = d["measurements"][-1]["revised"]
  archive = archives / (key + ".zip") if archives else home / "delivery" / key / "archive.zip"
  pin = pinned["archive"]
  check(
    d["stamp"] == METHOD
    and d["panels"] == test.PANELS
    and d["original"] == test.preserved(home, key)
    and d["cold"] == pinned["receipt"] == load(home / "old" / (key + ".json"))["cold"]["receipt"]
    and file_sha(archive) == pin,
    "Unbound artifact",
  )
  cmd = [kind, registry, raw, archive] + (["--stage", phase] if kind == "cable" else [])
  rc = 0 if pinned["classes"] else 3
  info = process(cmd, "verify", pin, rc=rc)
  out = folder / "out"
  full = process(cmd, "export", pin, out, rc=rc)
  check(
    info == full
    and full["content"] == d["cold"]
    and all(full[k] == pinned[k] for k in ("tasks", "classes"))
    and full["decisions"] == pinned["counts"],
    "Different decision",
  )
  gov.verify(raw, out, full["content"])
  scripts = out / "batch/release/harbor/primary/tasks"
  tasks = sorted(p.name for p in scripts.glob("*") if p.is_dir())
  check(len(tasks) == full["classes"], "Published classes differ")
  rows = {}
  rejected = {}
  if tasks:
    name = tasks[0]
    controls = [
      ("reference", scripts / name / "solution/design.json", 0),
      ("self_report", folder / "forged.json", 1),
      ("absent", folder / "absent.json", 3),
      ("unreadable", folder / "unreadable.json", 2),
    ]
    controls[1][1].write_text('{"status":"pass","reward":1}')
    controls[3][1].write_text('{"bad"')
    for control, path, exit_code in controls:
      actual = process(cmd, "score", pin, name, path, rc=exit_code)
      original = ref.grouped.score(gov.driver, raw, out, d["cold"], name, path)
      merit = actual["efficiency"]
      check(
        actual == original
        and actual["source_receipt"] == d["cold"]
        and actual["decision"]["product_release"] is False
        and merit["quality_available"] == (control == "reference")
        and merit["rewards"]["reward"] == int(control == "reference"),
        "Wrong score after transport",
      )
      rows[control] = dict(
        task=name, exit_code=exit_code, status=actual["status"], decision=fingerprint(actual), rewards=merit["rewards"]
      )
    script = scripts / name / "tests/test.sh"
    bits = script.stat().st_mode & 0o777
    check(bits & 0o111, "Missing execute bit")
    script.chmod(bits & ~0o111)
    rejected["mode"] = refused(lambda: gov.verify(raw, out, d["cold"]))
    script.chmod(bits)
    gov.verify(raw, out, d["cold"])
  item = next(p for p in sorted(raw.rglob("*")) if p.is_file())
  data = item.read_bytes()
  item.write_bytes(data + b" ")
  rejected["drift"] = refused(lambda: test.delta.verify(gov, raw, archive, pin))
  item.write_bytes(data)
  item.unlink()
  rejected["deleted"] = refused(lambda: test.delta.verify(gov, raw, archive, pin))
  item.write_bytes(data)
  other = folder / "changed.zip"
  other.write_bytes(archive.read_bytes()[:-4])
  rejected["truncated"] = refused(lambda: test.delta.verify(gov, raw, other, pin))
  gov.verify(raw, out, d["cold"])
  check(file_sha(archive) == pin, "Archive changed")
  return dict(archive=pin, measurement=file_sha(summary), exit_code=rc, exported=full, probes=rows, rejected=rejected)


def replay(home, archives=None):
  test.validate(home, METHOD)
  proof = {}
  for key in ref.PINS:
    with TemporaryDirectory(dir=home) as tmp:
      proof[key] = exercise(home, key, Path(tmp), archives)
      print(key, proof[key]["exported"]["classes"], proof[key]["rejected"], flush=True)
  test.validate(home, METHOD)
  record = dict(format="texsys.cost.replay/1", method=METHOD, entry=file_sha(HERE / "replay.py"), panels=proof)
  print(ref.save(home / "replay.json", record))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("--archives", type=Path)
  a = parser.parse_args()
  replay(a.home.resolve(), a.archives.resolve() if a.archives else None)
