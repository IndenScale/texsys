"""按实际资源标识校验供冷上界。仅证明静态容量与连接上的可分配性。"""

from collections import defaultdict, deque
from math import fsum, isclose

from texsys.evidence import finite_scalar


def shared_cooling(demands, plants, *, phase):
  """最大流分配和最小割对账。检修、停备与未投产机组不取得容量信用。"""
  if type(phase) is not int or phase < 1 or not demands or not plants:
    raise ValueError("工况、需求或设备集合缺失")
  left = ("source", "")
  right = ("sink", "")
  residual = defaultdict(dict)
  capacities = {}

  def connect(src, dst, amount):
    if dst in residual[src]:
      raise ValueError(f"分配关系重复 {src} {dst}")
    capacities[src, dst] = amount
    residual[src][dst] = amount
    residual[dst][src] = 0.0

  available, excluded = {}, {}
  for record in plants:
    key = record["id"]
    value = record["cooling_kw"]
    if (
      not key
      or key in available
      or key in excluded
      or not finite_scalar(value)
      or value < 0
      or type(record["phase"]) is not int
      or record["phase"] < 1
      or type(record["online"]) is not bool
    ):
      raise ValueError(f"设备身份、可用容量或投产边界无效 {key}")
    if record["phase"] > phase or not record["online"]:
      excluded[key] = "future" if record["phase"] > phase else "offline"
    else:
      available[key] = value
      connect(("plant", key), right, value)
  consumers = {}
  for record in demands:
    key = record["id"]
    amount = record["liquid_kw"]
    if not key or key in consumers or not finite_scalar(amount) or amount <= 0:
      raise ValueError(f"负荷重复或无效 {key}")
    consumers[key] = amount
    connect(left, ("load", key), amount)
    choices = record["via"]
    if not choices or len(choices) != len(set(choices)) or set(choices) - available.keys() - excluded.keys():
      raise ValueError(f"冷源路径缺失、重复或断链 {key}")
    for source in sorted(set(choices) & available.keys()):
      connect(("load", key), ("plant", source), amount)
  # Keep reverse edges: a flexible load must yield capacity to one with a single supply path.
  while True:
    queue, parent = deque([left]), {left: None}
    while queue and right not in parent:
      node = queue.popleft()
      for adj, margin in residual[node].items():
        if adj not in parent and margin > 1e-9:
          parent[adj] = node
          queue.append(adj)
    if right not in parent:
      break
    at, path = right, []
    while at != left:
      path.append((parent[at], at))
      at = parent[at]
    flow = min(residual[a][b] for a, b in path)
    for a, b in path:
      residual[a][b] -= flow
      residual[b][a] += flow
  cut = [(a, b, v) for (a, b), v in capacities.items() if a in parent and b not in parent]
  allocated = {
    load: {dest[1]: residual[dest][("load", load)] for dest in residual[("load", load)] if dest[0] == "plant"}
    for load in consumers
  }
  demand_kw = fsum(consumers.values())
  supplied = fsum(fsum(by_plant.values()) for by_plant in allocated.values())
  cut_kw = fsum(v for _, _, v in cut)
  if (
    not isclose(supplied, cut_kw, rel_tol=1e-10, abs_tol=1e-7)
    or any(fsum(d.get(k, 0) for d in allocated.values()) > v + 1e-7 for k, v in available.items())
    or any(fsum(allocated[k].values()) > v + 1e-7 for k, v in consumers.items())
  ):
    raise ArithmeticError("共享冷量分配与最小割不守恒")
  return {
    "status": "fail" if demand_kw - supplied > 1e-7 else "pass",
    "demand_kw": demand_kw,
    "allocated_kw": supplied,
    "cut_kw": cut_kw,
    "shortfall_kw": max(0, demand_kw - supplied),
    "allocation_kw": allocated,
    "available_kw": available,
    "excluded": excluded,
    "limited_group": sorted(k for kind, k in parent if kind == "load"),
    "saturated_shared_plants": sorted(a[1] for a, b, _ in cut if b == right),
    "scope": "网络容量上界。分摊为一个可行流，实际流量、故障先后及 IT 容量另核。",
  }
