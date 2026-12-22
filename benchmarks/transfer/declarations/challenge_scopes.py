"""Generate independent conflicts and harmless supplements around exact tables and annual targets."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from contradictions import HOME, DOUBLE, stress  # noqa: E402
from regrade import file_sha, write, check  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from intake import digest  # noqa: E402


def extra(kind):
  if kind == "reserve":
    for main, measure, qty in product(
      ("本工程的全部IT设备", "项目机架合并", "本项目机柜全体", "本期数据柜"),
      ("额定负荷最大为", "合并额定容量仅为", "可确认的总有功不到", "实际装机总额为"),
      ("９００Ｗ", "二千瓦", "0.7 kW", "零点一兆瓦", "0.6ＫＷ", "8.85e-5MW"),
    ):
      yield False, main + measure + qty + "。"
    for item, verb in product(
      ("表列的全部 UPS 电源", "上述设备", "全部机架", "UPS主机"),
      ("均被取消", "已全数撤走", "一律不可用", "全部移出本期范围", "实际数量为零"),
    ):
      yield False, item + verb + "。"
  if kind == "recovery":
    for item, verb, qty in product(
      ("全年余热", "本项目年可回收热能", "余热年利用量", "该站年度热回收总量"),
      ("能量不高于", "本次确认仅为", "最大供应能力为"),
      ("0.3MJ", "一千焦", "零万千瓦时", "0 GJ", "1.1e1kWh"),
    ):
      yield False, item + verb + qty + "。"
  for what, verb in product(
    ("本批复列举的数值", "以上资料", "原文数据", "上述指标"),
    ("未获确认", "悉数撤回", "仅为示意", "不得据此设计", "均有误"),
  ):
    yield False, what + verb + "。"
  for device, output in product(
    ("冷却塔", "水泵", "风机", "光伏系统", "柴油机", "变压器"), ("年用电量51MWh", "铭牌功率120kW", "一台计划备用")
  ):
    yield True, device + output + "。"


def execute(reader):
  counts = Counter()
  groups = {}
  for variant, kind, base in (
    ("printed", "reserve", stress.POWER),
    ("computed", "reserve", DOUBLE),
    ("annual", "recovery", stress.HEAT),
  ):
    for n, (good, sentence) in enumerate(extra(kind)):
      for pos, proof in (("end", base + "\n" + sentence), ("pre", sentence + "\n" + base)):
        text = (stress.TITLE + proof).encode()
        try:
          got = reader(text)["claims"][kind].get("observed")
        except Outside:
          got = None
        key = f"{variant}/{pos}/{n}"
        ok = stress.EXPECTED[kind] if good else None
        tag = ("accept" if good else "withhold") if got == ok else ("false_accept" if got else "false_reject")
        counts[tag] += 1
        groups[key] = dict(source=digest(text), outcome=tag)
  return dict(counts=dict(counts), details=groups)


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("pin")
  a.add_argument("out", type=Path)
  args = a.parse_args()
  from consistency import read

  check(not args.out.exists() and file_sha(HOME / "consistency.py") == args.pin, "Expected a frozen reader")
  result = execute(read)
  write(args.out, dict(reader=args.pin, generator=file_sha(Path(__file__)), **result))
  print(result["counts"], file_sha(args.out))
