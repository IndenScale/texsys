"""Bind reviewed drawing volumes, checking typed connections before printing an issue.

Run from the workspace with python -m tools.drafting.issue PROJECT.toml [--check].
This is a consumer of issued assets. It cannot change geometry or resolve design choices.
"""

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import tomllib

from texsys.evidence import canonical_digest


def require(condition, message):
  if not condition:
    raise ValueError(message)


def digest(data):
  return sha256(data).hexdigest()


def encoded(data):
  return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def local(root, name):
  path = (root / name).resolve()
  require(path.is_relative_to(root) and path != root, f"outside project: {name}")
  return path


def relation(r):
  """Nominal ports, independent of the actual direction of a signed solution."""
  a, b = r["ports"]
  return f"{r['src']}.{a}>{r['dst']}.{b}/{r['medium']}"


def inventory(scene):
  """Ignore layout, solved values, annotations and nominal vs reverse-flow arrows."""
  result = {}
  for p in scene["pages"]:
    nodes = []
    for n in p["nodes"]:
      ports = sorted((name, v["kind"], v["direction"]) for name, v in n["ports"].items())
      nodes.append((n["id"], n["kind"], ports))
    links = sorted((r["id"], relation(r), r["role"]) for r in p["routes"])
    require(p["id"] not in result, f"duplicate sheet {p['id']}")
    result[p["id"]] = dict(profile=p["profile"], nodes=sorted(nodes), links=links)
  return result


@dataclass
class Volume:
  key: str
  spec: dict
  scene: dict
  proof: bytes
  record: dict

  @property
  def family(self):
    return self.spec.get("family", self.key)

  @property
  def pages(self):
    return {s["id"]: s for s in self.scene["pages"]}


def load_volume(root, key, spec, check_audit=True):
  directory = local(root, spec["folder"])
  proof = local(root, spec.get("pdf", spec["folder"] + "/plant.pdf"))
  review = local(directory, "review.json").read_bytes()
  report = json.loads(review)
  assets = report["sha256"]
  require({"drawing.json", "plant.dxf"} <= assets.keys(), f"{key}: incomplete build record")
  for name, want in assets.items():
    require(Path(name).name == name, f"{key}: invalid file name")
    require(digest(local(directory, name).read_bytes()) == want, f"{key}: stale {name}")
  drawing = local(directory, "drawing.json").read_bytes()
  scene = json.loads(drawing)
  require(scene["schema"] == 1 and scene["source"]["revision"] == spec["revision"], f"{key}: wrong revision")
  pages = [s["id"] for s in scene["pages"]]
  require(pages and all(p["paper"] == [420, 297] for p in scene["pages"]), f"{key}: A3 landscape expected")
  require(report["source_digest"] == canonical_digest(scene["source"]), f"{key}: stale design projection")
  profiles = {p["profile"] for p in scene["pages"]}
  required_assets = {s + ".svg" for s in pages}
  if "CAD.MODEL" in report.get("rule_catalog", {}) or {"model.dxf", "windows.csv"} & assets.keys():
    required_assets.update(["model.dxf", "windows.csv"])
  if profiles == {"LEGEND"}:
    required_assets.update(["symbols.json", "ports.csv"])
  if "LIST" in profiles:
    required_assets.add("equipment.csv")
  if scene["source"].get("grid_refs"):
    required_assets.add("locations.csv")
  if "water_balance" in scene["source"]:
    required_assets.add("water-balance.csv")
  if "service_trace" in scene["source"]:
    required_assets.add("service-routes.csv")
  for sh in scene["pages"]:
    if sh["routes"]:
      required_assets.update(["connections.csv", sh["id"] + ".basis.svg"])
  if "model_digest" in scene["source"]:
    required_assets.add("system.sdl.json")
    require(
      canonical_digest(json.loads(local(directory, "system.sdl.json").read_bytes())) == scene["source"]["model_digest"],
      f"{key}: stale SDL",
    )
  require(required_assets <= assets.keys(), f"{key}: incomplete build record {sorted(required_assets - assets.keys())}")
  require(
    [r["sheet"] for r in report["checks"]] == pages
    and all(r["geometry"] == "pass" and r["status"] in ("pass", "indeterminate") for r in report["checks"]),
    f"{key}: page review",
  )
  require(report["engineering_acceptance"] in ("pass", "indeterminate"), f"{key}: build rejected")
  pdf_data = proof.read_bytes()
  record = dict(
    revision=spec["revision"],
    family=spec.get("family", key),
    review=digest(review),
    pdf=digest(pdf_data),
    assets=assets,
    engineering_acceptance=report["engineering_acceptance"],
    topology=digest(encoded(inventory(scene))),
    sheet_ids=pages,
    links=sum(len(p["refs"]) for p in scene["pages"]),
  )
  if check_audit:
    audit = local(directory, "audit.json").read_bytes()
    audited = json.loads(audit)
    require(assets | {proof.name: digest(pdf_data)} == audited["inputs"], f"{key}: audit inputs differ")
    require([s["id"] for s in audited["sheets"]] == pages, f"{key}: audit sheet order")
    require(
      all(
        sh["checks"]
        and sh["status"] == ("unknown" if any(c["status"] == "unknown" for c in sh["checks"].values()) else "pass")
        for sh in audited["sheets"]
      ),
      f"{key}: audit page state",
    )
    results = list(audited["common"].values()) + [row for s in audited["sheets"] for row in s["checks"].values()]
    counts = Counter(x["status"] for x in results)
    require(
      results
      and counts == audited["counts"]
      and counts.keys() <= {"unknown", "pass"}
      and audited["status"] == ("unknown" if counts["unknown"] else "pass"),
      f"{key}: audit rejected",
    )
    record.update(
      audit=digest(audit),
      counts=dict(counts),
      pending=[
        {"scope": scope, "rule": k, "detail": v["detail"]}
        for scope, checks in [("book", audited["common"])] + [(s["id"], s["checks"]) for s in audited["sheets"]]
        for k, v in checks.items()
        if v["status"] == "unknown"
      ],
    )
  return Volume(key, spec, scene, pdf_data, record)


def witness(volumes, side):
  name, sid = side["sheet"].split("/")
  require(name in volumes and sid in volumes[name].pages, f"{side['sheet']}: no sheet")
  book = volumes[name]
  page = book.pages[sid]
  x, y, r, b = side["clip"]
  require(0 <= x < r <= page["paper"][0] and 0 <= y < b <= page["paper"][1], f"{side['sheet']}: outside paper")
  for node in page["nodes"]:
    a, top, c, bottom = node["box"]
    if c > x and a < r and bottom > y and top < b:
      require(x <= a and c <= r and y <= top and bottom <= b, f"{side['sheet']}: clipped symbol {node['id']}")
  for item in page["items"]:
    if item["op"] != "text":
      continue
    ((cx, base),) = item["points"]
    h, w = item["h"], item["length"]
    start = cx - w * {"start": 0, "middle": 0.5, "end": 1}[item["align"]]
    end, top, bottom = start + w, base - h, base + 0.25 * h
    if end > x and start < r and bottom > y and top < b:
      require(x <= start and end <= r and y <= top and bottom <= b, f"{side['sheet']}: clipped label {item['text']}")
  focus = side["focus"]
  by_id = {n["id"]: n for n in page["nodes"]}
  require(
    focus in by_id and x <= by_id[focus]["x"] <= r and y <= by_id[focus]["y"] <= b,
    f"{side['sheet']}: {focus} outside detail",
  )
  required = side["links"]
  require(required and len(required) == len(set(required)), f"{side['sheet']}: no distinct evidence")
  absent = set(side.get("absent", []))
  peers = []
  facts = {}
  for vol in volumes.values():
    if vol.family != book.family:
      continue
    peers.append(vol.key)
    edges = vol.pages[sid]["routes"]
    for link in required:
      found = [e for e in edges if relation(e) == link]
      require(len(found) == 1, f"{vol.key}/{sid}: missing or ambiguous {link}")
      e = found[0]
      facts.setdefault(vol.key, {})[link] = {"basis": e.get("basis", "?"), "reverse": e["reverse"], "id": e["id"]}
    tags = {n["id"] for s in vol.pages.values() for n in s["nodes"]}
    tags.update(point for s in vol.pages.values() for e in s["routes"] for point in [e["src"], e["dst"]])
    require(not tags & absent, f"{vol.key}: recheck scope {sorted(tags & absent)}")
  focus_links = [r for r in page["routes"] if relation(r) in required and focus in (r["src"], r["dst"])]
  require(focus_links, f"{side['sheet']}: unrelated focus {focus}")
  return {**side, "books": peers, "observed": facts}


def differences(volumes, cases):
  """Expose direct reversed declarations sharing a sheet and tags. Never infer asset identity."""
  for a, b in combinations(volumes.values(), 2):
    if a.family == b.family:
      require(inventory(a.scene) == inventory(b.scene), f"{a.key}/{b.key}: family port topology differs")
  comparisons = []
  for i, case in enumerate(cases, 1):
    left, right = [witness(volumes, case[side]) for side in ("left", "right")]
    require(not set(left["books"]) & set(right["books"]), f"{i}: same family")
    comparisons.append({**case, "number": i, "left": left, "right": right, "conclusion": "indeterminate"})
  reversed_edges = []
  for a, b in combinations(volumes.values(), 2):
    if a.family == b.family:
      continue
    for sid in sorted(a.pages.keys() & b.pages.keys()):
      for src in a.pages[sid]["routes"]:
        for dst in b.pages[sid]["routes"]:
          if src["src"] == src["dst"] or (src["src"], src["dst"]) != (dst["dst"], dst["src"]):
            continue
          covered = []
          for row in comparisons:
            for u, v in [("left", "right"), ("right", "left")]:
              if all(
                vol.key in side["books"] and side["sheet"].split("/")[1] == sid and relation(link) in side["links"]
                for vol, side, link in [(a, row[u], src), (b, row[v], dst)]
              ):
                covered.append(row["number"])
          require(covered, f"{a.key}/{b.key}/{sid}: undeclared reverse {relation(src)} vs {relation(dst)}")
          reversed_edges.append(
            dict(sheet=sid, left=a.key, right=b.key, first=relation(src), second=relation(dst), cases=covered)
          )
  return comparisons, reversed_edges


def generate(source):
  from tools.drafting.print_book import plot
  from tools.drafting.issue_plot import render

  root = source.resolve().parent
  raw = source.read_bytes()
  spec = tomllib.loads(raw.decode())
  volumes = {k: load_volume(root, k, v, spec.get("external_audit", True)) for k, v in spec["volumes"].items()}
  require(volumes and len({local(root, v.spec["folder"]) for v in volumes.values()}) == len(volumes), "repeated volume")
  for v in volumes.values():
    require(plot(v.scene) == v.proof, f"{v.key}: issued PDF differs from scene replay")
  rows, reversed_edges = differences(volumes, spec.get("cases", []))
  pdf, stats = render(spec, volumes, rows)
  manifest = dict(
    schema=1,
    source=digest(raw),
    pdf=digest(pdf),
    volumes={v.key: v.record for v in volumes.values()},
    cases=rows,
    reversed_declarations=reversed_edges,
    checks=stats,
    engineering_acceptance="indeterminate",
  )
  return pdf, encoded(manifest)


def bind(source, check=False):
  require(source.suffix == ".toml", "expected issue TOML")
  outputs = [source.with_suffix(ext) for ext in (".pdf", ".json")]
  files = generate(source)
  for path, content in zip(outputs, files, strict=True):
    require(not path.is_symlink(), f"invalid output {path}")
    if check:
      require(path.read_bytes() == content, f"stale issue: {path}")
  if not check:
    for path, content in zip(outputs, files, strict=True):
      path.write_bytes(content)
  return json.loads(files[1])["checks"]


if __name__ == "__main__":
  cli = argparse.ArgumentParser(description=__doc__)
  cli.add_argument("source", type=Path)
  cli.add_argument("--check", action="store_true")
  args = cli.parse_args()
  print(bind(args.source, args.check))
