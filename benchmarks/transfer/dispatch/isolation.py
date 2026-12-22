"""Reproduce ambiguous or incomplete scope with otherwise viable and inexpensive declarative inputs."""

from pathlib import Path
from argparse import ArgumentParser
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import both  # noqa:E402


def grid(rows=3, cols=6):
  return {"layouts": {"LAYOUT": {"layout": [dict(matrix=[i, j], x=j, y=i) for i in range(rows) for j in range(cols)]}}}


def matrix(rows=3, cols=6):
  return dict(matrix_pins={"rows": ["B" + str(i) for i in range(rows)], "cols": ["D" + str(j) for j in range(cols)]})


def template():
  return dict(
    manufacturer="Example",
    model="Lab",
    interfaces=[dict(name="P" + str(i), type="100gbase-x-qsfp28") for i in range(5)],
  )


def objects():
  return {
    "complete": [dict(**matrix(), **grid())],
    "template": [template()],
    "composite": [dict(**grid(), **matrix(), **template())],
    "two_domains": [dict(**matrix(), **grid()), template()],
    "inherited": [matrix(), grid()],
    "short_bank": [matrix(2), grid()],
    "two_layouts": [grid(), grid(4)],
    "child_without_layout": [grid(), matrix(2)],
    "broken_parent": [b'{"matrix_pins":', grid()],
    "partial": [matrix()],
    "extra": [grid(), dict(readme="note")],
    "opaque": [dict(a=123)],
  }


def prepare(root):
  links = {}
  for k, series in objects().items():
    d = root / k
    d.mkdir(parents=True)
    for j, obj in enumerate(series):
      (d / f"f{j:02}").write_bytes(
        obj if type(obj) is bytes else json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
      )
    if k in ("inherited", "short_bank", "two_layouts", "child_without_layout", "broken_parent"):
      links[k] = [f"f{i:02}" for i in range(len(series))]
  return links


def main(w):
  home = w / "checks/initial"
  raw = home / "inbox"
  links = prepare(raw)
  _, prior = both.version(w)
  result = {"source": both.file_sha(Path(__file__)), "controls": prior, "ordered": links}
  for mode, f in [("declared", both.read_keyboard), ("planes", both.read_ports)]:
    data = f(w.parent, raw, home / mode, prior["engines"][mode])
    result[mode] = data
    print(mode, {k: len(v["tasks"]) for k, v in data["groups"].items() if v["tasks"]}, flush=True)
  print(both.dump(home / "result.json", result))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  main(p.parse_args().home.resolve())
