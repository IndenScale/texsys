"""Index informative source spans. All positions are resolved against the pinned file, never model text."""

from __future__ import annotations

import argparse
from pathlib import Path
import re

from bs4 import BeautifulSoup

from intake import STUDY, digest, encode, file_sha, read_study, write
from resources import clean

ENTITY = re.compile(
  r"\bnodes?\b|\bDGX\b|\bGPU(?:s|[- ])?\b|\bAPUs?\b|\baccelerator\w*|\b(?:MI|GH|H|A)\d{3}\w*\b|"
  r"\bsuperchips?|\bservers?\b|\bcomputer blades?\b|\bcabinets?\b|\bracks?\b",
  re.I,
)
QUANTITY = re.compile(r"\d|\b(?:one|two|three|four|five|six|seven|eight|twelve|sixteen)\b", re.I)
TRIVIA = re.compile(
  r"\b(?:queue|request|examples?|scheduler|slurm|submit|environment|per job|"
  r"reservation|memory bandwidth|file system|B/s|threads?|disk|operating system|latency)\b",
  re.I,
)
CAP = 11500


def table_row(row):
  return [clean(" ".join(c.stripped_strings)) for c in row.find_all(["th", "td"], recursive=False)]


def spans(doc):
  heading = ""
  section = 0
  for i, node in enumerate(doc.select("h1,h2,h3,h4,h5,p,li,dd,dt,tr,figcaption")):
    if node.name.startswith("h"):
      heading = clean(" ".join(node.stripped_strings)).strip("¶ #")[:110]
      section += 1
      continue
    if node.name != "tr" and node.find_parent("table"):
      continue
    if node.name == "tr":
      table = node.find_parent("table")
      if not table:
        continue
      header = table.find("tr")
      cells = table_row(node)
      columns = table_row(header)
      if not cells or node == header and node.find("th"):
        continue
      inline = " | ".join(cells)
      if header and header != node and len(columns) == len(cells) and header.find("th"):
        inline = " | ".join(columns) + " // " + inline
    else:
      # Do not consider a parent list item to be the concatenation of its entire subtree.
      parts = [
        s for s in node.find_all(string=True) if s.find_parent(["p", "li", "dd", "dt", "tr", "figcaption"]) is node
      ]
      inline = clean(" ".join(parts))
    if not inline:
      continue
    chunks = [inline]
    if len(inline) > 540 and node.name != "tr":
      chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", inline)
    for j, s in enumerate(chunks):
      if not (3 <= len(s) <= 1300 and ENTITY.search(s) and QUANTITY.search(s)):
        continue
      yield dict(location=f"body[{i}]/{node.name}[{j}]", section=section, heading=heading, text=s)


def rank(row):
  s = row["text"]
  captures = len(ENTITY.findall(s))
  value = min(4, captures) + int(bool(re.search(r"\b(?:compute|hardware|system|per node|GPU node|total)\b", s, re.I)))
  value += 2 * int(
    bool(
      re.search(
        r"\b(?:\d[\d, ]*[- ](?:[a-z-]+ ){0,3}(?:nodes?|systems?|GPUs?)|"
        r"\d+\s*[×x]|[oefst]\w+\s+(?:AMD |NVIDIA |Intel ))",
        s,
        re.I,
      )
    )
  )
  # Inventory statements survive retrieval even when scheduler or usage details share a paragraph.
  if re.search(r"\b(?:number of nodes|GPUs? per node|accelerators?/node|node count|total GPUs?)\s*\|", s, re.I):
    value += 7
  if re.search(r"\b(?:\d[\d,]*)\s+(?:compute )?nodes?\s+(?:and|with)\s+\d[\d,]*\s+\w*", s, re.I):
    value += 7
  if re.search(r"(?:count )?per node\s*\|\s*(?:aggregate|total)\s*//", s, re.I):
    value += 4
  return value - 3 * int(bool(TRIVIA.search(s)))


def index(path):
  doc = BeautifulSoup(path.read_bytes(), "lxml", from_encoding="utf-8")
  for node in doc.select("nav,aside,script,style,header,footer,.wy-nav-side,pre,code,form,template,[hidden]"):
    node.decompose()
  rows = list(spans(doc))
  selected = []
  budget = CAP
  for i, row in sorted(enumerate(rows), key=lambda pair: (-rank(pair[1]), pair[0])):
    width = len(row["text"]) + len(row["heading"]) + 30
    if budget >= width and len(selected) < 64:
      selected.append(i)
      budget -= width
  return [rows[i] for i in sorted(selected)]


def excerpts(rows):
  return [[i, row["heading"], row["text"]] for i, row in enumerate(rows, 1)]


def packet(path, seal):
  if file_sha(path) != seal:
    raise ValueError("source drift")
  rows = index(path)
  return dict(document=seal, rows=excerpts(rows), index=digest(encode(rows)))


def queue(study, root, out, split):
  subjects, _ = read_study(study)
  jobs = {
    k: packet(root / item["path"], item["seal"])
    for k, item in subjects.items()
    if item["source"] == "html" and item["seal"] is not None and (split == "all" or item["split"] == split)
  }
  if not jobs:
    raise ValueError("No matching HTML sources")
  write(out, dict(format="texsys.locator.inputs/1", jobs=jobs))
  print(len(jobs), "documents")


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("output", type=Path)
  p.add_argument("--study", type=Path, default=STUDY)
  p.add_argument("--split", default="all", choices=("all", "dev", "reserve", "external"))
  a = p.parse_args()
  queue(a.study, a.corpus, a.output, a.split)
