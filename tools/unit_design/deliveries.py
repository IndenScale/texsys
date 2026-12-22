"""复用交付登记与变更传播。应交项独立冻结，不从已经生成的文件反推。"""

from texsys.evidence import canonical_digest, file_digest
from texsys.status import combine_statuses
from mdr.register import register, evidence


def build(contract, root, cfg, cat, docs, prior, data, ifc, tools):
  trials = data["trials"]
  layout = data["layout"]
  tools_digest = canonical_digest(tools)

  def conclusion(key):
    items = {k: t[key] for k, t in trials.items()}
    status = combine_statuses(item["status"] for trial in items.values() for item in trial.values())
    return evidence(
      status,
      "trial.json#/trials",
      {
        "digest": canonical_digest(items),
        "pointers": [f"/trials/{name}/{key}" for name in items],
        "tools": tools_digest,
      },
    )

  sources = {
    "parent": evidence("pass", "parent.json", prior["result_digest"]),
    "catalog": evidence("pass", "inputs/src/catalog.json", canonical_digest(cat)),
    "pdf": evidence(
      docs["status"], "sources.json", docs, present=all(v["observed"] for v in docs["documents"].values())
    ),
    "loads": evidence("pass", "trial.json#/trials", canonical_digest({k: t["racks"] for k, t in trials.items()})),
    "positions": evidence(
      "fail" if layout["failures"] or data["assembly"]["failures"] else "pass",
      "inputs/src/design.json#/positions",
      [cfg["positions"], cfg["placement"]],
    ),
    "dimensions": evidence("pass", "trial.json#/assembly/pieces", canonical_digest(data["assembly"]["pieces"])),
    "diameter": evidence(
      "pass", "inputs/src/design.json#/water/pipe/rack/od_mm", cfg["water"]["pipe"]["rack"]["od_mm"]
    ),
    "floor": evidence(
      "fail" if any(v["margin_kpa"] < 0 for v in layout["floor"].values()) else "pass",
      "trial.json#/layout/floor",
      layout["floor"],
    ),
    "hangers": evidence(
      "fail" if any(v["pair_margin_n"] < 0 for v in layout["supports"].values()) else "pass",
      "trial.json#/layout/supports",
      layout["supports"],
    ),
    "power": conclusion("power"),
    "hydraulic": conclusion("hydraulic"),
    "heat": conclusion("heat"),
    "stress": conclusion("challenges"),
    "exchange": evidence(ifc["status"], "ifc-check.json", ifc),
  }
  for name, file in {
    "plan": "M-01.svg",
    "materials": "materials.csv",
    "points": "points.csv",
    "feeds": "feeds.csv",
    "book": "calculations.md",
    "bim": "unit.ifc",
  }.items():
    path = root / file
    if path.is_file():
      sources[name] = evidence("pass", file, file_digest(path))
  for key, item in data["interfaces"].items():
    sources["external:" + key] = evidence("indeterminate", "trial.json#/interfaces/" + key, item, present=False)
  return {
    **register(contract, sources),
    "scope": contract["scope"],
    "milestone": contract["milestone"],
    "authority": contract["authority"],
    "source_index": sources,
  }
