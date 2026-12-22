"""Run each content-distinct PCB in a separately confined KiCad process. Only observation receipts can be cached."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import baseline  # noqa:E402
from register_links import digest, check, sign, read, file_sha, encode, FACTORY  # noqa:E402

PREVIOUS = "sha256:186c8cd6fdeb6ea500d1696e4de754d7efa8f14757cc7f06bb63a9615de8a585"
IMAGE = "a631b980993976a4247ab0c76b973811a497353f969aecbc0a40fb5460cd1aa5"
BRIDGE = FACTORY / "linkage/board_profile.py"
VERSION = "9.0.2+dfsg-1"
LIMIT = 64 * 1024**2


def closure():
  cmd = ["podman", "image", "inspect", "--format", "{{.Id}}", IMAGE]
  info = subprocess.run(cmd, text=True, capture_output=True, timeout=20, check=True)
  check(info.stdout.strip().removeprefix("sha256:") == IMAGE, "Changed KiCad environment")
  return dict(image=IMAGE, kicad=VERSION, program=file_sha(Path(__file__)), adapter=file_sha(BRIDGE), previous=PREVIOUS)


def listing(home, pool, phase):
  by_content = {}
  paths = {}
  for uid, r in sorted(pool["entries"].items()):
    if r["phase"] != phase or r["kind"] != "projects":
      continue
    for f, v in r["files"].items():
      if not f.endswith(".kicad_pcb"):
        continue
      src = home / "originals" / r["batch"] / uid / f
      check(not src.is_symlink() and src.is_file() and file_sha(src) == v["sha"], "Substituted input")
      by_content.setdefault(v["sha"], src)
      paths.setdefault(uid, {})[f] = v["sha"]
  return paths, by_content


def cmd(src, tmp):
  args = [
    "podman",
    "run",
    "--rm",
    "--pull=never",
    "--network",
    "none",
    "--read-only",
    "--cap-drop=all",
    "--security-opt=no-new-privileges",
    "--memory",
    "2300m",
    "--pids-limit",
    "96",
    "--cpus",
    "1.5",
    "--ulimit",
    "core=0:0",
    "--ulimit",
    "fsize=100663296:100663296",
    "--timeout",
    "85",
    "--tmpfs",
    "/tmp:rw,nosuid,nodev,size=512m",
    "-v",
    f"{BRIDGE}:/input/profile.py:ro",
    "-v",
    f"{src}:/source/item.kicad_pcb:ro",
    "-v",
    f"{tmp}:/work",
    "-e",
    "HOME=/tmp",
    "-e",
    "PYTHONHASHSEED=0",
    IMAGE,
    "uv",
    "run",
    "--offline",
    "--python",
    "/opt/kicad/bin/python",
    "--no-project",
    "python",
    "-B",
    "/input/profile.py",
  ]
  return args


def observation(folder, key, core):
  receipt = read(folder / "observed.json")
  check(receipt["source"] == key and receipt["engine"] == core, "Stale observation")
  data = folder / "profile.json"
  check(not data.is_symlink() and file_sha(data) == receipt["record"], "Changed observations")
  item = read(data)
  check(item["source"] == key and item["status"] in ("pass", "error", "indeterminate"), "Bad observation")
  if item["status"] == "pass":
    projected = folder / "edges.dxf"
    check(
      not projected.is_symlink() and file_sha(projected) == item["projected"] and item["system"] == VERSION,
      "Altered projection",
    )
  return item


def measure(base, key, source, core):
  dest = base / key[7:]
  t = monotonic()
  if dest.exists():
    stamp = read(dest / "observed.json")
    observation(dest, key, core)
    return stamp, True
  with TemporaryDirectory(dir=base) as root:
    root = Path(root)
    tmp = root / "out"
    tmp.mkdir()
    f = tmp / "profile.json"
    if source.stat().st_size > LIMIT:
      sign(f, dict(source=key, status="indeterminate", reason="file_limit"))
    else:
      with (tmp / "native.log").open("xb") as log:
        state = subprocess.run(cmd(source, tmp), stdout=log, stderr=subprocess.STDOUT, timeout=125)
      if state.returncode == 125:
        raise RuntimeError("Podman run failed")
      if state.returncode:
        if f.exists():
          f.rename(tmp / "partial.json")
        sign(f, dict(source=key, status="error", reason="native_worker", exit=state.returncode))
    check(f.is_file() and not f.is_symlink() and f.stat().st_size < 12 * 1024**2, "Missing observation")
    v = read(f)
    stamp = dict(
      source=key,
      engine=core,
      record=file_sha(f),
      status=v["status"],
      reason=v.get("reason"),
      ms=round((monotonic() - t) * 1000, 3),
    )
    sign(tmp / "observed.json", stamp)
    observation(tmp, key, core)
    check(file_sha(source) == key, "Input changed during extraction")
    tmp.rename(dest)
    return stamp, False


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["dev", "first", "second"])
  p.add_argument("dest", type=Path)
  p.add_argument("--take", type=int)
  p.add_argument("--freeze")
  p.add_argument("--workers", type=int, choices=range(1, 6), default=3)
  a = p.parse_args()
  home = a.home.resolve()
  dest = a.dest.resolve()
  tool = closure()
  pin = digest(encode(tool))
  check((a.phase == "dev" and not a.freeze) or (not a.take and pin == a.freeze), "Frozen reader required")
  pool, _ = baseline.confirmed(home, PREVIOUS, a.phase)
  paths, content = listing(home, pool, a.phase)
  base = dest / a.phase
  base.mkdir(parents=True, exist_ok=True)
  sequence = sorted(content)[: a.take]
  print(a.phase, pin, len(paths), sum(map(len, paths.values())), len(content), len(sequence), flush=True)
  t = monotonic()
  rows = {}

  def one(k):
    card, cached = measure(base, k, content[k], pin)
    if not cached:
      print(k[7:20], card["status"], card["reason"] or "-", round(card["ms"]), flush=True)
    return card

  with ThreadPoolExecutor(a.workers) as pool:
    for r in pool.map(one, sequence):
      rows[r["source"]] = r
  check(closure() == tool, "Tool changed")
  if a.take:
    return
  report = dict(
    format="texsys.mechanical.profile/1",
    engine=pin,
    tool=tool,
    phase=a.phase,
    paths=paths,
    records=rows,
    status=dict(Counter(x["reason"] or x["status"] for x in rows.values())),
  )
  print(report["status"], sign(dest / (a.phase + ".json"), report), round(monotonic() - t, 3), flush=True)


if __name__ == "__main__":
  main()
