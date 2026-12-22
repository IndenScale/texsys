"""从预先冻结的应交集合逐项复核，按来源和上游关系重建影响范围。"""

from collections import Counter, defaultdict
from graphlib import TopologicalSorter
import json
from pathlib import Path

from texsys.evidence import canonical_digest, file_digest


def _unique(pairs):
  obj = {}
  for key, value in pairs:
    if key in obj:
      raise ValueError(f"重复键 {key}")
    obj[key] = value
  return obj


def read(path):
  return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def evidence(status, locator, detail, *, present=True):
  """把实交、可用性与数据版本分开。detail 同时参与校验和版本计算。"""
  if status not in ("pass", "fail", "indeterminate") or (not present and status == "pass"):
    raise ValueError(f"非法证据状态 {status}")
  value = {"present": present, "status": status, "locator": locator, "detail": detail}
  return {**value, "digest": canonical_digest(value)}


def external_sources(root: Path, obligations):
  result = {}
  for name, spec in obligations.items():
    rel = Path(spec["path"])
    doc = root / rel
    if rel.is_absolute() or ".." in rel.parts or doc.resolve() != doc or not spec["provider"]:
      raise ValueError(f"外部资料路径或提供方无效 {name}")
    exists = doc.is_file()
    actual = file_digest(doc) if exists else None
    expected = spec["sha256"]
    status = "indeterminate"
    if expected and exists:
      status = "pass" if actual == expected and doc.stat().st_size else "fail"
    result["external:" + name] = evidence(status, rel.as_posix(), {**spec, "actual": actual}, present=exists)
  return result


def _index(contract):
  stages = contract["milestones"]
  if not stages or len(set(stages)) != len(stages) or contract["milestone"] not in stages:
    raise ValueError("里程碑无效")
  items = {}
  for row in contract["items"]:
    name = row["id"]
    if not name or name in items or not row["sources"] or not row["owner"] or not row["recipient"]:
      raise ValueError(f"交付项身份、责任或依据不完整 {name}")
    if row.get("due", stages[0]) not in stages or len(set(row["sources"])) != len(row["sources"]):
      raise ValueError(f"交付节点或依据无效 {name}")
    items[name] = row
  graph = {name: row.get("depends", []) for name, row in items.items()}
  for name, deps in graph.items():
    if not set(deps) <= items.keys() or len(deps) != len(set(deps)):
      raise ValueError(f"上游引用无效 {name}")
  return items, tuple(TopologicalSorter(graph).static_order())


def register(contract, sources):
  """重算每项结论。不得把已发文件、待现场取证和当前必交混为一项。"""
  items, order = _index(contract)
  rows, reverse = {}, defaultdict(list)
  stages = contract["milestones"]
  active = stages.index(contract["milestone"])
  scope = {k: contract[k] for k in ("scope", "phase", "state", "contract", "purpose", "authority")}
  for name in order:
    item = items[name]
    keys = item["sources"]
    parents = item.get("depends", [])
    due_stage = item.get("due", stages[0])
    future = stages.index(due_stage) > active
    missing = [key for key in keys if key not in sources or not sources[key]["present"]]
    blocked = [key for key in parents if rows[key]["assessment"] != "pass"]
    states = [sources[key]["status"] for key in keys if key in sources]
    result = (
      "fail"
      if "fail" in states
      else ("indeterminate" if future or missing or blocked or "indeterminate" in states else "pass")
    )
    for key in keys:
      reverse[key].append(name)
      if key in sources and name not in reverse[sources[key]["locator"]]:
        reverse[sources[key]["locator"]].append(name)
    inputs = {key: sources[key]["digest"] if key in sources else None for key in keys}
    definition = canonical_digest([scope, item, due_stage, future])
    version = canonical_digest([definition, inputs, {p: rows[p]["version"] for p in parents}])
    rows[name] = {
      **item,
      "due": due_stage,
      "definition": definition,
      "version": version,
      "inputs": inputs,
      "missing": missing,
      "blocked_by": blocked,
      "delivery": "future" if future else ("missing" if missing else "delivered"),
      "assessment": result,
    }
  due = [row for row in rows.values() if row["delivery"] != "future"]
  blocked = [row["id"] for row in due if row["assessment"] != "pass"]
  return {
    "items": rows,
    "by_source": dict(reverse),
    "due": len(due),
    "blocked": blocked,
    "delivery": dict(Counter(row["delivery"] for row in rows.values())),
    "assessments_due": dict(Counter(row["assessment"] for row in due)),
  }


def impact(before, after):
  """以新旧依赖并集列出直接变化、传递失效原因与无关项。"""
  old, new = before["items"], after["items"]
  paths = {}
  for name in sorted(old.keys() | new.keys()):
    a, b = old.get(name, {}), new.get(name, {})
    if a.get("version") == b.get("version"):
      continue
    left, right = a.get("inputs", {}), b.get("inputs", {})
    direct = {
      k: [left.get(k), right.get(k)]
      for k in sorted(left.keys() | right.keys())
      if k not in left or k not in right or left[k] != right[k]
    }
    parents = set(a.get("depends", [])) | set(b.get("depends", []))
    upstream = sorted(p for p in parents if old.get(p, {}).get("version") != new.get(p, {}).get("version"))
    paths[name] = {
      "definition_changed": a.get("definition") != b.get("definition"),
      "changed_sources": direct,
      "via": upstream,
      "prior_evidence": "stale" if a else "new",
      "current_assessment": b.get("assessment"),
      "requires_external_review": any(k.startswith("external:") for k in b.get("sources", [])),
    }
  return {"affected": paths, "unchanged_inputs": sorted((old.keys() & new.keys()) - paths.keys())}
