"""Check unconsumed, potentially competing claims across the document before issuing any study."""

from __future__ import annotations
from collections import Counter
from copy import deepcopy
import re
import unicodedata
from pathlib import Path

import brief
from declarations import supplement
from intake import digest, file_sha
from texsys.environments.contracts import require, Outside
from texsys.evidence import canonical_json_digest as fingerprint

SCOPE = "texsys.notice.consistency/1"
NEGATIVE = re.compile(
  r"取消|否认|撤(?:出|下|走|回|销|除)|拆除|移(?:出|除)|不(?:能|具备|回收|属于|适用|采用|建设|可用|存在|正确|予|得|应|含)|"
  r"未(?:核|获|经|投|确|设|建|装|安|列|含)|尚未|没有|不实|失效|无效|停(?:止|用)|作废|不纳入|无(?:此|法|能)|"
  r"反例|设想|示意|非本期|假定|规划值|仅作|仅为(?:远期|备|参考|样|假)|有误|数量为零|全部报废"
)
COLLECTIVE = re.compile(
  r"(?:以上|上(?:列|述)|所有|本次|本期|本工程|整套|原文|本批复|全部|所列|此处|该|本)(?:的)?(?:[\w]{0,8})?(?:数据|数值|指标|设备|参数|建设内容|表|资料|项目)"
)
TECH = re.compile(r"机柜|机架|数据柜|服务器柜|IT(?:设备|额定|负荷|总)|不间断电源|UPS|表列设备", re.I)
THERMAL = re.compile(r"余热|回收热|热回收|回收能力|年可回收|废热|供热(?:能力|量)")
WATT = re.compile(
  r"(?:[0-9零〇一二两三四五六七八九十百千万亿点半.])(?:[kMg]?W(?![hA-Za-z])|[千兆吉]?瓦(?!时)|[kMg]?VA(?![A-Za-z])|[千兆]?伏安)",
  re.I,
)
ALTERNATE = re.compile(
  r"变压器|发电机|柴油机|光伏|冷水机|制冷量|配电箱|冷量分配|水泵|热泵|冷却塔|风机|辅助设备|冷冻机|压缩机"
)
QUANTITY = re.compile(
  r"[零〇一二两三四五六七八九十百千万亿0-9]+(?:个|台|组|面|套)(?!标准)(?:[\w.]{0,16})(?:机柜|机架|服务器柜|数据柜|后备电源)"
)
SCOPE_CHANGE = re.compile(
  r"预留|备用|共用|暂定|替换|替代|另(?:有|加|设|配)|增(?:加|配|补|设|装)|限额|另计|不超|上限|最多|下降|仅为|改造|拆除|扩建|未安装"
)
AMOUNT = re.compile(
  r"总(?:容|装|有功|计|负|量|功|耗|额)|合计|共计|累计|另一|合并|总共|最大|限于|计入|实际(?:数量|功率)|额定负荷"
)
RATING = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(千瓦|兆瓦|kW|MW|瓦|W)")
DENSITY = re.compile(r"功率密度|高功率|机柜间|机柜选用|气流组织|冷却方案")
SPLIT = re.compile(r"[。;；!?！？\n]+")


def consume(lines, receipts):
  """Replace exactly the consumed clauses, not whole lines that may carry a second claim."""
  mapping = {z.index: z for z in lines}
  coverage = {}
  for refs in receipts.values():
    if refs is None or isinstance(refs, str):
      continue
    for ref in refs if isinstance(refs, list) else [refs]:
      z = mapping[ref["line"]]
      a, b = ref["normalized_span"]
      require(
        z.sha == ref["sha"] and 0 <= a < b <= len(z.text) and digest(z.text[a:b].encode()) == ref["claim"],
        "unbound_scope_reference",
      )
      coverage.setdefault(z.index, []).append((a, b))
  for sentence_line in lines:
    start = 0
    residue = []
    for a, b in sorted(coverage.get(sentence_line.index, [])):
      require(start <= a, "overlapping_evidence")
      residue.extend([sentence_line.text[start:a], "□"])
      start = b
    residue.append(sentence_line.text[start:])
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", "".join(residue)))
    for sentence in SPLIT.split(text):
      if sentence:
        yield sentence_line.index, sentence


def conflicting_clauses(text):
  # Coordinate clauses often describe several physical systems in one sentence.
  active = False
  for clause in re.split(r"[,，:：]", text):
    if TECH.search(clause):
      active = True
    elif ALTERNATE.search(clause) or re.search(
      r"(?:运行|优化|减少|降低|避免).{0,22}(?:耗能|消耗|效率|热量|冷量|损失)", clause
    ):
      active = False
    if active and (NEGATIVE.search(clause) or SCOPE_CHANGE.search(clause)):
      return True
  return False


def scope_check(lines, name, claim):
  roles = Counter()
  trace = []
  rates = {x["w"] for x in claim["observed"].get("racks", [])}
  for line, text in consume(lines, claim["evidence"]):
    if NEGATIVE.search(text) and COLLECTIVE.search(text):
      raise Outside("collective_conflict")
    label = "other"
    if name == "recovery":
      require(not THERMAL.search(text), "further_heat_claim")
      if "□" in text:
        require(not NEGATIVE.search(text), "qualified_target")
        require(not re.search(brief.ENERGY, text), "unbound_heat_quantity")
        label = "heat_duty"
    else:
      present = TECH.search(text)
      power = list(WATT.finditer(text))
      if present:
        require(not conflicting_clauses(text), "inconsistent_scope")
      require(not QUANTITY.search(text), "unexplained_count")
      if power:
        if not present and ALTERNATE.search(text):
          require(not re.search(r"总计|合计|额定总|IT负荷|总装机规模", text), "unresolved_mixed_total")
          label = "separate_equipment"
        else:
          # Only accept repeated per-rack ratings in an explicit cooling description, never an aggregate.
          nums = list(RATING.finditer(text))
          require(
            present
            and DENSITY.search(text)
            and not AMOUNT.search(text)
            and len(nums) == len(power)
            and all(brief.quantity(m[1], m[2], 10**7) in rates for m in nums),
            "unexplained_power",
          )
          label = "known_ratings"
      elif present:
        require(
          not (AMOUNT.search(text) and re.search(r"[0-9零〇一二两三四五六七八九十]", text)), "unresolved_quantity"
        )
        label = "qualitative_claim"
    trace.append([line, digest(text.encode()), label])
    roles[label] += 1
  return dict(segments=len(trace), roles=dict(roles), binding=fingerprint(trace))


def read(raw):
  initial, _ = supplement(raw)
  _, lines = brief.text_lines(raw)
  result = deepcopy(initial)
  records = {}
  for name, claim in initial["claims"].items():
    if claim["status"] != "pass":
      continue
    try:
      records[name] = scope_check(lines, name, claim)
    except Outside as exc:
      result["claims"][name] = dict(status="indeterminate", reason=str(exc))
      records[name] = dict(blocker=str(exc))
  result["admission"] = dict(
    format=SCOPE,
    source=initial["source"],
    previous=fingerprint(initial),
    policy=file_sha(Path(__file__)),
    review=records,
  )
  return result
