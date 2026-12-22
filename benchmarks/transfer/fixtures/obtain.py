"""Inventory publisher metadata, then copy immutable bytes into separate evaluation scopes."""

from __future__ import annotations
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import re
import subprocess
import sys
from time import perf_counter
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
sys.path[:0] = [str(STUDY / "intake")]
from panel import tracked, file_sha, write, digest  # noqa: E402

REPO = "Keychron/Keychron-Keyboards-Hardware-Design"
COMMIT = "b6a1bf611e13adbad09f2700a696fadc2e34075b"
BASE = "http://www.keychron.co:34568/keychron-github-assets/Keychron-Keyboards-Hardware-Design/"
PATTERN = re.compile(re.escape(BASE) + r"[-A-Za-z0-9_.,()&+/%~]+?\.dxf\b", re.I)
FAMILY = re.compile(r"^[A-Za-z]+\d+")
DEV = {"Q1", "Q2", "Q3", "V1", "V2", "V3", "L1", "L3", "C1"}
MAXIMUM = 64 * 1024**2


def pick(rel):
  return rel == "LICENSE" or re.fullmatch(r"[^/]+-Series/[^/]+/README\.md", rel, re.I)


def index(work):
  root = work / "source"
  paths = tracked(root, REPO, COMMIT, pick)
  registered = {}
  source_count = 0
  for rel, oid in sorted(paths.items()):
    if rel == "LICENSE":
      continue
    source_count += 1
    raw = (root / rel).read_text("utf-8")
    links = sorted(set(PATTERN.findall(raw)))
    expected = [s for s in raw.splitlines() if re.search(r"https?://\S*?\.dxf\b", s, re.I)]
    if len(expected) != len(links):
      raise ValueError(f"Ambiguous set of links: {rel}")
    wanted = [s for s in links if "plate" in unquote(s.rsplit("/", 1)[1]).lower()]
    if not wanted:
      continue
    model = Path(rel).parent.name
    match = FAMILY.match(model)
    if not match or any(".." in unquote(s).split("/") for s in wanted):
      raise ValueError("Unexpected metadata structure")
    fam = match[0].upper()
    layout = re.search(r"(?im)^\|\s*(?:Layout|Form Factor)\s*\|\s*([^|\n]+)\|", raw)
    registered[f"D{len(registered) + 1:03d}"] = dict(
      issuer=rel,
      git=oid,
      layout=layout[1].strip() if layout else None,
      product=model,
      family=fam,
      split="dev" if fam in DEV else "reserve",
      links=wanted,
    )
  release = dict(
    format="texsys.plate.sources/1",
    repository=REPO,
    revision=COMMIT,
    license=paths["LICENSE"],
    program=file_sha(Path(__file__)),
    protocol=file_sha(HERE / "protocol.md"),
    library=file_sha(STUDY / "intake/panel.py"),
    source_count=source_count,
    records=registered,
  )
  write(work / "pool.json", release)
  print("source_count", source_count, file_sha(work / "pool.json"))
  for partition in ("dev", "reserve"):
    chosen = [u for u in registered.values() if u["split"] == partition]
    print(partition, len(chosen), len({u["family"] for u in chosen}), sum(len(u["links"]) for u in chosen))


def transfer(line):
  home, product, url = line
  start = perf_counter()
  # A source hash names this file for the acquisition stage only. Parsers never receive product labels.
  target = home / product / (digest(url.encode())[7:] + ".data")
  target.parent.mkdir(parents=True, exist_ok=True)
  common = dict(product=product, url=url, file=target.name)
  path = target.with_suffix(".download")
  if path.exists() or target.exists():
    raise ValueError("Use a new campaign directory")
  call = subprocess.run(
    [
      "curl",
      "-q",
      "--proto",
      "=http",
      "--silent",
      "--show-error",
      "--fail",
      "--retry",
      "2",
      "--connect-timeout",
      "10",
      "--max-time",
      "75",
      "--max-filesize",
      str(MAXIMUM),
      "--output",
      str(path),
      "--write-out",
      "%{response_code}",
      "--",
      url,
    ],
    capture_output=True,
    timeout=270,
    check=False,
  )
  status = int(call.stdout.decode() or 0)
  if call.returncode == 0 and status == 200 and path.exists() and 0 < path.stat().st_size <= MAXIMUM:
    path.rename(target)
    common.update(status="received", digest=file_sha(target), size=target.stat().st_size)
  else:
    path.unlink(missing_ok=True)
    common.update(status="unavailable")
  return dict(common, code=status, curl=call.returncode, ms=round((perf_counter() - start) * 1e3, 3))


def get(work, target, pin):
  if target.exists() or file_sha(work / "pool.json") != pin:
    raise ValueError("New directory and pinned pool required")
  m = json.loads((work / "pool.json").read_bytes())
  if (m["program"], m["protocol"], m["revision"]) != (file_sha(Path(__file__)), file_sha(HERE / "protocol.md"), COMMIT):
    raise ValueError("Protocol differs")
  start = perf_counter()
  lines = [(target / r["split"], i, url) for i, r in m["records"].items() for url in r["links"]]
  if not all(PATTERN.fullmatch(url) for _, _, url in lines):
    raise ValueError("Invalid URL")
  with ThreadPoolExecutor(max_workers=2) as ex:
    result = list(ex.map(transfer, lines))
  write(target / "receipt.json", dict(source=pin, records=result, elapsed_ms=(perf_counter() - start) * 1e3))
  print(Counter(v["status"] for v in result), file_sha(target / "receipt.json"))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--to", type=Path)
  p.add_argument("--pin")
  a = p.parse_args()
  if a.to:
    get(a.work, a.to, a.pin)
  else:
    index(a.work)
