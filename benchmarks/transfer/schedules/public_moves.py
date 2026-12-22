"""Audit publisher-declared permanent or temporary moves with bound origin, public directory and unchanged PDF name."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit, unquote
import sys
import subprocess
import re
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from site_sources import check, file_sha, read, digest, sign, receipt, earlier, LINKS, PREVIOUS  # noqa:E402
from public_directory import ORIGINAL  # noqa:E402

ROSTER = "sha256:b4b451019c48874eaf9ae037acb024380c639b738f3ff8588b1d38d93252a207"
MEDIA = "/coltdatacend58a-coltdcs78fe-prod6399-9615/media/Files/"
EDGES = {"services.global.ntt": {"www.nttdata.com"}, "www.coltdatacentres.net": {"edge.sitecorecloud.io"}}


def allowed(start, new):
  a = urlsplit(start)
  b = urlsplit(new)
  if not (b.scheme == "https" and (b.netloc == a.netloc or b.netloc in EDGES.get(a.netloc, set())) and not b.fragment):
    return False
  path = unquote(b.path)
  name = PurePosixPath(path).name
  if not (
    path.startswith("/")
    and name.casefold().endswith(".pdf")
    and name.casefold() == PurePosixPath(unquote(a.path)).name.casefold()
    and not re.search(r"(?:[\x00-\x1f\\]|(?:^|/)\.\.?(?:/|$))", path)
    and "%" not in path
    and re.fullmatch(r"(?:[a-zA-Z]+=([a-zA-Z0-9-]+)(?:&[a-zA-Z]+=([a-zA-Z0-9-]+))*)?", b.query)
  ):
    return False
  if b.netloc == "edge.sitecorecloud.io":
    return path.startswith(MEDIA)
  if b.netloc == "www.nttdata.com":
    return "/-/media/" in path
  reference = PurePosixPath(unquote(a.path))
  site = PurePosixPath(path)
  return len(site.parts) > 2 and (
    site.parent == reference.parent or set(site.parts[1:-1]) & set(reference.parts[1:-1]) != set()
  )


def moved(w):
  pages = receipt(w, ROSTER)["subjects"]
  docs = {}

  def consider(k, url, status, phase, kind):
    if status not in {"http_301", "http_302", "http_307", "http_308"}:
      return
    check(k not in docs and urlsplit(url).scheme == "https" and not urlsplit(url).fragment, "Unbound move")
    docs[k] = dict(origin=url, former=status, phase=phase, group=kind)

  check(file_sha(w / "delivery.json") == ORIGINAL, "Modified first acquisition")
  for k, r in read(w / "delivery.json")["entries"].items():
    consider(k, pages[k]["url"], r["status"], pages[k]["phase"], "site")
  base = w.parent / "survey33"
  check(
    file_sha(base / "registered.json") == "sha256:6c0c799e6901ab649be468a185e7ec3d690d054b47e745c3204079d38c5301b6"
    and file_sha(base / "received.json") == PREVIOUS,
    "Plant registry changed",
  )
  prior = read(base / "registered.json")["sources"]
  for k, r in read(base / "received.json")["delivery"].items():
    consider(k, prior[k]["url"], r["status"], "dev", "reference")
  old = w.parent / "links32"
  check(
    file_sha(old / "before.json") == LINKS and file_sha(old / "pool.json") == read(old / "before.json")["pool"],
    "Device links changed",
  )
  approved = tomllib.loads((HERE.parent / "provenance/indexes.toml").read_text())["hosts"]
  for k, r in read(old / "pool.json")["entries"].items():
    if r["kind"] == "documents":
      check(urlsplit(r["key"]).netloc in approved, "Different device host")
      consider(k, r["key"], r["download"], r["phase"], "equipment")
  check(len(docs) == 89, "Missing or excess moves")
  return dict(
    format="texsys.public.moves/1",
    sites=ORIGINAL,
    prior=PREVIOUS,
    devices=LINKS,
    entries=docs,
    program=file_sha(Path(__file__)),
    rules=file_sha(HERE / "recovery.md"),
  )


def visit(folder, k, entry, pin):
  record = folder / (k + ".json")
  data = folder / (k + ".pdf")
  if record.exists():
    old = read(record)
    check(
      old["key"] == k and old["selection"] == pin and old["sha"] == (file_sha(data) if data.exists() else None),
      "Replaced material",
    )
    return old
  t = monotonic()
  seen = []
  origin = entry["origin"]
  active = origin
  status = "limit"
  with TemporaryDirectory(dir=folder) as tmp:
    for j in range(4):
      obj = Path(tmp) / str(j)
      earlier.fetch.pace(urlsplit(active).hostname, 1.5)
      cmd = [
        "curl",
        "-q",
        "-sS",
        "--globoff",
        "--proto",
        "=https",
        "--max-filesize",
        str(32 * 1024**2 if entry["group"] == "equipment" else 48 * 1024**2),
        "--connect-timeout",
        "12",
        "--max-time",
        "80",
        "--output",
        str(obj),
        "--write-out",
        "%{response_code}\\n%{redirect_url}",
        "--url",
        active,
      ]
      reply = subprocess.run(cmd, capture_output=True, timeout=94)
      code, _, dest = reply.stdout.decode("utf-8", "replace").partition("\n")
      seen.append(dict(address=active, code=code, exit=reply.returncode))
      if reply.returncode:
        status = "size" if reply.returncode == 63 else "transport"
        break
      if code == "200":
        with obj.open("rb") as f:
          ok = f.read(64).lstrip().startswith(b"%PDF-")
        if ok:
          check(not data.exists(), "Original collision")
          obj.rename(data)
          status = "acquired"
        else:
          status = "unexpected_content"
        break
      if code not in {"301", "302", "307", "308"}:
        status = "http_" + code
        break
      if not allowed(origin, dest) or dest == active:
        seen[-1]["rejected"] = digest(dest.encode())
        status = "different_destination"
        break
      active = dest
  result = dict(
    selection=pin,
    key=k,
    source=origin,
    chain=seen,
    status=status,
    sha=file_sha(data) if data.exists() else None,
    length=data.stat().st_size if data.exists() else 0,
    elapsed_s=round(monotonic() - t, 5),
  )
  sign(record, result)
  print(k, status, flush=True)
  return result


def run(w, pin):
  root = w / "moves"
  registration = moved(w)
  if not pin:
    print(sign(root / "selection.json", registration))
    return
  check(file_sha(root / "selection.json") == pin and read(root / "selection.json") == registration, "Changed moves")
  with ThreadPoolExecutor(6) as pool:
    results = list(pool.map(lambda item: visit(root, *item, pin), sorted(registration["entries"].items())))
  outcome = dict(
    format="texsys.public.completed/1",
    selection=pin,
    receipts={r["key"]: r for r in results},
    counts=dict(Counter(r["status"] for r in results)),
  )
  print(outcome["counts"], sign(root / "delivery.json", outcome))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--get")
  a = p.parse_args()
  run(a.home.resolve(), a.get)
