"""锁定来源。重跑原案，不从改造结果反推原案或覆盖既有证据。"""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest, file_digest
from texsys.locked_assets import locked_module, locked_package_roots
from texsys.pdk import load_pdk_module
from texsys.status import combine_statuses

from mdr.register import read
import verify_aidc_row as row

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "examples/aidc-density-unit"
DOCUMENTS = ROOT / "refs/aidc/2026-12-14"

# These are review boundaries, independent of the submitted design and its report.
PARENT = "sha256:0364fe954c69449be044ec260fea80dea38fc8af5beaaaf9ac10ec12f5e8912a"
CATALOG = "sha256:2bc78de05aeaaca04322dafb804b765ef49aedf6837003fa6f5c54f94b5ad058"
PIN = {
  "mdr/unit.json": "sha256:cf07a2d1c905a71b7ff41caafccfb8fcef21fa94e691bec4ef66aa7d79efe2ca",
  "texsys.lock": "sha256:89af0a703aa1068261c9448f1a13388981f1473ed90016abb5326ce7a9c6fe01",
  "texsys.toml": "sha256:3f79abce0f687e6d02ab78bcda8c4e4cfcc84d5eccba54774a5d695fab251833",
}


def sources(catalog, directory):
  expected = {f"{k}.{field}" for k in ("rack", "cdu", "coupler", "ups") for field in catalog[k]}
  entries = {}
  mapped = set()
  for name, record in catalog["references"].items():
    path = directory / record["file"]
    if path.parent != directory or path != path.resolve():
      raise ValueError("原件路径异常")
    digest = file_digest(path) if path.is_file() else None
    for field, (page, location) in record["fields"].items():
      if not 1 <= page <= record["pages"] or not location.strip() or field in mapped:
        raise ValueError("厂家字段定位缺失或冲突 " + field)
      mapped.add(field)
    entries[name] = {
      "status": ("indeterminate" if digest is None else "pass" if digest == record["sha256"] else "fail"),
      "observed": digest,
      "expected": record["sha256"],
      "revision": record["revision"],
      "url": record["url"],
      "fields": record["fields"],
      "manufacturer_approval": None,
    }
  if expected != mapped:
    raise ValueError("厂家字段未逐组定位 " + str(expected ^ mapped))
  return {"status": combine_statuses(r["status"] for r in entries.values()), "documents": entries}


def snapshot(project, directory=DOCUMENTS):
  hashes = {}
  for name in (*PIN, "src/catalog.json", "src/design.json"):
    path = project / name
    if path != path.resolve():
      raise ValueError("项目输入不能是链接 " + name)
    hashes[name] = file_digest(path)
    if name in PIN and hashes[name] != PIN[name]:
      raise ValueError("改造工程依赖须重新复核 " + name)
  cat = read(project / "src/catalog.json")
  if canonical_digest(cat) != CATALOG:
    raise ValueError("厂家摘录版本未复核")
  cfg = read(project / "src/design.json")
  if cfg.get("schema") != 1 or cfg.get("state") != "as-designed":
    raise ValueError("仅支持设计态试配")
  if canonical_digest(row._inputs(row.DEFAULT)) != PARENT:
    raise ValueError("原案或其校核器变更，须重审对照基线")
  locked_package_roots(project)
  files = [
    ROOT / "tools/verify_aidc_unit.py",
    ROOT / "tools/mdr/register.py",
    *sorted(Path(__file__).parent.glob("*.py")),
  ]
  documents = sources(cat, directory)
  inputs = {
    "project": hashes,
    "tools": {p.relative_to(ROOT).as_posix(): file_digest(p) for p in files},
    "parent": PARENT,
    "reference_hashes": {k: v["observed"] for k, v in documents["documents"].items()},
  }
  return inputs, cfg, cat, documents


def original():
  with TemporaryDirectory() as tmp:
    directory = Path(tmp) / "row"
    process = subprocess.run(
      ["uv", "run", "--locked", "tools/verify_aidc_row.py", "--output", str(directory)],
      cwd=ROOT,
      capture_output=True,
      text=True,
      check=False,
    )
    if process.returncode != 1:
      raise ValueError("原案未复现预期失败 " + (process.stdout + process.stderr)[-500:])
    result = read(directory / "report.json")
    evidence = read(directory / "joint/assembly.json")
    parent = read(directory / "inputs/src/derived-design.json")
    if (
      file_digest(directory / "inputs/src/derived-design.json")
      != result["inputs"]["project"]["src/derived-design.json"]
    ):
      raise ValueError("原案快照摘要不符")
  failed = [c for c in evidence["checks"] if c["status"] == "fail"]
  if (
    result["input_digest"] != PARENT
    or result["status"] != "fail"
    or {c["rule"] for c in failed} != {"ROW-CONTINUOUS", "ROW-PEAK", "ROW-COLDPLATE", "ROW-FIT"}
  ):
    raise ValueError("未复现原始反例")
  return parent, {
    "status": "fail",
    "input_digest": PARENT,
    "failures": failed,
    "allocation": evidence["balance"],
    "requirements": {"power": parent["power_redundancy"], "cdu": parent["cdu_redundancy"]},
    "result_digest": canonical_digest(evidence),
    "baseline": result["cases"]["joint"]["design_digest"],
  }


def comparison(project, cfg, cat):
  roots = locked_package_roots(project)
  cooler = locked_module(roots, "@hvac-equipment/therm-dry-cooler-adiabatic")
  table = load_pdk_module(cooler).liberty
  w = cfg["water"]
  point = table.evaluate({"ambient_db_c": w["ambient_dry_c"], "fan_fraction": w["fan_speed_fraction"]}).as_dict()
  kw = None
  if point["status"] == "calibrated-reference" and not any(
    point[k] for k in ("clamped_axes", "out_of_range_axes", "missing_axes")
  ):
    kw = table.operating_envelope["rated_kw"] * point["outputs"]["capacity_factor"]["lower"]
  rack = locked_module(roots, "@aidc-vendor-pdk/nvidia-vera-rubin-nvl72-rack")
  cdu = locked_module(roots, "@aidc-vendor-pdk/vertiv-liebert-xdu1350-cdu")
  old = read(cdu / "assets/specification.json")
  return {
    "cooler": {"reference": point, "available_kw": kw, "selected_model": None},
    "conflicts": {
      "liquid_fraction": {
        "generic": load_pdk_module(rack).liberty.operating_envelope["liquid_cooling_fraction"],
        "LP2527": cat["rack"]["thermal"]["nominal_liquid_fraction"],
      },
      "cdu_kg": {"pdk_estimate": old["operating_mass_kg"], "SL70618_ATS": cat["cdu"]["rating"]["operating_kg"]},
      "pump_kpa": {
        "pdk_nominal": load_pdk_module(cdu).liberty.operating_envelope["nominal_ext_dp_kpa"],
        "filtered_chart": cat["cdu"]["curve"]["points"][-1],
      },
    },
    "decision": "保留锁内通用族作对照。机柜按指定 CTO 摘录，CDU 取带 ATS 运行质量和过滤双泵图，禁止拼接工况。",
  }
