"""Select a public static guide population, then retrieve bytes in one rate-limited, resumable pass."""

from argparse import ArgumentParser
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time
import fcntl
import json
import re
import subprocess

from defusedxml.ElementTree import parse

HERE = Path(__file__).resolve().parent
PREFIX = "https://lenovopress.lenovo.com/"
INDEX = "sha256:4e982274f5b6808a0224f9e27f93d18129acd0e8ccf30dd4a73db0a21cecc856"
ROBOTS = "sha256:6c2bcfae97866e8f7bea99fe2923fae655d2c7dfb64d7ce071e08652d2f95e96"
EXAMPLE = "sha256:eb90b0121e0d45722b0c81b029924111eceb562e6561fe9fb6e88457bd86d355"
SEEN = set(
  "lp2540 lp0769 lp1282 lp1601 lp2485 lp1552 lp2152 lp1417 lp1652 lp1586 lp1288 lp2145 lp1437 lp1021 lp0038 lp0039 lp2127 lp1605 lp2494 lp2231 lp2286 lp2527".split()
)
TOPICS = r"-(?:adapters?|hbas?|pcie|raid|ssds?|gpus?|accelerators?|transceivers?|nvme|infiniband|ethernet|pdus?|memory|dimms?|sfp|nics?)(?:-|$)"
PHASES = ("dev", "first", "second", "reverse")
DELAY = 61
LIMIT = 12 * 1024**2


def check(condition, why):
  if not condition:
    raise ValueError(why)


def digest(b):
  return "sha256:" + sha256(b).hexdigest()


def pin(p):
  check(p.is_file() and not p.is_symlink(), "Expected a regular file")
  return digest(p.read_bytes())


def json_bytes(doc):
  return (
    json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
  )


def emit(dest, doc):
  dest.parent.mkdir(exist_ok=True, parents=True)
  raw = json_bytes(doc)
  if dest.exists():
    check(pin(dest) == digest(raw), "Would overwrite previous measurement: " + dest.name)
  else:
    with dest.open("xb") as f:
      f.write(raw)
  return digest(raw)


def load(p):
  return json.loads(p.read_bytes())


def cohort(path):
  if path.endswith("-server"):
    return "reverse"
  if not re.search(TOPICS, path):
    return None
  if path.split("-")[0] in SEEN:
    return "dev"
  if re.search(r"-(?:gpus?|accelerators?|memory|dimms?)(?:-|$)", path):
    return "first"
  if re.search(r"-(?:ssds?|nvme)(?:-|$)", path):
    return "second"
  return "dev"


def enroll(w):
  p = w / "sitemap.xml"
  check(pin(p) == INDEX and pin(w / "robots.txt") == ROBOTS, "Unregistered index or changed source instructions")
  rows = {}
  for entry in parse(p).getroot():
    url = entry.findtext("{*}loc", "")
    if not url.startswith(PREFIX):
      continue
    path = url[len(PREFIX) :]
    if not re.fullmatch(r"lp\d+-[a-z0-9-]+", path):
      continue
    phase = cohort(path)
    if not phase:
      continue
    key = path.split("-")[0]
    check(key not in rows, "Repeated guide id")
    rows[key] = dict(url=url, modified=entry.findtext("{*}lastmod"), seen=key in SEEN, phase=phase)
  check(len(rows) == 443 and "lp1417" in rows, "Incomplete registration")
  order = sorted(
    rows, key=lambda k: (PHASES.index(rows[k]["phase"]), k != "lp1417", not rows[k]["seen"], digest(k.encode()))
  )
  report = dict(
    format="texsys.guide.origins/1",
    robots=ROBOTS,
    source=INDEX,
    code=pin(Path(__file__)),
    protocol=pin(HERE / "protocol.md"),
    delay=DELAY,
    subjects=rows,
    order=order,
    phases=dict(Counter(x["phase"] for x in rows.values())),
  )
  return report


def fetch(url, path):
  cmd = [
    "curl",
    "-q",
    "--silent",
    "--show-error",
    "--globoff",
    "--proto",
    "=https",
    "--connect-timeout",
    "15",
    "--max-time",
    "55",
    "--max-filesize",
    str(LIMIT),
    "--output",
    str(path),
    "--write-out",
    "%{response_code} %{content_type}",
    "--url",
    url,
  ]
  r = subprocess.run(cmd, cwd=path.parent, capture_output=True, timeout=72)
  code, _, mime = r.stdout.decode("ascii", "replace").partition(" ")
  status = "acquired"
  if r.returncode:
    status = "size_limit" if r.returncode == 63 else "transport"
  elif code != "200":
    status = "http_" + code
  elif not mime.lower().startswith("text/html") or not path.is_file() or not 0 < path.stat().st_size <= LIMIT:
    status = "unexpected_content"
  return status, dict(code=code, mime=mime[:116], exit=r.returncode)


def verified(w, k, item, registry):
  receipt = w / "receipts" / (k + ".json")
  doc = load(receipt)
  path = w / "raw" / k / "document"
  check(doc["registry"] == registry and doc["subject"] == item and doc["guide"] == k, "Wrong registration")
  if doc["status"] == "acquired":
    check(pin(path) == doc["sha"] and path.stat().st_size == doc["bytes"], "Changed guide")
  else:
    check(doc["sha"] is None and doc["bytes"] == 0 and not path.exists(), "Unregistered guide")
  return doc


def throttle(w):
  stamp = w / "last-start"
  if stamp.exists():
    gap = float(stamp.read_text()) + DELAY - time()
    if gap > 0:
      sleep(gap)
  stamp.write_text(str(time()))


def execute(w, roster, registry):
  seen = {}
  counts = Counter()
  for i, k in enumerate(roster["order"], 1):
    item = roster["subjects"][k]
    receipt = w / "receipts" / (k + ".json")
    target = w / "raw" / k / "document"
    if not receipt.exists():
      check(not target.exists(), "Orphan acquisition")
      with TemporaryDirectory(dir=w) as d:
        artifact = Path(d) / "page"
        cached = k == "lp1417"
        if not cached:
          throttle(w)
        start = monotonic()
        utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        if cached:
          original = w / "pilot.html"
          check(pin(original) == EXAMPLE, "Unrecognized discovery copy")
          artifact.write_bytes(original.read_bytes())
          status, transfer = "acquired", None
        else:
          status, transfer = fetch(item["url"], artifact)
        size = 0
        stamp = None
        if status == "acquired":
          size = artifact.stat().st_size
          stamp = pin(artifact)
          target.parent.mkdir(exist_ok=True, parents=True)
          artifact.rename(target)
        doc = dict(
          registry=registry,
          subject=item,
          guide=k,
          utc=utc,
          cached=cached,
          transfer=transfer,
          status=status,
          bytes=size,
          sha=stamp,
          seconds=None if cached else round(monotonic() - start, 5),
        )
        emit(receipt, doc)
    stored = verified(w, k, item, registry)
    seen[k] = pin(receipt)
    counts[stored["status"]] += 1
    print(i, item["phase"], k, stored["status"], stored["bytes"], flush=True)
    if stored["status"] == "http_429" and i == len(list((w / "receipts").glob("*.json"))):
      (w / "last-start").write_text(str(time() + 540))
    if i == 20 or i == len(roster["order"]) or item["phase"] != roster["subjects"][roster["order"][i]]["phase"]:
      checkpoint = "pilot" if i == 20 else item["phase"]
      print(
        "seal",
        checkpoint,
        emit(w / (checkpoint + ".json"), dict(registry=registry, receipts=seen, counts=dict(counts))),
        flush=True,
      )
  check(enroll(w) == roster and pin(w / "registry.json") == registry, "Method changed")
  print("done", dict(counts), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--registry")
  args = p.parse_args()
  w = args.home.resolve()
  with (w / "holder").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    d = enroll(w)
    reg = emit(w / "registry.json", d)
    if args.registry:
      check(reg == args.registry, "Registry drift")
      execute(w, d, reg)
    else:
      print(reg, d["phases"])
