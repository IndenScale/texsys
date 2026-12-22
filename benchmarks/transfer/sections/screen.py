"""Screen additional public registry items before downloading any new project documents."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
from urllib.parse import urljoin
import sys
import re
import json
import shutil
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "standby"))
from registry import US, MATCH, fetch, acquire, check, put, seal  # noqa:E402
import registry  # noqa:E402
from run_study import LOCK  # noqa:E402

INDEX = "https://www.gov.uk/api/search.json?filter_organisations=environment-agency&count=1000&fields=title,link,description,public_timestamp&q=%22environmental%20permit%20issued%22&order=-public_timestamp&start="
LOOKUP = (
  r"\b(?:data\s*cent(?:re|er)|data services?|docklands technical centre|data hub|KAO Data|Equinix|Digital Realty)"
)


def evidence(p):
  return seal(p.read_bytes())


def read(p):
  return json.loads(p.read_bytes())


def selection(home, parent):
  for n in ("pool.json", "downloads.json"):
    check(evidence(parent / n) == LOCK[n], "Unpinned predecessor")
  prior = read(parent / "pool.json")["rows"]
  old_links = {d["url"] for d in prior}
  issued = {d["docket"] for d in prior if "docket" in d}
  old_owners = {d["group"] for d in prior}
  indexes = {
    **{"scan-%d.json" % i: INDEX + str(i * 1000) for i in range(4)},
    "allbg.html": US.replace("=SPPE", "=All"),
    "allsppe.html": US.replace("=Backup+Generating+System", "=All"),
  }
  urls = {}
  subjects = {}
  totals = set()
  selected = []
  excluded = []
  for name, url in indexes.items():
    path = home / name
    if not path.exists():
      check(fetch(url, path)["state"] == "received", "Index not available")
    urls[name] = dict(url=url, sha=evidence(path))
    if name.endswith(".html"):
      doc = BeautifulSoup(path.read_bytes(), "lxml")
      more = doc.select("li.pager__item--next a")
      projects = {urljoin(url, a["href"]) for a in doc.select('h3 a[href^="/powerplant/backup-generating-system/"]')}
      check(not more and projects == {d["url"] for d in prior if d["registry"] == "CEC"}, "US selection changed")
      continue
    data = read(path)
    totals.add(data["total"])
    for entry in data["results"]:
      link = urljoin(url, entry["link"])
      check(link not in subjects, "Duplicate registry entry")
      subjects[link] = entry
      title = entry["title"]
      summary = entry.get("description", "")
      if not (re.search(MATCH, title, re.I) or re.search(LOOKUP, summary, re.I)):
        continue
      ticket = re.search(r"\bEPR/([A-Z0-9]{8})/([A-Z][0-9]{3})\b", title)
      why = None
      if link in old_links:
        why = "prior"
      elif ticket and ticket[1] in issued:
        why = "prior_docket"
      elif ticket and ticket[2] != "A001":
        why = "revision"
      if why:
        excluded.append(dict(url=link, why=why))
        continue
      owner = title.split(":", 1)[0].split(",")[-1].strip().split()[0].casefold()
      selected.append(
        dict(
          id="E" + seal(link.encode())[7:23],
          registry="EA",
          partition="reserve",
          url=link,
          title=title,
          group=owner,
          prior_owner_token=owner in old_owners,
          docket=ticket[1] if ticket else None,
          published=entry["public_timestamp"],
          description=summary,
        )
      )
  check({len(subjects)} == totals, "Truncated search")
  initial = [s["docket"] for s in selected if s["docket"]]
  check(len(initial) == len(set(initial)), "Duplicate initial filing")
  rows = [dict(r, partition="dev", former=r["partition"]) for r in prior] + selected
  check(len({r["id"] for r in rows}) == len(rows), "Repeated record")
  return dict(
    format="texsys.registry.extend/1",
    script=evidence(Path(__file__)),
    protocol=evidence(HERE / "protocol.md"),
    collector=evidence(Path(registry.__file__)),
    parent={k: LOCK[k] for k in ["pool.json", "downloads.json"]},
    indexes=urls,
    scanned_uk=len(subjects),
    excluded=excluded,
    rows=rows,
  )


def download(home, parent, expected):
  check(expected == evidence(home / "pool.json"), "Registration not sealed")
  sample = read(home / "pool.json")
  check(sample == selection(home, parent), "Selection changed")
  sub = home / "additional"
  reserve = [r for r in sample["rows"] if r["partition"] == "reserve"]
  partial = put(sub / "pool.json", dict(rows=reserve, script=sample["collector"]))
  files = acquire(sub, partial)
  recorded = put(sub / "downloads.json", files)
  (sub / "originals").rename(home / "originals")
  for d in sample["rows"]:
    if d["partition"] == "dev":
      shutil.copytree(parent / "originals" / d["former"] / d["id"], home / "originals/dev" / d["id"], symlinks=True)
  return dict(
    format="texsys.registry.acquisition/2",
    sample=expected,
    batch=recorded,
    human_s=None,
    files={**read(parent / "downloads.json")["files"], **files["files"]},
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("prior", type=Path)
  p.add_argument("--download")
  a = p.parse_args()
  if a.download:
    print(put(a.home / "downloads.json", download(a.home, a.prior, a.download)))
  else:
    batch = selection(a.home, a.prior)
    print(put(a.home / "pool.json", batch), len(batch["rows"]), len(batch["excluded"]))
