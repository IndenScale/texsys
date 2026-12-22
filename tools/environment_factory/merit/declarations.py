"""Closed, concordant itemizations with no printed active-power total. Never override a stated total."""

from __future__ import annotations
from collections import Counter
import re
import brief
from texsys.environments.contracts import require, Outside

ENVELOPE = re.compile(
  r"(?:[一二三四五六七八九十]+、)?(?:本?项目)?(?:拟)?(?:建设|设置|配置|部署|安装|共设|规划建设)(?:共计|合计)?$"
)
SEPARATOR = re.compile(r"(?:[,，、]|以及|及|和|与)")
END = re.compile(r"(?:[，,](?:折合(?:约|为)?[\d.]+个标准机[架柜]|建成|经测算|液冷方式|总算力).*)?$")
RAW_TOTAL = re.compile(
  r"(?:功率|功耗|容量|负载|负荷|装机|合计|总计|规模|共计|总共).{0,16}?(?:[0-9]+(?:\.[0-9]+)?)(?:kW|千瓦|兆瓦|MW)(?![时h])",
  re.I,
)
CONDITION = re.compile(r"UPS|不间断电源", re.I)
MENTION = re.compile(
  r"(?:备用|共用|原有|目前|尚未|分期|缺失|拆除|另有|调整|预留|修改|其中|调整|未配|台|套|电压|容量|功率|[0-9]\s*[个组]|[0-9]\s*[伏瓦]|[千兆]伏安|kVA|兆瓦|千瓦|kW)",
  re.I,
)
TOPOLOGY = re.compile(r"(?:供电|配电|容错|系统|不间断电源|负载|电力|电源|冗余)")
INVENTORY = re.compile(
  r"(?:[0-9零一二三四五六七八九十百千万]+(?:个|台|面|组).{0,15}机柜|机柜.{0,16}(?:数量|额定|增减|变更|计入|台数|[0-9]+[个台面])|(?:另有|另设|预留|备用|现有|未列).{0,20}机柜)"
)


def auxiliary(line):
  if not CONDITION.search(line):
    return
  # Only explicitly qualitative clauses can coexist with the single rated inventory.
  for clause in re.split(r"[。；;]", line):
    if CONDITION.search(clause):
      require(TOPOLOGY.search(clause) and not MENTION.search(clause), "secondary_power_claim")


def itemized(lines):
  headings = [z for z in lines if re.search(r"主要(?:用能)?设备[：:]", z.text)]
  main = [z for z in lines if brief.BOARD.search(z.text)]
  require(len(main) == len(headings) == 1 and main != headings, "two_exact_itemizations_required")
  a, b = main[0], headings[0]
  require(brief.entire_schedule(b.text), "unclosed_schedule")
  require(not brief.REJECT.search(a.text) and not brief.REJECT.search(b.text), "inactive_scope")
  # The fallback must not reinterpret a conflicting physical count, a total, or a further quantity.
  require("物理机柜" not in a.text and not CONDITION.search(a.text), "further_declared_inventory")
  for z in lines:
    if z == b:
      continue
    if z != a:
      auxiliary(z.text)
    for sentence in re.split(r"[。；;]", z.text):
      require(not brief.TOTAL.search(sentence), "printed_total_requires_primary_parser")
      if ("机柜" in sentence or "IT" in sentence or "总负荷" in sentence) and not brief.BOARD.search(sentence):
        require(not RAW_TOTAL.search(sentence), "other_power_total")
      if not brief.BOARD.search(sentence):
        require(not INVENTORY.search(sentence), "additional_rack_quantity")
  items = list(brief.BOARD.finditer(a.text))
  table = list(brief.DETAIL.finditer(b.text))
  devices = list(brief.UPS.finditer(b.text))
  require(1 <= len(items) == len(table) <= 8 and 1 <= len(devices) <= 8, "missing_items")
  start = max(a.text.rfind(c, 0, items[0].start()) for c in "。;；") + 1
  end = min([i for c in "。;；" if (i := a.text.find(c, items[-1].end())) >= 0] + [len(a.text)])
  require(ENVELOPE.fullmatch(a.text[start : items[0].start()]), "unqualified_scope_required")
  require(
    all(SEPARATOR.fullmatch(a.text[x.end() : y.start()]) for x, y in zip(items, items[1:])), "non_contiguous_quantity"
  )
  suffix = a.text[items[-1].end() : end]
  require(
    END.fullmatch(suffix)
    and not re.search(
      r"(?:功率|总量|合计|上限|实际|预留|附加|另有|千瓦|kW|MW|增加|最高|额定|[0-9]台|[0-9]套|[0-9]面)", suffix, re.I
    ),
    "ambiguous_followup",
  )
  require("机柜" not in re.sub(r"个标准机柜", "", suffix), "unmatched_rack")
  x = [brief.rack_info(m, False) for m in items]
  y = [brief.rack_info(m, True) for m in table]
  require(Counter(x) == Counter(y) and len(set(t[1:] for t in y)) == len(y), "tier_mismatch")
  total = sum(n * w for n, w, _ in x)
  require(total == sum(n * w for n, w, _ in y) and sum(n for n, _, _ in x) <= 10000, "aggregate_mismatch")
  stock = [dict(count=int(m[1]), va=brief.quantity(m[2], m[3], 10**8)) for m in devices]
  require(2 <= sum(v["count"] for v in stock) <= 96, "unsupported_inventory_scale")
  observed = dict(racks=[dict(count=n, w=w, cooling=k) for n, w, k in y], total_w=total, ups=stock)
  trace = dict(
    prose=[a.cite(m) for m in items],
    schedule=[b.cite(m) for m in table],
    supplies=[b.cite(m) for m in devices],
    total=None,
    count=[],
    derivation="dot(count, active_w) verified on two lists",
  )
  return dict(status="pass", observed=observed, evidence=trace)


def supplement(raw):
  prior = brief.read(raw)
  claim = prior["claims"]["reserve"]
  if claim["status"] == "pass":
    return prior, False
  _, lines = brief.text_lines(raw)
  try:
    other = itemized(lines)
  except Outside as exc:
    claim["supplement"] = str(exc)
    return prior, False
  prior["claims"]["reserve"] = other
  return prior, True
