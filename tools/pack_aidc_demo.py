"""将已重放验证的默认交付包和可选施工短片打包，解压回读后发布。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from aidc_delivery.bundle import DEFAULT_PROJECT, REPO, location, verify
from texsys.evidence import canonical_digest, file_digest

OUTPUT = REPO / "build/aidc-demonstration"
GUIDE = """TexSys  ·  液冷智算中心设计会审

请完整解压，在 Google Chrome 中打开 delivery/index.html。所有工程文件都可离线浏览。
厂商及标准发布机构的原文链接需联网。请保留 delivery 的文件名和目录结构。

01   在「施工与模型」点击回放。可切换屋面、围护和俯视角度，点工序查看完成日。
02   在「图纸」检索主机房。打印版为 delivery/drawings.pdf 和 delivery/calculations.pdf。
03   在「族库选型」的「装配实例」查 IT01/Rack01。查看门洞余量，点击定位回到安装日。
04   在「全站仿真」比较正常切换、延迟及降额。记录水温首次越界时刻和备用电源余量。
05   在「规范与风险」查看失效模式和条文覆盖。在「方案比选」核对增储后事故池的余量。

协调模型位于 delivery/build/ifc/。施工场景与图元对应表为 delivery/installation.usda 和
delivery/installation.csv。完整输入快照及文件摘要见 delivery/manifest.json。

合成场地与假设工况。备选扩容未写入原图、模型和设备清单。
模型、计算与短片仅供方案复核。施工图签发、采购定型和现场许可均需专业责任人确认。
"""


def digest(blob):
  return "sha256:" + sha256(blob).hexdigest()


def movie_snapshot(path):
  probe = subprocess.run(
    ["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", "-of", "json", str(path)],
    check=True,
    text=True,
    capture_output=True,
  )
  return json.loads(probe.stdout)["format"]["tags"]["comment"]


def transfer_packet(receipt):
  """从当前工程重算，显式附带未决项和研究反例。不得将任意外部文件夹作为输入。"""
  import review_aidc_mdr as mdr
  import study_aidc_transfer as study

  reviewed = mdr.replay(DEFAULT_PROJECT)
  experiment = study.replay(DEFAULT_PROJECT)
  identity = reviewed["evidence"]["identity"]
  contract, _, trials, current = mdr._basis(DEFAULT_PROJECT)
  linkage = experiment["basis"]["identity"]
  if (
    identity != current
    or identity["delivery"] != receipt["snapshot"]
    or identity["manifest"] != receipt["digest"]
    or linkage["delivery"] != identity["delivery"]
    or linkage["review"] != reviewed["summary"]["snapshot"]
    or any(row["summary"]["engineering_release"] is not False for row in (reviewed, experiment))
  ):
    raise ValueError("失电试验、校审与交付快照不一致")
  with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    mdr.export(reviewed, root / "review", replaying=False)
    mdr.export(experiment, root / "study", replaying=False, markdown=study.report(experiment))
    packet = {"transfer/" + f.relative_to(root).as_posix(): f.read_bytes() for f in root.rglob("*") if f.is_file()}
  # Preserve source bytes. In particular the trial identifies the FSM by its original file digest.
  for name, expected in (
    ("transfer", contract),
    ("trials", trials),
    ("transfer-control", experiment["basis"]["control"]),
  ):
    raw = (mdr.REFERENCE / (name + ".json")).read_bytes()
    if canonical_digest(json.loads(raw)) != canonical_digest(expected) or (
      name == "transfer-control" and digest(raw) != linkage["fsm"]
    ):
      raise ValueError(f"试验源文件在打包前发生变化 {name}")
    packet[f"transfer/inputs/{name}.json"] = raw
  index = {
    "delivery": identity["delivery"],
    "review": reviewed["summary"]["snapshot"],
    "study": experiment["summary"]["snapshot"],
    "engineering_release": False,
    "status": {"review": reviewed["summary"]["status"], "study": experiment["summary"]["status"]},
    "files": {name: digest(data) for name, data in packet.items()},
  }
  packet["transfer/manifest.json"] = (json.dumps(index, indent=2, sort_keys=True) + "\n").encode()
  return packet


def pack(directory: Path, target: Path, expected_manifest: str, movie=None, *, transfer=False):
  manifest = (directory / "manifest.json").read_bytes()
  if digest(manifest) != expected_manifest:
    raise ValueError("复核后清单发生变化")
  receipt = json.loads(manifest)
  if not {"drawings.pdf", "calculations.pdf"}.issubset(receipt["files"]):
    raise ValueError("请先运行含 --pdf 的交付构建")
  checks = {"delivery/" + name: value for name, value in receipt["files"].items()}
  checks["delivery/manifest.json"] = digest(manifest)
  guide = GUIDE + "\n" + receipt["snapshot"] + "\n"
  if movie:
    checks["installation.mp4"] = file_digest(movie)
    if movie_snapshot(movie) != receipt["snapshot"]:
      raise ValueError("短片与交付包版本不同，请重新录制")
    guide += "\n同版施工时序短片可直接播放 installation.mp4。\n"
  packet = transfer_packet(receipt) if transfer else {}
  if packet:
    guide += (
      "\n失电供液复核 · 设计研究，禁止据此签发或现场操作。\n"
      "打开 transfer/study/review.md，比较冷源延迟时的混合温度与供液温度，查看对应联锁与虚拟测试脚本。\n"
      "transfer/review/ 为原工程应交清单与未决项。transfer/study/ 为独立假设下的试验和反例。\n"
      "两者分开判定。设备资料只含来源和摘要。\n"
    )
    checks.update({name: digest(data) for name, data in packet.items()})
  content = guide.encode("utf-8")
  checks["开始演示.txt"] = digest(content)
  with tempfile.TemporaryDirectory(dir=target.parent) as temp:
    stage = Path(temp) / "demo.zip"
    with ZipFile(stage, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
      archive.writestr("开始演示.txt", content)
      for name in sorted(packet):
        archive.writestr(name, packet[name])
      if movie:
        archive.write(movie, "installation.mp4", compress_type=ZIP_STORED)
      archive.writestr("delivery/manifest.json", manifest)
      for name in sorted(receipt["files"]):
        archive.write(directory / name, "delivery/" + name)
    with ZipFile(stage) as archive:
      if sorted(archive.namelist()) != sorted(checks):
        raise ValueError("离线包文件名与清单不一致")
      for name, expected in checks.items():
        if digest(archive.read(name)) != expected:
          raise ValueError(f"解压摘要不一致 {name}")
    stage.replace(target)
  return len(checks)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--movie", action="store_true", help="附上与当前交付包同版的施工短片")
  parser.add_argument("--transfer", action="store_true", help="附上独立复核与失电供液联合试验，保留未决与反例")
  args = parser.parse_args()
  directory = location(DEFAULT_PROJECT)
  before = file_digest(directory / "manifest.json")
  if not args.transfer and verify(DEFAULT_PROJECT)["status"] != "pass":
    raise ValueError("未通过交付重放")
  OUTPUT.mkdir(parents=True, exist_ok=True)
  target = OUTPUT / "TexSys-AIDC.zip"
  count = pack(directory, target, before, OUTPUT / "installation.mp4" if args.movie else None, transfer=args.transfer)
  print(
    json.dumps({"path": str(target), "files": count, "bytes": target.stat().st_size, "digest": file_digest(target)})
  )


if __name__ == "__main__":
  main()
