"""Normalize the different historical counting units. No sum across studies is a product count."""

from __future__ import annotations
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import Evidence, demand, identity  # noqa:E402


def legacy(index):
  output = []

  def add(version, phase, label, source, unit, n, ok, tasks, classes, *, files=None, ms=None, coverage=None):
    demand(
      all(type(v) is int and v >= 0 for v in (n, ok, tasks, classes)) and classes <= tasks and ok <= min(tasks, n),
      "Contradictory counts in " + source,
    )
    demand(source in index.inputs and ((tasks > 0) == (ok > 0) == (classes > 0)), "Missing source or empty classes")
    if ms is not None:
      demand(type(ms) in {float, int} and ms > 0, "Invalid batch timing")
    output.append(
      dict(
        version=version,
        phase=phase,
        label=label,
        source=source,
        unit=unit,
        n=n,
        issued=ok,
        tasks=tasks,
        classes=classes,
        files=files,
        batch_ms=ms,
        stages=coverage,
      )
    )

  source = "transfer-6/index.json"
  groups = index.read(source)["groups"]
  for panel, g in groups.items():
    electrical = "native" in g
    add(
      6,
      panel,
      "原生电路板" if electrical else "训练系统声明",
      source,
      "仓库" if electrical else "配置",
      g["total"],
      g["subjects"],
      g["tasks"],
      g["unique"],
      coverage={"first": g["first"], "native": g.get("native"), "contacts": g.get("contacts"), "time": g["first_run"]},
    )

  for v in (7, 8, 9):
    source = f"transfer-{v}/measure.json"
    for tag, group in index.read(source)["stages"].items():
      if v == 7:
        a = group["summary"]
        demand(sum(a["admission"].values()) == a["materials"] == group["timing"]["computed"], "Content count drift")
        add(
          v,
          tag,
          "无登记资料",
          source,
          "唯一原件",
          a["materials"],
          a["eligible"],
          a["variants"],
          a["classes"],
          files=a["files"],
          ms=group["timing"]["total_ms"],
          coverage=a,
        )
      elif v == 8:
        a = group["totals"]
        add(
          v,
          tag,
          "站点实物清单",
          source,
          "站点",
          a["sites"],
          a["admitted"],
          a["variants"],
          a["classes"],
          files=a["files"],
          ms=group["totals_ms"],
          coverage=a,
        )
      else:
        a = group["summary"]
        add(
          v,
          tag,
          "工程公告",
          source,
          "项目",
          a["projects"],
          a["verified"],
          a["instances"],
          a["distinct"],
          files=a["pages"],
          ms=group["time"]["total_ms"],
          coverage=a,
        )

  for v in (10, 11):
    source = f"transfer-{v}/account.json"
    for tag, g in index.read(source)["groups"].items():
      stages = g["stages"]
      check = stages["verified"]
      if v == 10:
        add(
          v,
          tag,
          "定位板工装",
          source,
          "型号",
          g["summary"]["products"],
          check["products"],
          check["drawings"],
          g["primary"]["examples"],
          files=stages["input"]["drawings"],
          ms=g["timing"]["compile_including_harbor_ms"],
          coverage=stages,
        )
      else:
        add(
          v,
          tag,
          "平面切件视觉检测",
          source,
          "设计包",
          g["denominator"],
          check["bundles"],
          check["drawings"],
          g["primary"],
          files=stages["input"]["drawings"],
          ms=g["timing"]["total_ms"],
          coverage=stages,
        )

  for phase in ("dev", "first"):
    source = "transfer-12/report/" + phase + ".json"
    d = index.read(source)
    issued = sum(x["stage"] == "verified" for x in d["subjects"].values())
    classes = {identity(t["form"]) for t in d["tasks"].values()}
    add(
      12,
      phase,
      "计量时序",
      source,
      "文件",
      len(d["subjects"]),
      issued,
      len(d["tasks"]),
      len(classes),
      ms=index.read("transfer-12/timing/" + phase + ".json")["total_ms"],
    )

  costs = index.read("transfer-15/comparison.json")
  for name, receipt in costs["probes"].items():
    kind, split = name.split("-")
    tag = split if split == "dev" else "first"
    v = 13 if kind == "meter" else 14
    phase = {
      "meter": tag,
      "duty": "joint-" + ("a" if tag == "dev" else tag),
      "cycle": "dev-a" if tag == "dev" else tag,
    }[kind]
    source = f"transfer-{v}/report/{phase}.json"
    record = index.read(source)
    c = receipt["counts"]
    demand(
      record["tasks"] == c["tasks"]
      and record["classes"] == c["classes"]
      and record["decisions"] == c["decisions"]
      and record["files"] == c["documents"]
      and record["projections"] == receipt["observations"],
      "Production readback disagrees",
    )
    add(
      v,
      tag,
      {"meter": "时序重读", "cycle": "轴体单曲线", "duty": "轴体共用选型"}[kind],
      source,
      "来源组" if v == 13 else "轴体资料组",
      c["lots"],
      c["effective"],
      c["tasks"],
      c["classes"],
      files=c["documents"],
      ms=receipt["one_cold_build_ms"],
      coverage=dict(projections=record["projections"], decisions=c["decisions"], counter="transfer-15/comparison.json"),
    )

  for v in (16, 17):
    for split in ("dev", "reserve"):
      source = f"transfer-{v}/measure-{split}.json"
      d = index.read(source)
      c = d["counts"]
      add(
        v,
        split,
        "备用电源" if v == 16 else "分段设备表",
        source,
        "登记",
        c["registrations"],
        c["executable"],
        c["tasks"],
        len(d["classes"]),
        ms=d["cold_ms"],
        coverage=dict(**c, blocked=d["blockers"], median_ms=d["growth"]["median_ms"]),
      )

  for name in ("r1", "first", "paired"):
    source = f"transfer-18/{name}-report.json"
    d = index.read(source)
    a = d["summary"]
    demand(
      len(d["records"]) == a["groups"] and len(d["tasks"]) == a["contracts"] and not a["product_releases"],
      "Mixed campaign drift",
    )
    add(
      18,
      name,
      "混合工业资料" if name != "paired" else "公告重读",
      source,
      "资料组",
      a["groups"],
      a["verified"],
      a["contracts"],
      a["classes"],
      files=a["files"],
      ms=d["metrics"]["total_ms"],
      coverage=a,
    )

  source = "transfer-19/unseen-first-study.json"
  d = index.read(source)
  demand(
    sum(s["groups"] for s in d["domains"].values()) == len(d["groups"]) == d["summary"]["groups"]
    and len(d["tasks"]) == d["summary"]["contracts"],
    "Domain denominator",
  )
  for tag, g in d["domains"].items():
    demand(
      g["status"]["pass"] == g["stopped"]["issued"] and g["contracts"] == g["enhanced"] == g["reused_hard"],
      "Missing legacy adjudications",
    )
    add(
      19,
      tag,
      "新键盘声明" if tag == "keyboard" else "新算力声明",
      source,
      "资料组",
      g["groups"],
      g["status"]["pass"],
      g["contracts"],
      g["classes"],
      files=g["files"],
      coverage=g,
    )
  return sorted(output, key=lambda r: r["version"])


if __name__ == "__main__":
  journal = Evidence()
  for g in legacy(journal):
    print(g["version"], g["phase"], g["label"], g["n"], g["issued"], g["tasks"], g["classes"])
