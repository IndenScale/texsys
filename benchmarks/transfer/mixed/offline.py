"""Pack only issued Harbor projects. No raw source folders or superseded task releases."""

from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study as st  # noqa:E402

sys.path.insert(0, str(HERE.parent / "intake"))
from shipment import pack  # noqa:E402
from harbor_pack import inventory  # noqa:E402
from harbor.publisher.packager import Packager  # noqa:E402

REG = "sha256:a9eb3b1b8f087576b4f21a3e7ae847a59aac836624e2fa4dabfd28f7dbfaf43d"
SOURCES = {
  "first": (
    "reserve",
    "sha256:af8d4006c05e7614f2744518feec6685812ca93e685040f7651286ff1ae0722b",
    "texsys-harbor-v18.tar.gz",
  ),
  "paired": (
    "shadow",
    "sha256:ebef49d80378c8333552be8453d4ab3e106f69ad54829aebc5471f6a6acc2654",
    "texsys-harbor-v18-parallel.tar.gz",
  ),
  "r1": (
    "dev",
    "sha256:52b9da7b738195525dba7ab14c240d56636b6d19a85062f124fc356eac199f2e",
    "texsys-harbor-v18-dev.tar.gz",
  ),
}


def batch(tier, tasks):
  manifest = tomllib.loads((tier / "dataset.toml").read_text())
  actual = {p.name for p in (tier / "tasks").iterdir()}
  table = {d["name"].split("/")[-1]: d["digest"] for d in manifest["tasks"]}
  qa = st.read(tier / "qa.json")["results"]
  st.check(
    len(table) == len(manifest["tasks"]) and set(table) == actual == tasks.keys() == qa.keys(),
    "Manifest does not match issued tasks",
  )
  for key, v in tasks.items():
    unit = tier / "tasks" / key
    st.check(
      "sha256:" + Packager.compute_content_hash(unit)[0] == table[key]
      and v["public"] == st.file_sha(unit / "environment/public/record.json"),
      "Modified Harbor package",
    )
    st.check(
      v["contract"] == qa[key]["contract"] == st.read(unit / "tests/contract.json")["digest"],
      "Modified verdict binding",
    )
    st.check(
      st.fingerprint(st.read(unit / "solution/design.json")) == qa[key]["controls"]["reference"]["candidate"],
      "Incorrect witness",
    )
    fields = tomllib.loads((unit / "task.toml").read_text())
    st.check(
      fields["verifier"]["environment_mode"] == "separate" and fields["environment"]["network_mode"] == "no-network",
      "Unsafe boundary",
    )
  return dict(
    tasks=len(tasks),
    manifest=st.file_sha(tier / "dataset.toml"),
    qa=st.file_sha(tier / "qa.json"),
    fingerprint=st.fingerprint(inventory(tier)),
  )


def prepare(home, label, root):
  split, pin, name = SOURCES[label]
  report = home / (label + "-report.json")
  st.check(st.file_sha(report) == pin, "Unrecognized study")
  data = st.read(report)
  st.check(data["protocol"] == REG and data["split"] == split, "Study drift")
  run, _, result = st.bound(home, split, label, data["receipt"])
  st.check(
    result["tasks"].keys() == data["tasks"].keys()
    and all(dict(r, seen_form=data["tasks"][k]["seen_form"]) == data["tasks"][k] for k, r in result["tasks"].items()),
    "Publication drift",
  )
  units = defaultdict(dict)
  index = {}
  for k, d in result["tasks"].items():
    path = Path(d["package"])
    st.check(
      not path.is_absolute() and ".." not in path.parts and path.parent.name == "tasks", "Unexpected release path"
    )
    ref = d["route"] + "/" + d["representative"]
    other = result["tasks"][ref]
    st.check(
      other["package"] == d["package"] and other["form"] == d["form"], "Alias is not supported by its representative"
    )
    group = path.parent.parent
    if ref == k:
      st.check(path.name not in units[group], "Duplicate entry")
      units[group][path.name] = d
    index[k] = dict(
      source_contract=d["contract"],
      equivalent=ref,
      decision_form=d["form"],
      previously_seen=data["tasks"][k]["seen_form"],
      family=d["family"],
      representative_contract=other["contract"],
      representative_folder=path.as_posix(),
      evaluate_original_only_in_source_tree=ref != k,
      sources=[result["groups"][h]["source"] for h in d["group_ids"]],
    )
  datasets = {}
  for rel, jobs in sorted(units.items()):
    target = root / rel
    src = run / "work" / rel
    shutil.copytree(src, target)
    datasets[rel.as_posix()] = batch(target, jobs)
    st.check(inventory(src) == inventory(target), "Original project changed")
  expected = data["summary"]
  st.check(
    sum(u["tasks"] for u in datasets.values()) == expected["packages"] and len(index) == expected["contracts"],
    "Lost materials",
  )
  doc = dict(
    format="texsys.portfolio.offline/1",
    study=pin,
    registration=REG,
    origin=data["receipt"],
    split=split,
    did_not_validate_entire_products=True,
    product_release=False,
    counts=expected,
    datasets=datasets,
    contracts=index,
  )
  st.save(root / "index.json", doc)
  (root / "README.md").write_text(
    "# TexSys 工程环境\n\n本包包含 "
    + str(len(datasets))
    + " 套 Harbor 数据集，共 "
    + str(expected["packages"])
    + " 个可运行代表题。\n\n"
    "每行给出一个数据集路径。在联网关闭的独立测试环境使用项目约定的 Harbor 和 Podman。"
    "对应的环境镜像应先由任务内的 environment 目录构建。离线构建需具备指定基础镜像。\n\n"
    + "\n".join("- `" + k + "`，" + str(v["tasks"]) + " 题" for k, v in datasets.items())
    + "\n\n研究登记、原合同、等价关系与文件摘要见 `index.json`。"
    "代表包只裁决本包合同，原合同需在原件所在的工程环境独立运行。"
    "隔离模型可见输入和保密测试目录。只把模型可见文件交给参评程序。"
    "最低合格与品质分开。工程适用范围以任务内声明为准，整机或整站可交付性未覆盖。\n"
  )
  return name, doc


def publish(home, label):
  st.require(home, REG)
  with TemporaryDirectory(dir=home) as tmp:
    root = Path(tmp) / "content"
    name, summary = prepare(home, label, root)
    st.check(not (home / name).exists(), "Archive already exists")
    first = pack(root, home / name)
    second = pack(root, Path(tmp) / name)
    st.check(first == second, "Non-repeatable delivery")
  doc = dict(
    **first,
    filename=name,
    study=summary["study"],
    producer=st.file_sha(Path(__file__)),
    packer=st.file_sha(HERE.parent / "intake/shipment.py"),
    origin=summary["origin"],
    split=summary["split"],
    datasets=summary["datasets"],
    index=st.fingerprint(summary),
    repeat=second["archive"],
  )
  path = home / (label + "-dataset.json")
  print(st.save(path, doc), name, first, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("label", choices=SOURCES)
  a = p.parse_args()
  publish(a.home.resolve(), a.label)
