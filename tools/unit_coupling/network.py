"""由 DC05 串并联路径构建局部阻力模型，串联管段和设备水容按同一流向传递热量。"""

from collections import defaultdict
from math import ceil, dist, fsum, isclose
import numpy as np
from scipy.linalg import expm

from texsys.evidence import finite_scalar
from unit_design.hydraulic import interpolate
from unit_design.layout import positive


def operating_point(trial, catalog, active, closed=None):
  """在已调平的流量处线性化摩阻系数，保留流量平方关系。固定 180 kPa 调压工况。"""
  src = trial["hydraulic"][active]
  if src["status"] != "pass":
    raise ValueError("初始水力工况未通过")
  lanes = src["lanes"]
  if closed and closed not in lanes:
    raise ValueError("未知隔离支路")
  parts = src["segments"]
  tags = list(parts)
  keys = sorted(k for k in lanes if k != closed)
  incidence = np.array([[float(k in lanes[name]["path"]) for name in keys] for k in tags])
  ref = np.array([positive(lanes[k]["lpm"]) for k in keys])
  branch_r = (
    np.array([sum(positive(lanes[k][p]) for p in ("couplers_kpa", "internal_kpa", "balancing_kpa")) for k in keys])
    / ref**2
  )
  shared_r = np.array([p["kpa"] / p["lpm"] ** 2 if p["lpm"] else 0.0 for p in parts.values()])
  pump = positive(src["regulated_kpa"])
  flows = ref.copy()
  for it in range(20):
    pipe = incidence @ flows
    loss = shared_r * pipe**2
    errors = incidence.T @ loss + branch_r * flows**2 - pump
    if max(abs(errors)) < 1e-8:
      break
    jac = 2 * (np.diag(branch_r * flows) + incidence.T @ ((shared_r * pipe)[:, None] * incidence))
    flows -= np.linalg.solve(jac, errors)
    if min(flows) <= 0 or not np.isfinite(flows).all():
      raise ArithmeticError("管网工作点无正流量")
  else:
    raise ArithmeticError("管网工作点不收敛")
  if closed is None and not np.allclose(flows, ref, atol=1e-7, rtol=0):
    raise ValueError("未重现初始调平流量")
  total = float(sum(flows))
  head = interpolate(catalog["cdu"]["curve"]["points"], total)
  if head is None or max(flows) > src["pair_limit_lpm"] or head < pump:
    raise ValueError("工作点超出压差或快接试算范围")
  by_lane = {k: 0.0 for k in lanes}
  by_lane.update(zip(keys, flows.tolist(), strict=True))
  drop = dict(zip(tags, loss.tolist(), strict=True))
  return {
    "active": active,
    "closed": closed,
    "lpm": by_lane,
    "total_lpm": total,
    "pipe_lpm": dict(zip(tags, pipe.tolist(), strict=True)),
    "residual_kpa": float(max(abs(errors))),
    "iterations": it + 1,
    "chart_kpa": head,
    "regulated_kpa": pump,
    "pressure_drop_kpa": drop,
  }


def taps(src, trial, op):
  """在阀件下端的测点估算静压。以在用 CDU 顶部回液管口为填压基准。"""
  active = op["active"]
  data = trial["hydraulic"][active]
  fill = data["static_supply_budget_kpag"] - data["regulated_kpa"]
  points = src["assembly"]["points"]
  layout = src["layout"]
  ans = {}
  for lane in [active, *sorted(op["lpm"])]:
    if lane != active and not op["lpm"][lane]:
      continue
    for leg, sign in (("supply", -1), ("return", 1)):
      edge = f"{leg}/{lane}/drop"
      pt = edge + "/PT"
      a, b = layout["pipes"][edge]["points_m"]
      station = points[pt]["location_m"]
      if not isclose(dist(a, station) + dist(b, station), dist(a, b), abs_tol=1e-8):
        raise ValueError("测点不在管段")
      if lane == active:
        drop = op["pressure_drop_kpa"][edge] * dist(b, station) / dist(a, b)
      else:
        path = data["lanes"][lane]["path"]
        drop = fsum(op["pressure_drop_kpa"][p] for p in path if p.startswith(leg + "/") and p != edge)
        drop += op["pressure_drop_kpa"][edge] * dist(a, station) / dist(a, b)
        if leg == "return":
          row = data["lanes"][lane]
          drop += row["balancing_kpa"] * (op["lpm"][lane] / row["lpm"]) ** 2
      gauge = fill + (op["regulated_kpa"] if sign < 0 else 0) + sign * drop
      ans[pt] = gauge + src["fluid"]["density_kg_m3"] * 9.80665 * (layout["taps"][active]["top"] - station[2]) / 1000
  return ans


class Loop:
  """有限体积迎风混合单元。线性段用增广矩阵指数传播，控制动作与热汇在通信子步上更新。"""

  def __init__(self, ctx, active, mesh):
    self.ctx = ctx
    self.active = active
    self.mesh = mesh
    self.layout = ctx["data"]["layout"]
    self.trial = ctx["data"]["trials"]["catalog"]
    self.h = self.trial["hydraulic"][active]
    self.lanes = self.h["lanes"]
    self.points = ctx["data"]["assembly"]["points"]
    self.pipes = self.layout["pipes"]
    fluid = ctx["data"]["fluid"]
    self.unit = positive(fluid["density_kg_m3"]) * positive(fluid["cp_kj_kg_k"]) / 1000
    self.fws_c = ctx["data"]["site"]["fws_supply_c"]
    self.initial = []
    self.capacity = []
    self.index = {}
    self.station = {}
    self.cells = {}
    self.cache = {}

    def add(key, c, temperature):
      if key in self.index:
        raise ValueError("重复水容")
      self.index[key] = len(self.capacity)
      self.capacity.append(positive(c))
      self.initial.append(temperature)
      return self.index[key]

    for tag, edge in sorted(self.pipes.items()):
      n = max(1, ceil(edge["length_m"] / 2)) * mesh
      fraction = None
      if edge["role"] != "header":
        pt = tag + "/TT"
        a, b = edge["points_m"]
        station = self.points[pt]["location_m"]
        fraction = dist(a, station) / dist(a, b)
        if (edge["role"] == "rack") != (edge["leg"] == "supply"):
          fraction = 1 - fraction
        if not 0 < fraction < 1:
          raise ValueError("温度站位无效")
      sections = [fraction, 1 - fraction] if fraction else [1.0]
      cells = []
      for section, part in enumerate(sections):
        for i in range(n):
          cells.append(
            add(
              f"{tag}/{section}/{i}",
              edge["litres"] * self.unit * part / n,
              self.h["supply_c"] if edge["leg"] == "supply" else self.h["return_c"],
            )
          )
        if not section and fraction:
          self.station[tag + "/TT"] = cells[-1]
      self.cells[tag] = cells
    self.rack = {
      name: add("load/" + name, self.unit * ctx["model"]["secondary"]["rack_l_per_lane"], self.h["return_c"])
      for name in self.lanes
    }
    self.cdu = add(active, fsum(ctx["catalog"]["cdu"]["volume"].values()) * self.unit, self.h["supply_c"])
    self.primary = add("FWS", ctx["model"]["primary"]["mixed_water_kg"] * ctx["cfg"]["water"]["primary_cp"], self.fws_c)
    self.capacity = np.array(self.capacity)
    self.initial = np.array(self.initial)
    self.hot = self.cells["return/" + active + "/drop"][-1]
    self.conductance = self.trial["heat"]["A"]["cdu_duty_kw"] / positive(self.h["return_c"] - self.fws_c)
    self.heat = np.zeros(len(self.capacity))
    for name, idx in self.rack.items():
      r = self.trial["racks"][name.split("/")[0]]
      self.heat[idx] = r["liquid_kw"] * self.lanes[name]["lpm"] / r["flow_lpm"]
    self.pump_kw = self.trial["power"]["A"]["aux_kw"]["cdu"]
    self.liquid_kw = float(self.heat.sum())
    self.ops = {}
    self.get_op(None)

  def get_op(self, closed):
    if closed not in self.ops:
      op = operating_point(self.trial, self.ctx["catalog"], self.active, closed)
      if op["chart_kpa"] - self.ctx["cfg"]["water"]["chart_discount_kpa"] < op["regulated_kpa"]:
        raise ValueError("扣减读图误差后工作压差不足")
      op["pt"] = taps(self.ctx["data"], self.trial, op)
      self.ops[closed] = op
    return self.ops[closed]

  def generator(self, closed=None, enabled=True):
    """按每条实际流路叠加焓流。循环边界内的任意内部换热项必须等量反号。"""
    n = len(self.initial)
    m = np.zeros((n + 3, n + 3))
    m[:n, n] = self.heat
    m[self.primary, n + 2] = 1.0
    if enabled:
      op = self.get_op(closed)
      cap = op["total_lpm"] * self.unit / 60
      if not 0 < self.conductance < cap:
        raise ValueError("超出换热简化适用域")
      m[self.cdu, n + 1] = self.pump_kw
      through = defaultdict(float)
      for lane, idx in self.rack.items():
        flow = op["lpm"][lane]
        chain = [self.cdu]
        path = self.lanes[lane]["path"]
        for leg in ("supply", "return"):
          seq = [key for key in path if key.startswith(leg + "/")]
          if leg == "return":
            chain.append(idx)
            seq.reverse()
          for key in seq:
            through[key] += flow
            chain.extend(self.cells[key])
        chain.append(self.cdu)
        for i, j in zip(chain, chain[1:]):
          m[j, i] += flow * self.unit / 60
          m[j, j] -= flow * self.unit / 60
      if any(abs(through[tag] - val) > 1e-8 for tag, val in op["pipe_lpm"].items()):
        raise ArithmeticError("通过流量与各热容入口流量不一致")
      for i, sign in ((self.primary, 1), (self.cdu, -1)):
        m[i, self.hot] += sign * self.conductance
        m[i, self.primary] -= sign * self.conductance
    if np.abs(m[:n, :n].sum(axis=0)).max() > 1e-10:
      raise ArithmeticError("焓流不守恒")
    m[:n] /= self.capacity[:, None]
    return m

  def advance(self, x, step, loaded, pump, primary_kw, closed):
    key = (step, pump, closed)
    if key not in self.cache:
      m = self.generator(closed, pump)
      self.cache[key] = expm(m * step)[:-3]
    y = self.cache[key] @ np.concatenate((x, [float(loaded), float(pump), primary_kw]))
    energy = float(self.capacity @ (y - x))
    delta = (self.liquid_kw * loaded + self.pump_kw * pump + primary_kw) * step
    residual = energy - delta
    if not finite_scalar(residual) or abs(residual) > 1e-6:
      raise ArithmeticError("热量闭合误差超限")
    return y, residual

  def values(self, x, op):
    """不为备用、停泵或隔离端推断有流量时的压力。温度取测点上游分格出口。"""
    values = {}
    for key, i in self.station.items():
      lane = key.split("/", 1)[1].removesuffix("/drop/TT")
      flow = 0.0 if op is None else op["total_lpm"] if lane == self.active else op["lpm"].get(lane, 0.0)
      values[key] = float(x[i]) if lane in self.lanes or lane == self.active else None
      values[key[:-2] + "PT"] = op["pt"].get(key[:-2] + "PT") if op else None
      if key.startswith("supply/"):
        values[key[:-2] + "FT"] = flow
    if values.keys() != self.points.keys():
      raise ValueError("测点与试配工程不符")
    return values
