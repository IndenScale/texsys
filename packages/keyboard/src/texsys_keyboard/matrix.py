"""理想接点的低电平扫描。电流从上拉输入经闭合接点流向选通的行或列。"""

from collections import defaultdict, deque
from math import ceil

from texsys.assessment import fields, require, number


def path(graph, start, end, skip):
  queue = deque([(start, [])])
  seen = {start}
  while queue:
    pin, visited = queue.popleft()
    if pin == end:
      return visited
    for other, key in graph[pin]:
      if key != skip and other not in seen:
        seen.add(other)
        queue.append((other, [*visited, key]))
  return None


def scan(keys, firmware, spec, review):
  fields(firmware, ("rows", "cols", "direction", "map", "debounce_ms", "settle_us"), "firmware")
  rows, cols, direction = firmware["rows"], firmware["cols"], firmware["direction"]
  require(direction in ("col-row", "row-col"), "仅允许行列矩阵扫描")
  require(isinstance(rows, list) and isinstance(cols, list) and rows and cols, "行列引脚表不完整")
  require(all(isinstance(x, str) for x in rows + cols), "引脚名称类型错误")
  require(len(rows + cols) == len(set(rows + cols)), "驱动与采样引脚重复")
  require(set(rows + cols) <= set(spec["available_pins"]), "使用保留或未引出引脚")
  mapping = fields(firmware["map"], keys, "firmware.map")
  graph = defaultdict(list)
  positions = {}
  paths = []
  for label in sorted(keys):
    item = keys[label]
    fields(item, ("pins", "diode"), label, optional=("xy_mm", "switch", "cap", "cut_mm"))
    pair = item["pins"]
    require(isinstance(pair, list) and len(pair) == 2 and pair[0] in rows and pair[1] in cols,
            f"{label} 的引脚未连接到所声明的行、列")
    row, col = pair
    diode = item["diode"]
    require(diode in ("wire", "col-row", "row-col", "open"), f"{label} 接线符号不适用")
    if diode in ("wire", "col-row"):
      graph[col].append((row, label))
    if diode in ("wire", "row-col"):
      graph[row].append((col, label))
    cell = mapping[label]
    require(isinstance(cell, list) and len(cell) == 2 and all(type(i) is int for i in cell)
            and 0 <= cell[0] < len(rows) and 0 <= cell[1] < len(cols), f"{label} 固件地址越界")
    require(tuple(cell) not in positions, f"{label} 与其他键共用固件地址")
    positions[tuple(cell)] = label
    expected = [rows[cell[0]], cols[cell[1]]]
    readable = pair == expected and diode in ("wire", direction)
    review.measure("K-READ", label, "press", int(readable), 1,
                   detail={"physical": pair, "address": cell, "firmware": expected, "diode": diode})
    if diode in ("col-row", "row-col"):
      review.item(label, spec["diode"], 1, "只", spec["price"]["diode"], orientation=diode)
    paths.append({"target": label, "row": row, "col": col, "diode": diode,
                  "address": cell, "code": spec["keys"][label]["code"]})

  # With a key open, a ghost exists iff a conducting path reaches its programmed cell
  # through other closed switches. The shortest simple path is a minimum witness.
  ghost = {}
  for address, label in sorted(positions.items()):
    r, c = rows[address[0]], cols[address[1]]
    start, end = (c, r) if direction == "col-row" else (r, c)
    witness = path(graph, start, end, label)
    if witness is not None:
      ghost[label] = witness
    review.measure("K-GHOST", label, "chord", int(witness is not None and len(witness) <= spec["rollover"]), 0,
                   detail={"pressed": witness, "from": start, "to": end, "limit": spec["rollover"]})

  debounce, settle = firmware["debounce_ms"], firmware["settle_us"]
  require(type(debounce) is int and type(settle) is int, "时序参数必须是整数")
  number(debounce, "debounce_ms", minimum=0, maximum=100)
  number(settle, "settle_us", minimum=0, maximum=1000)
  timing = spec["timing"]
  outputs = rows if direction == "col-row" else cols
  period_us = timing["overhead_us"] + len(outputs) * (settle + timing["read_us"])
  # The model starts at the last stable contact and ends at the next scheduled USB opportunity.
  latency = (1 + ceil(debounce * 1000 / period_us)) * period_us / 1000 + timing["usb_ms"] + timing["jitter_ms"]
  review.measure("K-SETTLE", "MCU", "scan", settle, timing["min_settle_us"])
  review.measure("K-BOUNCE", "MCU", "scan", debounce, timing["bounce_ms"])
  review.measure("K-DELAY", "MCU", "scan", latency, timing["max_ms"],
                 detail={"period_us": period_us, "outputs": outputs})
  review.metrics["latency_ms"] = latency
  review.facts["scan"] = dict(direction=direction, rows=rows, cols=cols, nets=paths, ghosts=ghost,
                              debounce_ms=debounce, settle_us=settle, period_us=period_us,
                              debounce_policy="per-key deferred", delay_ms=latency)
