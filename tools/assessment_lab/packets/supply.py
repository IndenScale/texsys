"""Aligned drawings, schedules, calculations and trace receipts from re-evaluated assignments."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
import csv
from io import StringIO, BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo, BadZipFile
from xml.etree import ElementTree
from urllib.parse import quote
import re

from records import ROOT, read_study_data, project, require, encode, fingerprint, HERE
from mapping import FAMILY, RULE, UNITS, METHOD
from drawing import render
from intake import digest, file_sha, write


def safe(value):
  if isinstance(value, str):
    if any(ord(c) < 32 for c in value) or re.match(r"[\s\u200b\ufeff]*[-+=@＝＋－＠]", value):
      return "'" + value.replace("\r", " ").replace("\n", " ").replace("\t", " ")
  return value


def spreadsheet(rows):
  buffer = StringIO(newline="")
  w = csv.writer(buffer, lineterminator="\r\n")
  for row in rows:
    w.writerow([safe(v) for v in row])
  return buffer.getvalue().encode("utf-8-sig")


def md(value):
  return re.sub(r"([\\`|*_\[\]<>#])", r"\\\1", " ".join(str(value).split()))


def note(packet):
  proof = packet["proof"]
  title, measure, unit, scope = FAMILY[packet["family"]]
  states = packet["assessments"]
  answer = states["best"]
  seed = states["initial"]
  material = packet["source"]
  lineage = material["lineage"]
  trace = material["evidence"]
  lines = [
    "# " + title + " · " + md(packet["label"]),
    "",
    f"对象 `{packet['key']}`　｜　等价类 `{packet['equivalent']}`",
    "",
    scope,
    "",
    "## 方案与工况",
    "",
    *["- " + text for text in packet["calculations"]],
    "",
    "## 目标与比较",
    "",
    f"最小化{measure}，按{unit}计。采用{METHOD[proof['method']]}，得到模型内下界 {proof['lower']}。",
    "",
    "| 方案 | 硬约束 | " + measure + " |",
    "| --- | --- | ---: |",
  ]
  for name, which in (
    ("当前", "best"),
    ("生成基线", "reference"),
    ("替代", "alternative"),
    ("初始缺陷", "initial"),
    ("冻结程序", "program"),
  ):
    state = states.get(which)
    status = {
      "pass": "通过",
      "fail": "未通过",
      "error": "出错",
      "indeterminate": "无法判定",
      "action_error": "程序无有效输出",
    }[state["status"] if state else packet["program"]["status"]]
    v = state["quality"]["value"] if state and state.get("quality") else "—"
    lines.append(f"| {name} | {status} | {v} |")
  lines += ["", "同一方案可能在多行出现。未满足硬约束的方案不参与目标排序。", "", "## 复核路径", ""]
  bad = [s for s in seed["checks"] if s["status"] != "pass"]
  if bad:
    x = bad[0]
    lines += [
      f"初始方案有 {len(bad)} 条违反项。首项为{RULE[x['rule']]}，对象 `{md(x['target'])}`，工况 `{md(x['case'])}`，实算 {x['value']}，上限 {x['limit']}，余量 {x['margin']} {UNITS[x['unit']]}。",
      "",
    ]
  elif seed["issue"]:
    lines += ["初始方案无法完成校核。" + md(seed["issue"]), ""]
  lines += [
    f"当前方案共 {len(packet['schedule'])} 条清单、{len(answer['checks'])} 条核对记录。对象号指向 [对象清单](schedule.csv)，校核号指向 [当前工况](checks.csv)。余量按上限减实算值计算。负值表示违反约束。",
    "",
    "1. 从 [方案图](sheet.svg) 与清单核对对象、数量、位置或测试帧。",
    "2. 查 [初始违反项](violations.csv) 并先复算一项。打开 [完整合约](contract.json) 可区分来源事实和题设假设。",
    "3. 用同一合约重放 [当前方案](design.json)，检查各项余量及 [证据](record.json) 中的来源位置。",
    "",
    "## 依据",
    "",
  ]
  if trace.get("claims"):
    for key, claims in trace["claims"].items():
      if not isinstance(claims, list):
        continue
      locators = sorted({i["locator"] for i in claims if isinstance(i, dict) and i.get("locator")})
      if locators:
        lines += ["- " + md(key) + "　" + "、".join("`" + md(i) + "`" for i in locators)]
  elif trace.get("files"):
    lines.extend("- `" + md(k) + "`" for k in trace["files"])
  elif trace.get("contacts"):
    lines.append(
      f"- 板级观察由 {md('、'.join(trace['interfaces']))} 交叉核对。详细位号与网络见 `record.json` 的 `source.evidence.contacts`。"
    )
  elif trace.get("readings"):
    lines += [
      "- 按提交清单的硬件单元数建题。提交信息与运行记录同属一方，不能作为设备实测。",
      "- 日志对照状态 `" + trace["comparison"] + "`。详细观测位置在 `record.json` 的 `source.evidence.rows`。",
    ]
  origin = lineage["origin"]
  if origin.startswith("https://"):
    url = quote(origin, safe=":/?&%=-._~+,#@")
    lines += ["", f"[原始资料]({url})"]
  lines += ["", "| 证据 | 指纹 |", "| --- | --- |"]
  for label, seal in [
    ("输入", lineage["seal"]),
    ("提取器", lineage["extractor"]),
    ("事实", lineage["facts"]),
    ("证据", lineage["evidence"]),
    ("合约", packet["contract"]["digest"]),
    ("方案", answer["candidate"]),
    ("复核", answer["digest"]),
  ]:
    lines.append(f"| {label} | `{seal}` |")
  return ("\n".join(lines) + "\n").encode()


def csvs(packet):
  schedule = packet["schedule"]
  observations = packet["assessments"]
  incidence = [[] for _ in observations["best"]["checks"]]
  objects = [["对象号", "对象", "数量", "单位", "位置或容量", "安排或另一端", "依据字段", "校核号"]]
  for *fields, checks in schedule:
    for idx in checks:
      incidence[idx].append(fields[0])
    objects.append([*fields, " ".join(f"C{i:04d}" for i in checks)])
  header = ["校核号", "规则", "对象", "工况", "实算", "上限", "余量", "单位", "状态", "清单号"]

  def rows(name, errors=False):
    yield header
    for i, x in enumerate(observations[name]["checks"]):
      if errors and x["status"] == "pass":
        continue
      refs = " ".join(incidence[i]) if not errors else ""
      require(errors or refs, "Observation not linked")
      yield [
        ("F" if errors else "C") + f"{i:04d}",
        RULE[x["rule"]],
        x["target"],
        x["case"],
        x["value"],
        x["limit"],
        x["margin"],
        UNITS[x["unit"]],
        x["status"],
        refs,
      ]

  return {
    "schedule.csv": spreadsheet(objects),
    "checks.csv": spreadsheet(rows("best")),
    "violations.csv": spreadsheet(rows("initial", True)),
  }


def files(packet):
  sheet = render(packet)
  obj_ids = {row[0] for row in packet["schedule"]}
  plotted = {n.attrib["data-object"] for n in ElementTree.fromstring(sheet).iter() if "data-object" in n.attrib}
  require(plotted and plotted <= obj_ids, "Drawing uses an unknown object")
  data = csvs(packet)
  data.update(
    {
      "sheet.svg": sheet.encode(),
      "calculation.md": note(packet),
      "design.json": encode(packet["simulations"]["best"]) + b"\n",
      "contract.json": encode(packet["contract"]) + b"\n",
      "record.json": encode(packet) + b"\n",
    }
  )
  return sealed(data, packet["key"], packet["contract"]["digest"], packet["assessments"]["best"]["candidate"])


def sealed(data, key, contract, candidate):
  receipt = {
    "format": "texsys.study.packet/1",
    "key": key,
    "contract": contract,
    "candidate": candidate,
    "files": {name: digest(value) for name, value in data.items() if name != "receipt.json"},
  }
  return dict(data, **{"receipt.json": encode(receipt) + b"\n"})


def zip_bytes(mapping):
  s = BytesIO()
  with ZipFile(s, "w", compression=ZIP_DEFLATED, compresslevel=6) as out:
    for name, data in sorted(mapping.items()):
      record = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
      record.compress_type = ZIP_DEFLATED
      record.external_attr = 0o100644 << 16
      record.create_system = 3
      out.writestr(record, data)
  return s.getvalue()


def has_integrity(actual, expected):
  if len(actual) > 12 * 1024**2:
    return False
  try:
    with ZipFile(BytesIO(actual)) as z:
      names = z.namelist()
      return (
        len(names) == len(expected)
        and set(names) == set(expected)
        and all(z.getinfo(k).file_size == len(value) and z.read(k) == value for k, value in expected.items())
      )
  except (BadZipFile, ValueError, OSError, RuntimeError, EOFError):
    return False


def glance(p):
  proof = p["proof"]
  checks = p["assessments"]
  previous = checks["initial"]
  first = next((v for v in previous["checks"] if v["status"] != "pass"), None)
  return dict(
    equivalent=p["equivalent"],
    family=p["family"],
    contract=p["contract"]["digest"],
    best=proof["best"],
    lower=proof["lower"],
    reference=proof["reference"],
    alternative=proof["alternative"],
    algorithm=p["program"]["status"],
    algorithm_cost=checks["program"]["quality"]["value"] if checks.get("program", {}).get("quality") else None,
    observations=len(checks["best"]["checks"]),
    objects=len(p["schedule"]),
    violations=sum(p["conflicts"].values()),
    first=first,
  )


def corpus(root, dest, selected=None):
  materials, groups, locations, classes, costs, programs = read_study_data(root)
  keys = sorted(locations) if not selected else sorted(set(selected))
  require(keys and set(keys) <= locations.keys(), "Unknown study")
  target = dest / "tasks"
  target.mkdir(parents=True, exist_ok=False)
  counter = Counter()
  manifest = {}
  for key in keys:
    case = project(key, locations[key], materials, classes, costs[key], programs[key], root)
    bundle = files(case)
    payload = zip_bytes(bundle)
    require(has_integrity(payload, bundle), "ZIP mismatch")
    path = target / (key + ".zip")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    row = glance(case)
    row["receipt"] = digest(bundle["receipt.json"])
    row["archive"] = digest(payload)
    manifest[key] = row
    counter["packets"] += 1
    counter["files"] += len(bundle)
    counter["observations"] += row["observations"]
    counter["objects"] += row["objects"]
    counter["bytes"] += len(payload)
    counter["closed"] += int(row["best"] == row["lower"])
  if selected:
    subset = {k.split("/")[0] for k in keys}
    materials = {
      k: {**materials[k], "tasks": [v for v in materials[k]["tasks"] if k + "/" + v in manifest]} for k in subset
    }
    groups = {k: groups[k] for k in subset}
  dictionary = {"families": FAMILY, "rules": RULE, "units": UNITS, "proofs": METHOD}
  summary = dict(
    format="texsys.review.catalog/1",
    subjects=materials,
    groups=groups,
    tasks=manifest,
    totals=dict(counter),
    dictionary=dictionary,
  )
  write(dest / "catalog.json", summary)
  sources = [HERE / s for s in ("mapping.py", "drawing.py", "records.py", "supply.py")] + [
    ROOT / "benchmarks/transfer" / s for s in ("adjudicate.py", "observations.py")
  ]
  receipt = dict(
    policy={str(s.relative_to(ROOT)): file_sha(s) for s in sources},
    summary=file_sha(dest / "catalog.json"),
    selection=selected or "all",
    counts=dict(counter),
    sources=len(materials),
    classes=len(set(classes[k] for k in keys)),
    identities=fingerprint({k: v["receipt"] for k, v in manifest.items()}),
  )
  write(dest / "receipt.json", receipt)
  return receipt


def disk_inventory(folder):
  require(not folder.is_symlink() and folder.is_dir(), "A real folder is required")
  result = {}
  for path in folder.rglob("*"):
    if path.is_symlink() or not (path.is_file() or path.is_dir()) or (path.is_file() and path.stat().st_nlink != 1):
      raise ValueError("Unexpected file in packet tree")
    result[path.relative_to(folder).as_posix()] = file_sha(path) if path.is_file() else None
  return result


def publish(root, out, action, selected):
  out = out.absolute()
  require(not out.is_symlink(), "Symlinks not allowed")
  if action == "build":
    out.parent.mkdir(parents=True, exist_ok=True)
    require(not out.exists(), "Output already exists")
    with TemporaryDirectory(dir=out.parent) as tmp:
      staged = Path(tmp) / "contents"
      corpus(root, staged, selected)
      staged.rename(out)
  with TemporaryDirectory() as tmp:
    rebuilt = Path(tmp) / "replica"
    receipt = corpus(root, rebuilt, selected)
    require(disk_inventory(out) == disk_inventory(rebuilt), "Independent rebuild differs")
  print(receipt["counts"], receipt["identities"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("action", choices=["build", "verify"])
  p.add_argument("root", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--select", nargs="+")
  a = p.parse_args()
  publish(a.root.resolve(), a.out, a.action, a.select)
