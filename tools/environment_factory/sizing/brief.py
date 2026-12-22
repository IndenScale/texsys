"""Capture exact assertions with unit and line receipts. No project names, site codes or model predictions."""

from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from intake import digest
from texsys.environments.contracts import Outside, require

COUNT = r"[1-9][0-9]{0,5}"
NUM = r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,6})?"
COLD = r"(?:风冷|液冷)"
POWER = r"(?:千瓦|kW|兆瓦|MW|瓦|W)"
APPARENT = r"(?:千伏安|kVA|兆伏安|MVA|伏安|VA)"
ENERGY = r"(?:万吉焦|吉焦耳?|GJ|兆焦耳?|MJ|千焦耳?|kJ|万千瓦时|千瓦时|kWh|MWh)"
SCALE = {
  k: n
  for k, n in [
    ("千瓦", 1000),
    ("kW", 1000),
    ("兆瓦", 10**6),
    ("MW", 10**6),
    ("瓦", 1),
    ("W", 1),
    ("千伏安", 1000),
    ("kVA", 1000),
    ("兆伏安", 10**6),
    ("MVA", 10**6),
    ("伏安", 1),
    ("VA", 1),
    ("万吉焦", 10**10),
    ("吉焦", 10**6),
    ("吉焦耳", 10**6),
    ("GJ", 10**6),
    ("兆焦", 1000),
    ("兆焦耳", 1000),
    ("MJ", 1000),
    ("千焦", 1),
    ("千焦耳", 1),
    ("kJ", 1),
    ("万千瓦时", 36_000_000),
    ("千瓦时", 3600),
    ("kWh", 3600),
    ("MWh", 3_600_000),
  ]
}
BOUNDARY = r"(?=$|[，。、：；,;）)！])"
EXACT = r"(?<![+−\-~<>0-9.约余超至或到近均为达每])"
TITLE = re.compile(r"(?:#\s*)?[^，。:：()（）]{0,48}关于.{1,220}节能.{0,28}审查意见[。]?")
HEAT = re.compile(
  rf"(?:本?项目)?(?:建成(?:后|运行后)[，,]?)?年余热回收能力(?:达到|达|为|不低于)?({NUM})({ENERGY}){BOUNDARY}"
)
BOARD = re.compile(rf"{EXACT}({COUNT})(?:个|台|面)({NUM})({POWER})({COLD})机柜")
DETAIL = re.compile(rf"{EXACT}({COUNT})(?:个|台|面)({COLD})机柜[（(](?:额定)?功率(?:为)?({NUM})({POWER}){BOUNDARY}")
UPS = re.compile(
  rf"{EXACT}({COUNT})(?:台|套)UPS(?:主机|电源)?[（(](?:额定)?(?:容量|功率)?(?:为)?({NUM})({APPARENT}){BOUNDARY}"
)
TOTAL = re.compile(rf"(?:合计|总功率(?:为)?|总装机功率(?:为)?)({NUM})({POWER}){BOUNDARY}")
PHYSICAL = re.compile(rf"{EXACT}({COUNT})个物理机柜")
REJECT = re.compile(
  r"(?:变更为|作废|失效|不再|撤销|取消|失真|已废止|更正为|不属实|弃用|仅举例|仅供参考|调减|调增|由原|原有|既有|共计约|改为|折减|备选|估算|例如|参考值|目标值)"
)
TRANS = str.maketrans("０１２３４５６７８９．", "0123456789.")


# Avoid attributing examples, retractions, or an earlier revision to the declared scope.
UNCERTAIN = re.compile(
  r"撤回|撤销|失效|作废|废止|已取消|终止建设|不再建设|更正|修正为|标注有误|误填|错误|勘误|示例|举例|假设|非正式|不适用|不成立|不可信|未经核实|待核实|(?:数值|单位|数据|指标|参数).{0,12}(?:待定|有误|不实|无效)|以(?:另行|新|最新|变更|更改|修改).{0,12}为准"
)
# Each selectable line must be a complete inventory of rated items, with at most an efficiency class annotation.
NOTE = re.compile(r"(?:[，,、][1-9]级能效)?[）)]")
REGISTER = re.compile(r"(?:[（(][一二三四五六七八九十0-9]+[）)])?主要(?:用能)?设备[：:](?P<rows>.+?)[。;；]?")
EXTRA = re.compile(
  r"UPS|不间断电源|[0-9](个|台|面)[^。，；]{0,25}机柜|机柜[^。；]{0,32}(?:变更|数量|新增|调减|计入|另设|额定|台数)|(?:另有|另设|预留|备用|本次|未列)[^。；]{0,30}机柜",
  re.I,
)
PURPOSE = re.compile(r"(?:[，,](?:供|提供|用于|可供|可用于|全部供|除供|可向|满足)[^；。]{1,180})?")


def entire_schedule(line):
  match = REGISTER.fullmatch(line)
  if not match:
    return False
  remaining = match["rows"]
  i = 0
  while i < len(remaining):
    entry = DETAIL.match(remaining, i) or UPS.match(remaining, i)
    if entry is None:
      return False
    annotation = NOTE.match(remaining, entry.end())
    if annotation is None:
      return False
    i = annotation.end()
    if i == len(remaining):
      return True
    separator = re.compile(r"[，、,]|和|及").match(remaining, i)
    if not separator:
      return False
    i = separator.end()
  return False


@dataclass(frozen=True)
class Line:
  index: int
  sha: str
  text: str

  def cite(self, matched=None):
    where = dict(line=self.index, sha=self.sha)
    if matched:
      where["normalized_span"] = list(matched.span())
      where["claim"] = digest(matched[0].encode())
    return where


def quantity(v, u, limit):
  exact = Decimal(v) * SCALE[u]
  require(exact == exact.to_integral_exact() and 0 < exact <= limit, "quantity_out_of_range_or_precision")
  return int(exact)


def text_lines(raw):
  require(32 <= len(raw) <= 2_000_000, "text_size")
  try:
    s = raw.decode("utf-8-sig")
  except UnicodeError as exc:
    raise Outside("text_encoding") from exc
  require(
    "\0" not in s and not any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\r\n\t" for c in s),
    "ambiguous_control",
  )
  lines = []
  for n, v in enumerate(s.splitlines(), 1):
    require(n <= 20000 and len(v) <= 16384, "line_limits")
    val = re.sub(r"[ \t\u3000]+", " ", v.strip().translate(TRANS))
    # Spaces can separate a quantity from a unit, never concatenate two numeric tokens.
    val = re.sub(r"(?<![0-9.]) | (?![0-9.])", "", val)
    if val:
      lines.append(Line(n, digest(v.encode()), val))
  headings = [line for line in lines if TITLE.fullmatch(line.text)]
  require(len(headings) == 1, "missing_or_ambiguous_subject")
  header = headings[0]
  require(not any(UNCERTAIN.search(z.text) for z in lines if z.index >= header.index), "uncertain_scope_or_revision")
  body = [z for z in lines if z.index > header.index]
  require(
    body
    and not any(
      re.search(
        r"(?:撤回|撤销|作废|失效|修订|废止|更正)(?:本|上述|该|此|原)?(?:项目|公告|文件|批复|审查意见|数据|指标|内容|数值)",
        z.text,
      )
      for z in body
    ),
    "uncertain_revision",
  )
  return header, body


def heat(lines):
  hits = []
  for z in lines:
    if "余热回收能力" not in z.text:
      continue
    segments = list(re.finditer(r"[^。；;]+", z.text))
    for seg in segments:
      s = seg[0]
      if "余热回收能力" not in s:
        continue
      m = HEAT.match(s)
      require(
        m is not None
        and s.count("余热回收能力") == 1
        and PURPOSE.fullmatch(s[m.end() :])
        and not REJECT.search(s)
        and not re.search(r"(?:其中|但|尚未|不具备|或者|并非|增量|预计|不含|上限|曾|过去|可达|不能|未达到)", s),
        "ambiguous_annual_recovery",
      )
      proof = z.cite(m)
      proof["normalized_span"] = [seg.start() + v for v in proof["normalized_span"]]
      proof["unit"] = m[2]
      hits.append((quantity(m[1], m[2], 10**13), proof))
  require(hits, "no_annual_recovery_value")
  require(len(hits) == 1, "multiple_recovery_targets")
  return dict(target_kj=hits[0][0]), dict(annual=hits[0][1])


def rack_info(m, listing):
  n, kw, unit, c = (m[1], m[3], m[4], m[2]) if listing else m.groups()
  require(m[0].endswith("机柜") or listing, "unsupported_rack")
  return int(n), quantity(kw, unit, 10**7), {"风冷": "air", "液冷": "liquid"}[c]


def pair(lines):
  sections = [
    z for z in lines if re.search(r"主要(?:用能)?设备[：:]", z.text) and ("机柜" in z.text or "UPS" in z.text)
  ]
  scope = [z for z in lines if BOARD.search(z.text)]
  require(len(sections) == 1, "missing_or_ambiguous_equipment_schedule")
  require(len(scope) == 1, "missing_or_ambiguous_rack_scope")
  a, b = scope[0], sections[0]
  require(a != b, "no_independent_statement")
  require(entire_schedule(b.text), "incomplete_or_qualified_schedule")
  require(not re.search(r"拆除|停用|停止|备用|预留|变更|迁出|原方案", a.text), "inventory_out_of_scope")
  for line in (a, b):
    require(
      not REJECT.search(line.text)
      and not re.search(
        r"(?:[约近超达至]\d+(?:个|台|面)(?!标准机架)|备用UPS|含备用|部分投运|分期建设|不含UPS|二选一|最高|共用UPS|[0-9]至[0-9]|[0-9][~～—-][0-9])",
        line.text,
      ),
      "qualified_schedule",
    )
    require(not re.search(r"[0-9][,， ]\d{3}(?:[个台面千]|[kM]?[VW])", line.text), "ambiguous_number")
  for line in lines:
    if line in (a, b):
      continue
    require(
      not (BOARD.search(line.text) or DETAIL.search(line.text) or EXTRA.search(line.text)), "extra_scoped_inventory"
    )
  table = list(DETAIL.finditer(b.text))
  prose = list(BOARD.finditer(a.text))
  machines = list(UPS.finditer(b.text))
  require(1 <= len(table) <= 8 and 1 <= len(machines) <= 8, "missing_or_oversized_equipment")
  require(len(machines) == b.text.upper().count("UPS") and not re.search(r"[0-9](?:台|套)UPS", a.text), "partial_ups")
  require(
    len(table) == b.text.count("机柜") and len(prose) + a.text.count("物理机柜") == a.text.count("机柜"),
    "partial_rack_inventory",
  )
  require(all(re.search(r"^(?:[，、。]|和|以及|及|,|；|;|$)", a.text[m.end() :]) for m in prose), "unbound_rack")
  detail = [rack_info(m, True) for m in table]
  alternate = [rack_info(m, False) for m in prose]
  require(Counter(detail) == Counter(alternate), "inconsistent_rack_schedules")
  require(len(set(t[1:] for t in detail)) == len(detail), "ambiguous_tier_identity")
  total = sum(n * w for n, w, k in detail)
  count = sum(n for n, w, k in detail)
  exact = list(TOTAL.finditer(a.text))
  require(len(exact) == 1 and quantity(exact[0][1], exact[0][2], 10**11) == total, "rack_watt_balance")
  measure = list(PHYSICAL.finditer(a.text))
  require(
    len(measure) == a.text.count("物理机柜") <= 1 and all(int(m[1]) == count for m in measure), "rack_count_balance"
  )
  groups = [dict(count=int(m[1]), va=quantity(m[2], m[3], 10**8)) for m in machines]
  require(2 <= sum(t["count"] for t in groups) <= 96 and 1 <= count <= 10000, "unsupported_inventory_scale")
  data = dict(racks=[dict(count=n, w=w, cooling=k) for n, w, k in detail], total_w=total, ups=groups)
  trace = dict(
    prose=[a.cite(m) for m in prose],
    schedule=[b.cite(m) for m in table],
    supplies=[b.cite(m) for m in machines],
    total=a.cite(exact[0]),
    count=[a.cite(m) for m in measure],
  )
  return data, trace


def read(raw):
  header, lines = text_lines(raw)
  output = {}
  for name, fn in [("recovery", heat), ("reserve", pair)]:
    try:
      data, evidence = fn(lines)
      output[name] = dict(status="pass", observed=data, evidence=evidence)
    except Outside as exc:
      output[name] = dict(status="indeterminate", reason=str(exc))
  return dict(source=digest(raw), subject=header.cite(), claims=output)
