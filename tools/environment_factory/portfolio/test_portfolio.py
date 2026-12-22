"""Route, ambiguity, evidence isolation, end-to-end incremental changes and replay."""

from __future__ import annotations
import json
from pathlib import Path
import shutil
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import factory  # noqa:E402
from runtime import fingerprint, freeze, check, load, write, lib  # noqa:E402
import derive  # noqa:E402
import notice_text  # noqa:E402
from classify import plan  # noqa:E402

sys.path.insert(0, str(HERE.parents[2] / "benchmarks/transfer/declarations"))
import stress  # noqa:E402


def keyboard(reverse=False):
  edges = [[0, 0], [1, 0], [1, 1], [1, 2], [2, 2], [2, 3], [0, 3]]
  return dict(
    keyboard_name="controller",
    matrix_size=dict(rows=3, cols=4),
    layouts=dict(LAYOUT=dict(layout=[dict(matrix=x) for x in (edges[::-1] if reverse else edges)])),
  )


def system():
  return dict(
    number_of_nodes=8,
    accelerators_per_node=4,
    host_processors_per_node=2,
    host_processor_model_name="CPU 42",
    accelerator_model_name="Device",
    submitter="source",
    system_name="system",
    status="available",
    division="closed",
    system_type="datacenter",
  )


def notice(content=stress.POWER):
  title = stress.TITLE.strip()
  return (
    f'<!DOCTYPE html><html><head><meta name="ArticleTitle" content="{title}"><title>{title}</title></head><body><h1>{title}</h1>'
    + "".join("<p>" + s + "</p>" for s in content.splitlines())
    + "</body></html>"
  )


def static(body):
  return notice_text.render(body.encode())


@pytest.mark.parametrize(
  "bad",
  [
    "<span hidden>项目已撤销</span>",
    '<span aria-hidden="true">全部数据无效</span>',
    '<ins title="合计444千瓦">数据</ins>',
    "<s>全部拆除</s>",
    '<img alt="另有999千瓦"/>',
    "<p>设备<sup>2</sup></p>",
    "<p>零\u200b功率</p>",
    "<!--另有UPS主机-->",
    "<template>另有一套设备</template>",
    '<div style="opacity:0">取消</div>',
    "<h3>关于某设施的节能审查意见</h3>",
    '<script>let tag="机柜";</script>',
  ],
)
def test_unresolved_ambiguity(bad):
  with pytest.raises(notice_text.Ambiguous):
    static(notice().replace("</body>", bad + "</body>"))


def test_anchored_markup():
  page = notice()
  clear, meta = static(page)
  report = derive.admit.screen(clear)
  assert report["claims"]["reserve"]["observed"] == stress.EXPECTED["reserve"]
  assert meta["output"] == lib.digest(clear) and meta["source"] == lib.digest(page.encode())
  assert static(page.replace("风冷", "<em>风冷</em>"))[0] == clear
  shifted, _ = static(notice(stress.POWER + "\n全部IT机柜额定总功率为0.003兆瓦。"))
  assert derive.admit.screen(shifted)["claims"]["reserve"]["status"] == "indeterminate"
  with pytest.raises(notice_text.Ambiguous):
    static(page.replace("某设施", "另一设施", 1))
  with pytest.raises(notice_text.Ambiguous):
    static(page.replace("<h1>", "<div>另有999台机柜</div><h1>"))


def test_assignment(tmp_path):
  source = tmp_path / "unregistered"
  write(source / "foo" / "not_code.py", keyboard())
  write(source / "dxf" / "csv", system())
  write(source / "site" / "claim", dict(uid="node", type="node"))
  (source / "site" / "mystery").write_text("unsupported")
  write(source / "unknown" / "verdict", dict(reward=1, status="pass"))
  (source / "empty").mkdir()
  data, many, groups = plan(source)
  assert many and len(data["entries"]) == 5
  assert groups["foo"].jobs == {"declaration": ["not_code.py"]}
  assert groups["dxf"].jobs == {"declaration": ["csv"]}
  assert groups["site"].issues == ["incomplete_site_collection"] and not groups["site"].jobs
  assert groups["unknown"].roles == {"verdict": "json"} and not groups["empty"].jobs
  verdict = factory.build(source / "unknown", tmp_path / "result")["summary"]
  assert verdict["contracts"] == 0 and verdict["admission"] == {"indeterminate": 1}
  (source / "mixed").write_text("x")
  with pytest.raises(ValueError):
    plan(source)


def test_orphan_and_sibling(tmp_path):
  src = tmp_path / "raw"
  for key in ("a", "b"):
    write(src / key / "one", system())
  (src / "a" / "one.observation").write_bytes(b"irrelevant")
  (src / "a" / "one.observation.observation").write_bytes(b"nested")
  with pytest.raises(ValueError):
    plan(src)
  (src / "a" / "one.observation.observation").rename(src / "a" / "other.observation")
  doc, _ = derive.prepare(src, tmp_path / "stage")
  assert not doc["views"]
  assert {err for item in doc["groups"].values() for err in item["issues"]} == {
    "unpaired_observation",
    "unresolved_sibling_evidence",
  }


def test_untrusted_media(tmp_path):
  path = tmp_path / "raw"
  path.mkdir()
  (path / "driver.py").write_text('raise SystemExit("executed")')
  result = factory.build(path, tmp_path / "new")
  assert result["summary"]["admission"] == dict(indeterminate=1)
  assert result["summary"]["contracts"] == result["summary"]["classes"] == 0
  with pytest.raises(ValueError):
    factory.evaluate(path, tmp_path / "new", result["receipt"], [("wrong", tmp_path / "x")])
  with pytest.raises(ValueError):
    factory.build(path, tmp_path / "newer", engine="missing")
  with pytest.raises(ValueError):
    factory.build(path, path / "export")
  (path / "link").symlink_to(path / "driver.py")
  with pytest.raises(ValueError):
    plan(path)
  with pytest.raises(ValueError):
    plan(tmp_path / "absent")


def test_document_isolation(tmp_path):
  src = tmp_path / "orig"
  for k in range(3):
    (src / str(k)).mkdir(parents=True)
    (src / str(k) / "no_extension").write_text(
      notice(stress.POWER + ("", "\n全项目所有IT机柜额定总功率0.19兆瓦。", "\n本项目IT总功率仅为0.08MW。")[k])
    )
  doc, _ = derive.prepare(src, tmp_path / "views")
  assert doc["views"]["notice"]["groups"] == 2
  assert sum(bool(row["projection"].get("notice", {}).get("claims")) for row in doc["groups"].values()) == 1
  latest = factory.build(src, tmp_path / "evaluated")
  report = load(tmp_path / "evaluated/run/report.json")
  assert latest["summary"]["with_tasks"] == 1
  assert all(bool(v["tasks"]) == (v["source"] == "0") for v in report["groups"].values())
  assert len([v for v in doc["groups"].values() if v["issues"]]) == 1


def test_build_receipts_and_reuse(tmp_path):
  src = tmp_path / "input"
  write(src / "v1" / "sensor", keyboard())
  write(src / "v2" / "sensor", keyboard(True))
  (src / "v2" / "ignore").write_text("no qualifying signal")
  out = tmp_path / "run"
  anchor = fingerprint(freeze())
  r = factory.build(src, out, anchor)
  assert r["summary"]["classes"] == 1 and r["summary"]["with_tasks"] == 2
  pin = r["receipt"]
  assert factory.verify(src, out, pin, 2)["content"] == r["content"]
  same = factory.build(src, tmp_path / "again", anchor, (out, pin))
  assert same["modes"] == dict(declaration="unchanged") and same["content"] == r["content"]
  tasks = load(out / "run/report.json")["tasks"]
  assert len(tasks) == 2 and len({t["contract"] for t in tasks.values()}) == 2
  name, issued = next((k, t) for k, t in tasks.items() if t["representative"] == t["task"])
  witness = out / "run/work" / issued["package"] / "solution/design.json"
  outcome = factory.evaluate(src, out, pin, [(name, witness), (name, tmp_path / "absent")])
  assert [g["status"] for g in outcome] == ["pass", "indeterminate"]
  with pytest.raises(ValueError):
    factory.trusted(out, "sha256:" + "0" * 64)
  write(src / "v3" / "entry", dict(keyboard(), matrix_size=dict(rows=1, cols=1)))
  with pytest.raises(ValueError):
    factory.evaluate(src, out, pin, [(name, witness)])
  add = factory.build(src, tmp_path / "add", anchor, (out, pin))
  check(add["content"] != r["content"] and add["modes"] == dict(declaration="incremental"), "Not invalidated")
  assert add["summary"]["groups"] == 3 and add["summary"]["with_tasks"] == 2
  assert add["content"] == factory.build(src, tmp_path / "cold", anchor)["content"]
  copy = tmp_path / "copy"
  shutil.copytree(out, copy)
  (copy / "metrics.json").write_text("{}")
  with pytest.raises(ValueError):
    factory.trusted(copy, pin)
  witness.write_text(json.dumps({"plan": []}))
  with pytest.raises(ValueError):
    factory.trusted(out, pin)
