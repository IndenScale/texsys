"""Bind declared populations, a reported job allocation and a possibly node-local probe."""

from __future__ import annotations
import re
import shlex
from hostlist import BadHostlist, expand_hostlist


def allocation(line, number):
  fields = line.split()
  result = {"line": number, "status": "unknown"}
  if len(fields) < 5 or fields[0] != b":::DLPAL" or not fields[2].isdigit():
    return result
  if not re.fullmatch(rb"[1-9][0-9]{0,4}", fields[3]):
    return result
  hosts = fields[4]
  if len(hosts) > 1024 or not re.fullmatch(rb"[A-Za-z0-9_.,\[\]-]+", hosts):
    return result
  # Avoid Cartesian expansions. Unsupported multidimensional ranges stay unknown.
  if (
    not re.fullmatch(rb"[A-Za-z0-9_.-]+(?:\[[0-9,-]+\])?(?:,[A-Za-z0-9_.-]+(?:\[[0-9,-]+\])?)*", hosts)
    or re.search(rb"[0-9]{6}", hosts)
    and b"[" in hosts
  ):
    return result
  if sum(1 + max(0, int(b) - int(a)) for a, b in re.findall(rb"([0-9]{1,5})-([0-9]{1,5})", hosts)) > 100_000:
    return result
  try:
    expanded = expand_hostlist(hosts.decode("ascii"), allow_duplicates=True)
  except (BadHostlist, ValueError, OverflowError):
    return result
  n = int(fields[3])
  status = "consistent" if len(expanded) == len(set(expanded)) == n else "host_count_conflict"
  return dict(line=number, status=status, units=n, hosts=len(expanded), unique=len(set(expanded)))


def local_scope(context, record, marker):
  if len(context) != 2 or len(context[0]) > 8192 or len(context[1]) > 65536:
    return False
  cmd, echo = context
  if not re.match(rb"^\++ (?:/[^\s]*/)?srun ", cmd):
    return False
  try:
    words = shlex.split(cmd.decode())
    printed = shlex.split(echo.decode())
    if (
      len(printed) != 3
      or printed[:2] != ["+", "echo"]
      or printed[2].encode() != record.strip()
      or not printed[2].encode().startswith(marker)
    ):
      return False
  except (ValueError, UnicodeError):
    return False
  if not words or not words[-1].split("/")[-1] == "mlperf-sysjson.sh":
    return False
  opts = words[2:-1]
  ns = [arg for arg in opts if arg.startswith(("-N", "--nodes"))]
  tasks = [arg for arg in opts if arg.startswith(("-n", "--ntasks"))]
  return ns in (["-N1"], ["--nodes=1"]) and tasks in (["-n1"], ["--ntasks=1"])


def attach(lines, at, frame, declared, result):
  """An authenticated byte location is evidence of a statement, not of actual cluster operation."""
  if "fields" not in result:
    return
  lower = max(at - 3, 0)
  candidates = [i for i in range(lower, at) if lines[i].startswith(b":::DLPAL ")]
  if not candidates:
    return
  issues = result.setdefault("issues", {})
  if len(candidates) != 1:
    issues["allocation"] = "allocation_conflict"
    return
  index = candidates[0]
  census = allocation(lines[index], index + 1)
  result["allocation"] = census
  if census["status"] == "unknown":
    return
  if census["status"] != "consistent" or declared["units"] != census["units"]:
    issues["allocation"] = "allocation_conflict"
    return
  local = local_scope(lines[index + 1 : at], lines[at], frame.marker)
  result["local_probe"] = local
  if local and census["units"] > 1 and result["fields"].get("units") == 1:
    issues["units"] = "local_scope"
