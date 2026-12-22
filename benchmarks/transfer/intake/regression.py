"""Project known public materials into anonymous files. Project manifests never enter the evaluation worker."""

from __future__ import annotations
import argparse
from pathlib import Path
import json
import re

from panel import SOURCES, STUDY, file_sha, read_study, settle, write


def historical(corpus, ml, boards, root):
  known = {}

  def add(group, code, f, seal=None):
    if seal and file_sha(f) != seal:
      raise ValueError("Unbound material " + code)
    name = group + "/" + code + ".raw"
    stored = settle(f, root, name)
    if known.setdefault(name, stored) != stored:
      raise ValueError("Identity collision")

  for group in SOURCES:
    rows, _ = read_study(STUDY / group)
    for code, d in rows.items():
      path = corpus / d["path"]
      if d["source"] in {"html", "pdf"} and d["seal"]:
        add("documents", code, path, d["seal"])
      if d["source"] == "via":
        add("declarations", code, path)
      if d["source"] == "zmk":
        variants = [
          p
          for p in sorted(path.iterdir())
          if p.suffix in {".overlay", ".dtsi"} and '"zmk,matrix-transform"' in p.read_text()
        ]
        if len(variants) == 1:
          add("declarations", code, variants[0])
  systems = json.loads((STUDY / "structured/sources.json").read_bytes())
  for code, d in systems["subjects"].items():
    source = ml / "systems" / (code + ".json")
    add("standalone", code, source, d["system"]["seal"])
    companion = d["run"]
    if companion and companion.get("complete") and companion.get("seal"):
      add("paired", code, source, d["system"]["seal"])
      name = "paired/" + code + ".raw.observation"
      if companion["seal"] != settle(ml / "logs" / (code + ".txt"), root, name):
        raise ValueError("Run evidence mismatch")
      known[name] = companion["seal"]
  sources = json.loads((STUDY / "native/sources.json").read_bytes())["subjects"]
  for group in ["dev-m2", "test-n"]:
    cases = json.loads((boards / group / "report.json").read_bytes())["subjects"]
    for stage in ("verified", "unsupported"):
      code = min(k for k in cases if cases[k]["stage"] == stage)
      add("native", code, boards / "boards" / (code + ".kicad_pcb"), sources[code]["seal"])
  for name in known:
    if not re.fullmatch(r"[a-z]+/[A-Z]\d+\.raw(?:\.observation)?", name):
      raise ValueError("Bad label")
  write(root / "files.json", known)
  print(len(known), file_sha(root / "files.json"))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  historical(a.work / "corpus", a.work / "mlsystems", a.work / "native", a.out)
