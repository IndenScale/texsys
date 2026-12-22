"""Rebuild review evidence from the locked project, including domain drawings and a cross-view index."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path, PurePosixPath
import stat
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from texsys import engineering_sheet
from texsys.assessment import implementation
from texsys.engineering_sheet import as_json, number, tabulate
from texsys.evidence import canonical_json_digest, file_digest
from texsys.package_runtime import load_project_provider
from texsys.project import ProjectError
from texsys.strict_json import load

LABELS = {"pass": "通过", "fail": "未通过", "error": "计算错误", "indeterminate": "待判定"}


def _value(num, unit):
  if num is None:
    return "缺值"
  return f"{number(num, 9)} {unit}" if 1e-7 <= abs(num) < 1e7 or num == 0 else f"{num:.6g} {unit}"


def _note(report):
  counts = Counter(r["status"] for r in report["checks"])
  group = defaultdict(list)
  for row in report["checks"]:
    group[row["status"]].append(row)
  parts = [
    "# " + report["scope"], "",
    f"范围内核算**{LABELS[report['status']]}**。观测 {report['observed']} / {report['required']}，"
    f"通过 {counts['pass']}，未通过 {counts['fail']}，待判定 {counts['indeterminate']}。"
    f"产品放行**{LABELS[report['product']['status']]}**。", "",
    f"模型 `{report['basis']['model']}`，输入 `{report['input_digest']}`。", "",
  ]
  if report["issue"]:
    parts.extend(["本次受阻于 " + str(report["issue"]["reason"]), ""])
  if report["metrics"].get("cost") is not None:
    parts.extend([f"按研究单价汇总 {report['metrics']['cost']:,.2f} 元。详见 [用量与估价](bom.csv)。", ""])
  for status in ("fail", "indeterminate"):
    if not group[status]:
      continue
    parts.extend(["## " + LABELS[status], ""])
    for row in group[status]:
      reason = row["reason"] or f"实算 {_value(row['value'], row['unit'])}，要求 {row['op']} {_value(row['limit'], row['unit'])}"
      parts.append(f"- {row['case']} · {row['target']} · {row['rule']} {row['title']}，{reason}。")
    parts.append("")
  parts.extend(["## 适用条件", "", *["- " + s for s in report["assumptions"]], "",
                "## 放行前需要取得的证据", "", *["- " + s for s in report["product"]["pending"]], "",
                "## 核算依据", ""])
  for source in report["provenance"]:
    address = source["source"]
    label = f"[{source['id']}]({address})" if address.startswith("https://") else f"{source['id']} · {address}"
    parts.append(f"- {label}，{source['fields']}")
  parts.extend(["", "完整判据、读数、输入引用与不确定度见 [判据明细](checks.csv)。"
                "按 [对象索引](objects.json) 追溯图号、几何、工程量与观测。", ""])
  return "\n".join(parts)


def _index(report, documents):
  targets = defaultdict(lambda: {"bom": [], "geometry": [], "checks": [], "sheets": []})
  for key in ("bom", "geometry", "checks"):
    for i, row in enumerate(report[key]):
      targets[row["target"]][key].append(i)
  for name, content in documents.items():
    if not name.endswith(".svg"):
      continue
    xml = ET.fromstring(content)
    ids = {element.attrib["data-target"] for element in xml.iter() if "data-target" in element.attrib}
    if not ids or not ids <= set(targets):
      raise ProjectError(f"Missing or unknown drawing objects in {name}.")
    for key in ids:
      targets[key]["sheets"].append(name)
  if report["status"] == "pass":
    if not report["bom"] or not any(r["sheets"] for r in targets.values()):
      raise ProjectError("No cross-referenced delivery evidence.")
    for target, refs in targets.items():
      if (refs["geometry"] or refs["bom"]) and not refs["sheets"]:
        raise ProjectError(f"No drawing reference for {target}.")
  return {"format": "texsys.objects/1", "report": report["digest"], "targets": targets}


def _snapshot(project, candidate, report):
  source = candidate if candidate is not None else project / "src/design.json"
  if canonical_json_digest({k: v for k, v in report.items() if k != "digest"}) != report["digest"]:
    raise ProjectError("Report changed during projection.")
  brief = project / "src/brief.json"
  info = {}
  for key, f in (("manifest", project / "texsys.toml"), ("lock", project / "texsys.lock"), ("contract", brief)):
    if f.is_symlink():
      raise ProjectError("Linked delivery input.")
    raw = f.read_bytes()
    if "sha256:" + sha256(raw).hexdigest() != report["basis"][key]:
      raise ProjectError("Assessment input changed: " + key)
    info["inputs/" + f.name] = raw
  if canonical_json_digest(implementation()) != report["basis"]["engine"]:
    raise ProjectError("Assessment engine changed.")
  design = None
  if report["candidate"] is not None:
    design = load(source, max_bytes=512 * 1024)
    if canonical_json_digest(design) != report["candidate"]:
      raise ProjectError("Design changed during projection.")
    info["inputs/design.json"] = as_json(design)
  return info, design


def render(project: Path, candidate: Path | None, report: dict):
  from texsys.strict_json import loads

  files, design = _snapshot(project, candidate, report)
  contract = loads(files["inputs/brief.json"].decode())
  files["report.json"] = as_json(report)
  files["review.md"] = _note(report)
  for name, records, header in (
    ("checks.csv", report["checks"], ("rule", "title", "target", "case", "value", "op", "limit", "unit",
                                     "uncertainty", "margin", "status", "reason", "basis", "detail")),
    ("bom.csv", report["bom"], ("target", "part", "quantity", "unit", "unit_cost", "cost", "dimensions")),
  ):
    files[name] = tabulate(("index", *header), [(i, *(r[k] for k in header)) for i, r in enumerate(records)])
  if design is not None and not report["issue"]:
    provider = load_project_provider(project, "texsys.assessment.projection", contract["domain"])
    for name, data in provider(contract, design, report).items():
      uri = PurePosixPath(name)
      if (uri.is_absolute() or len(uri.parts) != 1 or "\\" in name or ".." in uri.parts or str(uri) != name
          or name in files or name in ("manifest.json", "objects.json") or not isinstance(data, (str, bytes))):
        raise ProjectError("Invalid discipline output " + name)
      files[name] = data
    if canonical_json_digest({k: v for k, v in report.items() if k != "digest"}) != report["digest"]:
      raise ProjectError("A projection changed the review.")
  files["objects.json"] = as_json(_index(report, files))
  data = {k: raw if isinstance(raw, bytes) else raw.encode("utf-8") for k, raw in files.items()}
  manifest = dict(format="texsys.delivery/1", report=report["digest"], input=report["input_digest"],
                  generator={"delivery": file_digest(Path(__file__)), "sheet": file_digest(Path(engineering_sheet.__file__))},
                  files={k: {"bytes": len(raw), "sha256": "sha256:" + sha256(raw).hexdigest()} for k, raw in data.items()})
  data["manifest.json"] = as_json(manifest).encode("utf-8")
  return data


def compare(expected, root):
  """Verify complete regenerated bytes, file types and inventory, never the bundle's own assertions."""
  if root.is_symlink() or not root.is_dir():
    return ["."]
  directories = {str(PurePosixPath(k).parent) for k in expected}
  seen, different = set(), set()
  for path in root.rglob("*"):
    key = path.relative_to(root).as_posix()
    mode = path.lstat().st_mode
    if stat.S_ISDIR(mode) and key in directories:
      continue
    if key not in expected or not stat.S_ISREG(mode) or path.stat().st_nlink != 1:
      different.add(key)
      continue
    seen.add(key)
    raw = expected[key]
    if len(raw) != path.stat().st_size or path.read_bytes() != raw:
      different.add(key)
  return sorted((expected.keys() - seen) | different)


def deliver(project, candidate, report, output, verify):
  if (output is None) == (verify is None):
    raise ProjectError("Supply exactly one destination.")
  root = output if output is not None else verify
  if output is not None and (root.is_symlink() or root.exists()):
    raise ProjectError("Output must be a new folder.")
  data = render(project, candidate, report)
  if output is not None:
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent, prefix=".review-") as tmp:
      staging = Path(tmp) / "bundle"
      for name, content in data.items():
        path = staging / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
      if root.exists() or root.is_symlink():
        raise ProjectError("Output folder appeared during delivery.")
      staging.rename(root)
  drift = compare(data, root)
  return dict(status="indeterminate" if drift else "pass", files=len(data), changed=drift,
              manifest="sha256:" + sha256(data["manifest.json"]).hexdigest())
