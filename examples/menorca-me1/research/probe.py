"""Compare direct edges and the existing component-per-span alternative using identical routes."""

from copy import deepcopy
import csv
import json
from pathlib import Path

from texsys.formal import _check_schema, _check_semantics
from texsys.sdl_text import json_to_sdl_text, parse_sdl_text
from texsys.semantic_diff import _diff_sdl

HERE = Path(__file__).resolve().parent


def rows(name):
  with (HERE / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
    return list(csv.DictReader(stream))


def shape(spans, mode):
  instances = {}
  links = []
  port = {"kind": "ac-power", "direction": "inout", "max_connections": 10}
  params = {"length": {"unit": "m", "source": "ME1", "state": "unknown"}}
  defs = {
    "Tap": {"ports": {"p": port}},
    "CuRVK": {
      "ports": {"a": port, "b": port},
      "behavior": {"reference": "assets/radial.json", "source": "ME1", "state": "known", "parameters": params},
    },
  }
  for s in spans:
    key = "L" + s["line"]
    src, dst = ["N" + s[k].replace(".", "_") for k in ("start", "end")]
    for node in (src, dst):
      instances[node] = {"component": "Tap"}
    binding = {"length": {"value": int(s["length_m"]), "unit": "m", "state": "known", "source": s["net"] + "/" + key}}
    if mode == "part":
      instances[key] = {"component": "CuRVK", "parameters": binding}
      links.extend(
        [
          {"id": key + "a", "from": src + ".p", "to": key + ".a"},
          {"id": key + "b", "from": key + ".b", "to": dst + ".p"},
        ]
      )
    else:
      link = {"id": key, "from": src + ".p", "to": dst + ".p"}
      if mode == "direct":
        link["parameters"] = binding
      links.append(link)
  defs["Grid"] = {
    "instances": instances,
    "connections": links,
    "nets": {spans[0]["net"]: {"kind": "ac-power", "connections": [x["id"] for x in links]}},
  }
  return {"schema_version": 2, "root": "Grid", "components": defs}


def accepts(doc):
  data = parse_sdl_text(json_to_sdl_text(doc))
  return data == doc and not (_check_schema(data, "grid.sdl.json") or _check_semantics(data, "grid.sdl.json"))


def probe():
  spans = rows("spans")
  result = {
    "circuits": 0,
    "spans": len(spans),
    "topology": 0,
    "direct_length": 0,
    "component_length": 0,
    "part_extra_instances": 0,
    "part_extra_connections": 0,
    "detected_rewires": 0,
    "detected_membership": 0,
  }
  for c in rows("circuits"):
    group = [s for s in spans if s["net"] == c["net"]]
    plain = shape(group, "plain")
    result["circuits"] += 1
    result["topology"] += len(group) * accepts(plain)
    for mode, metric in [("part", "component_length"), ("direct", "direct_length")]:
      doc = shape(group, mode)
      if accepts(doc):
        grid = doc["components"]["Grid"]
        if mode == "part":
          for field in ("instances", "connections"):
            result["part_extra_" + field] += len(grid[field]) - len(plain["components"]["Grid"][field])
        records = grid["instances"].values() if mode == "part" else grid["connections"]
        lengths = {item["id"]: item["parameters"]["length"]["value"] for item in records if "id" in item}
        if mode == "part":
          lengths = {k: v["parameters"]["length"]["value"] for k, v in grid["instances"].items() if "parameters" in v}
        result[metric] += sum(lengths["L" + s["line"]] == int(s["length_m"]) for s in group)
    changed = deepcopy(plain)
    links = changed["components"]["Grid"]["connections"]
    leaves = [x for x in links if x["to"] not in {y["from"] for y in links}]
    a = leaves[0]
    b = next(x for x in leaves if x["from"] != a["from"])
    a["to"], b["to"] = b["to"], a["to"]
    if not accepts(changed):
      raise ValueError(c["net"])
    result["detected_rewires"] += int(bool(_diff_sdl("grid.sdl.json", plain, changed)))
    changed = deepcopy(plain)
    changed["components"]["Grid"]["nets"][c["net"]]["connections"].pop()
    result["detected_membership"] += int(bool(_diff_sdl("grid.sdl.json", plain, changed)))
  return result


if __name__ == "__main__":
  print(json.dumps(probe(), indent=2))
