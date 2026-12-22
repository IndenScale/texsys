"""Isolated Zephyr device tree build. Only JSON and passive compiler outputs leave the build directory."""

from __future__ import annotations
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess
import sys

sys.path.insert(0, "/zephyr/scripts/dts/python-devicetree/src")
from devicetree import edtlib  # noqa:E402

STAGE = Path("/tmp/build")
SOURCE = STAGE / "zephyr"
CHOSEN = {"zmk,matrix-transform", "zmk,physical-layout", "zmk,kscan", "zmk,matrix-input"}
PROPERTIES = {
  "map",
  "rows",
  "columns",
  "row-offset",
  "col-offset",
  "diode-direction",
  "display-name",
  "debounce-press-ms",
  "debounce-release-ms",
  "debounce-scan-period-ms",
  "poll-period-ms",
  "wakeup-source",
}
REFERENCES = {"transform", "kscan", "input"}
PINS = {"row-gpios", "col-gpios", "input-gpios", "output-gpios"}
UNITS = ("width", "height", "x", "y", "r", "rx", "ry")
TOOLS = Path("/methods")


def digest(path):
  return "sha256:" + sha256(path.read_bytes()).hexdigest()


def run(argv, timeout=90):
  return subprocess.run(argv, capture_output=True, timeout=timeout, text=True)


def path_for(node):
  return node.path if node else None


def grid(node):
  values = {}
  for name, prop in node.props.items():
    if name in PROPERTIES:
      values[name] = prop.val
    elif name in REFERENCES:
      values[name] = path_for(prop.val)
    elif name in PINS:
      values[name] = [
        dict(controller=x.controller.path, status=x.controller.status, tags=x.controller.compats, parameters=x.data)
        if x
        else None
        for x in prop.val
      ]
    elif name == "keys":
      values[name] = [[p.data[k] for k in UNITS] if p else None for p in prop.val]
  return dict(
    path=node.path,
    source=node.filename,
    line=node.lineno,
    binding=node.binding_path,
    active=node.status,
    tags=node.compats,
    values=values,
  )


def binary(observed):
  # dtc consumes the output from Zephyr, fdtget reads the flattened tree separately.
  dtb = "/tmp/checked.dtb"
  proc = run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb, str(SOURCE / "zephyr.dts")])
  if proc.returncode:
    return dict(status="error", message=proc.stderr[-400:])
  facts = {}
  for node in observed:
    path = node["path"]
    for field, nums in node["values"].items():
      if field not in {"map", "keys"}:
        continue
      item = run(["fdtget", "-t", "u", dtb, path, field])
      if item.returncode:
        return dict(status="error", message=item.stderr[-400:])
      numbers = [int(k) for k in item.stdout.split()]
      # Each rendered key is a phandle followed by seven literal cells.
      match = (
        nums == numbers
        if field == "map"
        else len(numbers) == 8 * len(nums)
        and all([k % 2**32 for k in q] == numbers[i * 8 + 1 : i * 8 + 8] for i, q in enumerate(nums))
      )
      if not match:
        return dict(status="fail", node=path, property=field)
      facts[path + "/" + field] = len(nums)
  return dict(status="pass", tree=digest(Path(dtb)), inspected=facts)


def host():
  # The host program uses Zephyr's actual devicetree and sys/util headers.
  # No initialization or kernel services are needed by this one function.
  headers = Path("/tmp/port/zephyr")
  headers.mkdir(parents=True)
  for n in ("kernel.h", "init.h"):
    (headers / n).touch()
  path = "/tmp/address-test"
  proc = run(
    [
      "gcc",
      "-std=gnu11",
      "-DCONFIG_ARM64=1",
      "-Werror=override-init",
      "-O1",
      "-I/tmp/port",
      "-I" + str(SOURCE / "include/generated"),
      "-I/zephyr/include",
      "-I/zmk/app/include",
      str(TOOLS / "addresses.c"),
      "-o",
      path,
    ]
  )
  if proc.returncode:
    return dict(status="indeterminate", message=proc.stderr[:830])
  trial = run([path], timeout=10)
  if trial.returncode:
    return dict(status="error", message=trial.stderr[-240:])
  orders = []
  pins = []
  transforms = {}
  for line in trial.stdout.splitlines():
    kind, *tokens = line.split()
    if kind == "layout":
      orders.append(tokens[0])
    elif kind == "pin":
      key, field, i, target, number, flags = tokens
      pins.append([key, field.replace("_", "-"), int(i), target, int(number), int(flags)])
    else:
      rows, cols, r, c, *mapping = map(int, tokens)
      if rows * cols != len(mapping) or kind in transforms:
        raise ValueError("Malformed address outputs")
      transforms[kind] = dict(rows=rows, columns=cols, row_offset=r, col_offset=c, positions=mapping)
  return dict(status="pass", layouts=orders, pins=pins, transforms=transforms)


def extract(board, shield):
  cmd = ["cmake", "-S", "/tools", "-B", str(STAGE), "-G", "Ninja", "-DBOARD=" + board]
  if shield:
    cmd.append("-DSHIELD=" + shield)
  result = run(cmd)
  trace = result.stdout + "\n" + result.stderr
  observation = dict(
    command=cmd,
    code=result.returncode,
    board=board,
    shield=shield,
    inputs=[
      line[3:]
      for line in trace.splitlines()
      if line.startswith(
        ("-- Board:", "-- Shield(s):", "-- Found BOARD.dts:", "-- Found devicetree overlay:", "-- Using keymap file:")
      )
    ],
  )
  if result.returncode:
    return dict(observation, status="indeterminate", message=trace[-1200:])
  observed = edtlib.EDT(
    str(SOURCE / "zephyr.dts.pre"),
    ["/zmk/app/dts/bindings", "/zmk/app/module/dts/bindings", "/zephyr/dts/bindings"],
    default_prop_types=True,
    infer_binding_for_paths=["/zephyr,user"],
  )
  chosen = {k: v.path for k, v in observed.chosen_nodes.items() if k in CHOSEN}
  nodes = []
  layer_counts = {}
  for node in observed.nodes:
    if any(
      tag.startswith(("zmk,kscan", "zmk,matrix-transform", "zmk,physical-layout", "zmk,matrix-input"))
      for tag in node.compats
    ):
      nodes.append(grid(node))
    if "zmk,keymap" in node.compats and node.status == "okay":
      for layer in node.children.values():
        if "bindings" in layer.props and layer.status == "okay":
          layer_counts[layer.path] = len(layer.props["bindings"].val)
  outputs = ["zephyr.dts", "zephyr.dts.pre", "include/generated/zephyr/devicetree_generated.h"]
  components = (SOURCE / "zephyr.dts.d").read_text().replace(chr(92) + "\n", " ").split()[1:]
  dependencies = {v: digest(Path(v)) for v in components if v.startswith(("/zmk/", "/zephyr/"))}
  return dict(
    observation,
    status="pass",
    attachments={v: digest(SOURCE / v) for v in outputs},
    documents=dependencies,
    chosen=chosen,
    layer_sizes=layer_counts,
    nodes=nodes,
    binary=binary(nodes),
    host=host(),
  )


if __name__ == "__main__":
  if not all(re.fullmatch(r"[a-zA-Z0-9_.@/-]*", t) and ".." not in t for t in sys.argv[1:]):
    raise ValueError("Unexpected identifier")
  print(json.dumps(extract(*sys.argv[1:]), sort_keys=True, ensure_ascii=True, allow_nan=False))
