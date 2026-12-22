"""Pin West module inputs, restrict the read-only mount to DTS files, and normalize dependency identities."""

from __future__ import annotations
from pathlib import Path, PurePosixPath
from hashlib import sha256
import re
from tempfile import TemporaryDirectory
import tarfile
import sys
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compile_boards as cb  # noqa:E402
from compile_boards import file_sha, check, fingerprint  # noqa:E402

WEST = {
  "hal_stm32": {
    "revision": "4fcc3a3f32abe1c4cb76d9d1cef967728dd03908",
    "raw": "sha256:5db7d2f6abb8b8c4340cc12c88eff98788c92cbca1e7dd2e94313ae643c4a7d1",
    "remote": "https://github.com/zmkfirmware",
  }
}
MOUNT = "/zephyr/_west"


def content(data):
  return "sha256:" + sha256(data).hexdigest()


def enumerate_module(home, directory, label, spec, target):
  location = home / "west" / (label + ".tgz")
  check(file_sha(location) == spec["raw"], "Different upstream module")
  prefix = label + "-" + spec["revision"] + "/"
  files = {}
  with tarfile.open(location, "r:gz") as archive:
    for item in archive:
      check(item.name.startswith(prefix) or item.name == prefix[:-1], "Unexpected upstream path")
      key = item.name.removeprefix(prefix)
      if not (key in {"zephyr/module.yml", "CMakeLists.txt", "Kconfig"} or key.startswith("dts/")) or item.isdir():
        continue
      path = PurePosixPath(key)
      check(
        not path.is_absolute()
        and path.as_posix() == key
        and ".." not in path.parts
        and key not in files
        and item.isfile()
        and item.size < 8 << 20,
        "Unsafe module member",
      )
      data = archive.extractfile(item).read()
      check(len(data) == item.size, "Short module")
      files[key] = content(data)
      if target:
        dest = target / label / key
        dest.parent.mkdir(exist_ok=True, parents=True)
        with dest.open("xb") as fh:
          fh.write(data)
  check(
    file_sha(location) == spec["raw"] and "zephyr/module.yml" in files and any(k.startswith("dts/") for k in files),
    "No DTS root",
  )
  return dict(**spec, path=directory, files=files)


def inventory(root):
  check(not root.is_symlink() and root.is_dir(), "Missing DTS modules")
  entries = {}
  for p in root.rglob("*"):
    check(not p.is_symlink() and (p.is_file() or p.is_dir()), "Non-file in DTS root")
    if p.is_file():
      entries[p.relative_to(root).as_posix()] = file_sha(p)
  return entries


def materialize(home):
  source = home.parent / "corpus/zmk"
  cb.ledger.roster.materialize(source.with_suffix(".tgz"), source, cb.ledger.REV)
  manifest = source / "app/west.yml"
  doc = yaml.safe_load(manifest.read_bytes())["manifest"]
  projects = {p["name"]: p for p in doc["projects"]}
  servers = {p["name"]: p["url-base"] for p in doc["remotes"]}
  base = home / "west/modules"
  with TemporaryDirectory(dir=base.parent) as stage:
    folder = Path(stage) / "modules"
    records = {}
    for label, spec in WEST.items():
      p = projects[label]
      check(
        re.fullmatch(r"[a-z0-9_]+", label)
        and p["revision"] == spec["revision"]
        and servers[p["remote"]] == spec["remote"],
        "Module revision or owner changed",
      )
      records[label] = enumerate_module(home, p["path"], label, spec, folder if not base.exists() else None)
    if not base.exists():
      folder.rename(base)
  claimed = {key + "/" + name: seal for key, r in records.items() for name, seal in r["files"].items()}
  check(claimed == inventory(base), "Foreign entries or changed DTS roots")
  return dict(manifest=file_sha(manifest), modules=records, tree=fingerprint(claimed))


def dependency(path):
  parts = PurePosixPath(path)
  check(
    parts.is_absolute()
    and parts.parts[0] == "/"
    and len(parts.parts) > 2
    and parts.parts[1] in {"zmk", "zephyr"}
    and chr(0) not in path,
    "Unknown dependency root",
  )
  normalized = []
  for component in parts.parts[2:]:
    if component == "..":
      check(normalized, "File escapes the sealed tree")
      normalized.pop()
    else:
      normalized.append(component)
  check(normalized, "No selected file")
  return PurePosixPath(*parts.parts[:2], *normalized).as_posix()


def canon(home, data):
  if data["status"] != "pass":
    return data
  files = {}
  for key, seal in data["documents"].items():
    name = dependency(key)
    check(files.setdefault(name, seal) == seal, "Conflicting file aliases")
    file = None
    if name.startswith("/zmk/"):
      file = home.parent / "corpus/zmk" / name.removeprefix("/zmk/")
    elif name.startswith(MOUNT + "/"):
      file = home / "west/modules" / name.removeprefix(MOUNT + "/")
    if file:
      check(not file.is_symlink() and file_sha(file) == seal, "Unbound dependency")
  return dict(data, documents=files)


if __name__ == "__main__":
  home = Path(sys.argv[1]).resolve()
  report = materialize(home)
  print(cb.seal(home / "west/modules.json", report), report["tree"])
