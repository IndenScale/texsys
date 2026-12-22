"""Sample from two public registries. No engineering facts or grading rules are supplied by this module."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import urlsplit, urljoin
import json
import re
import subprocess
from bs4 import BeautifulSoup

US = "https://www.energy.ca.gov/proceedings/power-plant-listing?field_project_status_value=All&field_project_type_value=SPPE&field_technology_value=Backup+Generating+System"
UK = "https://www.gov.uk/api/search.json?filter_organisations=environment-agency&count=1000&fields=title,link&q=%22environmental%20permit%20issued%22&order=-public_timestamp&start="
MATCH = r"\b(?:data (?:cent|service)|Virtus|Equinix|CyrusOne|Global Infrastructure|Digital Realty|GTR Management|CloudHQ|Interxion|colocation|datacent|data hub|Telehouse|Vantage|Kao Data|Yondr|Global Switch|Stack Infrastructure)"
ALLOW = {"www.energy.ca.gov", "www.gov.uk", "assets.publishing.service.gov.uk"}


def check(ok, msg):
  if not ok:
    raise ValueError(msg)


def seal(b):
  return "sha256:" + sha256(b).hexdigest()


def put(path, data):
  path.parent.mkdir(exist_ok=True, parents=True)
  with path.open("x") as f:
    json.dump(data, f, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    f.write("\n")
  return seal(path.read_bytes())


def fetch(url, target):
  t = perf_counter()
  u = urlsplit(url)
  check(u.scheme == "https" and u.netloc in ALLOW and not target.exists(), "Invalid public origin or occupied file")
  task = subprocess.run(
    [
      "curl",
      "--compressed",
      "--proto",
      "=https",
      "--max-redirs",
      "0",
      "--max-filesize",
      str(64 * 1024**2),
      "--connect-timeout",
      "10",
      "--max-time",
      "60",
      "--retry",
      "2",
      "-sS",
      "-w",
      "%{http_code}",
      "-o",
      str(target),
      "--",
      url,
    ],
    capture_output=True,
  )
  info = dict(
    url=url, code=task.returncode, http=task.stdout.decode("ascii")[-3:], ms=round((perf_counter() - t) * 1000, 3)
  )
  sleep(0.18)
  if task.returncode or info["http"] != "200":
    if target.exists():
      target.unlink()
    return dict(**info, state="unavailable")
  data = target.read_bytes()
  return dict(**info, state="received", size=len(data), sha=seal(data))


def registry(folder):
  urls = {"listing.html": US, **{"repro-%d.json" % i: UK + str(1000 * i) for i in range(4)}}
  out = {}
  rows = []
  count = set()
  for n, u in urls.items():
    p = folder / n
    if not p.exists():
      check(fetch(u, p)["state"] == "received", "Index unavailable")
    out[n] = dict(url=u, sha=seal(p.read_bytes()))
    if n.endswith(".html"):
      for a in BeautifulSoup(p.read_bytes(), "lxml").select('h3 a[href^="/powerplant/backup-generating-system/"]'):
        href = urljoin(u, a["href"])
        name = " ".join(a.get_text(strip=True).split())
        # Keep the two separately docketed San Jose filings together in the split.
        rows.append(dict(registry="CEC", url=href, title=name, group=re.sub(r"\s+[0-9]+$", "", name.replace("é", "e"))))
    else:
      r = json.loads(p.read_bytes())
      count.add(r["total"])
      for a in r["results"]:
        title = a["title"]
        if not re.search(MATCH, title, re.I):
          continue
        m = re.search(r"\bEPR/([A-Z0-9]{8})/A001\b", title)
        if not m:
          continue
        tag = title.split(":", 1)[0].split(",")[-1].strip().split()[0].casefold()
        rows.append(dict(registry="EA", url=urljoin(u, a["link"]), group=tag, title=title, docket=m[1]))
  items = [r["link"] for n in urls if n.endswith(".json") for r in json.loads((folder / n).read_bytes())["results"]]
  check(count == {len(items)} and len(set(items)) == len(items), "Search index has gaps or repeats")
  check(
    len({r["url"] for r in rows}) == len(rows) and len({r.get("docket", r["url"]) for r in rows}) == len(rows),
    "Duplicate subject",
  )
  for registry in ("CEC", "EA"):
    groups = sorted(
      {r["group"] for r in rows if r["registry"] == registry},
      key=lambda g: seal(("energy-registry-2026:" + g).encode()),
    )
    for row in rows:
      if row["registry"] != registry:
        continue
      row["partition"] = "dev" if groups.index(row["group"]) % 3 == 0 else "reserve"
      row["id"] = "E" + seal(row["url"].encode())[7:23]
  return dict(
    format="texsys.registry.sample/1",
    script=seal(Path(__file__).read_bytes()),
    indexes=out,
    scanned_uk=len(items),
    rows=sorted(rows, key=lambda r: r["id"]),
  )


def acquire(home, expected):
  src = home / "pool.json"
  check(expected == seal(src.read_bytes()), "Wrong sample")
  study = json.loads(src.read_bytes())
  check(study["script"] == seal(Path(__file__).read_bytes()), "Different selection method")
  originals = home / "originals"
  originals.mkdir()
  rows = {}
  for listing in study["rows"]:
    key = listing["id"]
    base = originals / listing["partition"] / key
    base.mkdir(parents=True)
    path = base / "landing.html"
    item = fetch(listing["url"], path)
    files = {"landing.html": item}
    if listing["registry"] == "EA" and item["state"] == "received":
      links = set()
      for anchor in BeautifulSoup(path.read_bytes(), "lxml").find_all("a", href=True):
        u = urlsplit(urljoin(listing["url"], anchor["href"]))
        if u.path.lower().endswith(".pdf") and u.netloc == "assets.publishing.service.gov.uk":
          links.add(u._replace(fragment="").geturl())
      check(len(links) <= 32, "Attachment count")
      for addr in sorted(links):
        name = seal(addr.encode())[7:23] + ".pdf"
        files[name] = fetch(addr, base / name)
    rows[key] = files
    print(key, Counter(x["state"] for x in files.values()), flush=True)
  return dict(format="texsys.registry.acquisition/1", sample=expected, files=rows, human_s=None)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--acquire")
  a = p.parse_args()
  if a.acquire:
    batch = acquire(a.home, a.acquire)
    print(put(a.home / "downloads.json", batch))
  else:
    records = registry(a.home)
    print(put(a.home / "pool.json", records))
    for label in ("CEC", "EA"):
      for fold in ("dev", "reserve"):
        print(
          label, fold, Counter(r["group"] for r in records["rows"] if r["registry"] == label and r["partition"] == fold)
        )
