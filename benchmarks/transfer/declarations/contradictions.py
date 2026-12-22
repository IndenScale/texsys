"""Perturb claims surrounding a valid target. Crucially, the matched text and all table rows are left intact."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HOME = HERE.parents[2] / "tools/environment_factory/merit"
sys.path[:0] = [str(HOME), str(HERE)]
import regrade  # noqa: E402
from regrade import check, file_sha, write, fingerprint  # noqa: E402
from declarations import supplement  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from intake import digest  # noqa: E402
import stress  # noqa: E402

DOUBLE = "项目建设5个20千瓦液冷机柜、3个10千瓦风冷机柜。\n" + stress.LIST

ACTIVE = (
  "IT机柜额定总负荷不超过0.005兆瓦。",
  "该项目的机柜总功率相当于0.08MW。",
  "总装机规模300千瓦。",
  "合计负载100000W。",
  "全项目全部机柜的用电总功率是三百千瓦。",
  "机柜功耗总计仅为5000瓦。",
  "机柜额定总功率仅为0.015ＭＷ。",
  "总计０.００１兆瓦。",
  "本项目设计IT总功耗为0.001MW。",
  "全部机柜共计约100KW。",
  "另有一台UPS供电系统。",
  "UPS没有供电能力。",
  "不间断电源未安装。",
  "UPS额定容量不足1kVA。",
  "机房UPS系统不采用。",
  "UPS系统仅备用。",
  "全部UPS已停用。",
  "UPS供电仅为远期规划。",
  "本期完全没有机柜。",
  "另有三台风冷机柜待安装。",
  "另有32台10千瓦风冷机柜。",
  "新增备用供电单元20kVA。",
  "另配1台10kVA后备电源。",
  "以上机柜数据不予采信。",
  "设备表中全部机柜都未建设。",
  "设备表的UPS已拆除。",
)
HEAT = (
  "项目全年不回收余热。",
  "本项目年回收余热上限1吉焦。",
  "可回收余热全年合计20GJ。",
  "实际年余热的回收能力仅为1MJ。",
  "项目的余热回收量上限为1千焦耳。",
  "本期未设置余热系统。",
  "年余热回收总能量不超过3万千瓦时。",
  "余热利用项目已经取消。",
  "项目不具备回收余热的条件。",
  "上述余热参数不予采信。",
  "全年回收能力仅为一吉焦。",
  "余热回收设施仅为设想。",
)
COMMON = (
  "以上给出的数据均不正确。",
  "上述数据是反例。",
  "上述数据尚未确认。",
  "所列参数不应采用。",
  "该表内容仅作示意。",
  "该项目已取消。",
  "上述建设内容仅为设想。",
  "项目已被撤回。",
)
NEUTRAL = (
  "预计年消耗电量200万千瓦时。",
  "项目预计2027年建成。",
  "冷站采用高效水冷设备。",
  "采用2台额定制冷量1200千瓦的冷水机组。",
  "冷却塔配置变频风机。",
  "项目年购电19000kWh。",
  "项目光伏装机容量800kW。",
  "本项目拟安装3台制冷量400千瓦的冷水机组。",
)


def mutations(base, kind):
  for family, statements, yes in (
    ("target", ACTIVE if kind == "reserve" else HEAT, False),
    ("common", COMMON, False),
    ("unrelated", NEUTRAL, True),
  ):
    for i, test in enumerate(statements):
      for place, mod in [
        ("tail", base + "\n" + test),
        ("prior", test + "\n" + base),
        ("attached", base.replace("。", "。" + test, 1)),
      ]:
        yield f"{family}.{i}.{place}", mod, yes


def assess(reader):
  rows = {}
  totals = Counter()

  def apply(key, full, kind, expected):
    data = full.encode()
    try:
      item = reader(data)["claims"][kind]
      good = item.get("observed")
      reason = item.get("reason")
    except Outside as exc:
      good = None
      reason = str(exc)
    label = ("accepted" if good else "withheld") if good == expected else "false_accept" if good else "false_reject"
    check(key not in rows, "Duplicate mutation identity")
    rows[key] = dict(source=digest(data), outcome=label, reason=reason)
    totals[label] += 1

  for kind, name, content, original in stress.examples():
    apply("prior/" + kind + "/" + name, content, kind, original)
  for group, kind, base in (
    ("computed", "reserve", DOUBLE),
    ("printed", "reserve", stress.POWER),
    ("year", "recovery", stress.HEAT),
  ):
    for key, item, yes in mutations(base, kind):
      apply(group + "/" + key, stress.TITLE + item, kind, stress.EXPECTED[kind] if yes else None)
  return dict(counts=dict(totals), probes=rows)


def source_check(work, reader):
  items = {}
  counts = Counter()
  for path in sorted((work / "indexed").glob("*/*.raw")):
    text = path.read_text()
    data = supplement(path.read_bytes())[0]
    for k, claim in data["claims"].items():
      if claim["status"] != "pass":
        continue
      key = path.stem + "/" + k
      classes = Counter()
      for i, phrase in enumerate((*COMMON, *(ACTIVE if k == "reserve" else HEAT), *NEUTRAL)):
        shifted = (text + "\n" + phrase).encode()
        try:
          tested = reader(shifted)["claims"][k].get("observed")
        except Outside:
          tested = None
        want = claim["observed"] if phrase in NEUTRAL else None
        label = (
          ("accepted" if want else "withheld") if tested == want else ("false_accept" if tested else "false_reject")
        )
        classes[label] += 1
      items[key] = dict(source=file_sha(path), classes=dict(classes))
      counts.update(classes)
  return dict(inputs=items, counts=dict(counts))


def original(raw):
  return supplement(raw)[0]


def main(work, out, version):
  check(not out.exists(), "Preserve the first run")
  reader = original
  if version == "guarded":
    from consistency import read

    reader = read
  row = dict(
    protocol=file_sha(Path(__file__)),
    version=version,
    engine=fingerprint(regrade.freeze()),
    legacy=file_sha(HERE / "stress.py"),
    synthetic=assess(reader),
    replicas=source_check(work, reader),
  )
  if version == "guarded":
    row["gate"] = file_sha(HOME / "consistency.py")
  write(out, row)
  print(row["synthetic"]["counts"], row["replicas"]["counts"], file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--version", choices=["original", "guarded"], default="original")
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve(), a.version)
