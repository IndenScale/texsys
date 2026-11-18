"""Pytest client for the desktop workspace handlers, using the current test interpreter as Sidecar."""
from pathlib import Path
import sys

import pytest

from texsys.project import ProjectError
from texsys.studio.runtime import Conflict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from studio_probe import ProbeError, studio_probe  # noqa: E402


@pytest.fixture(scope="module")
def desktop_services():
  global _request
  with studio_probe() as _request:
    yield


def call(root, method, *, build="build", query=None, body=None):
  try:
    return _request(root, method, build=build, query=query, body=body)
  except ProbeError as error:
    raise (Conflict if error.status == 409 else ProjectError)(str(error)) from error


def project_file(root, path, build, *, known=""):
  return call(root, "files.read", build=build, query={"path": path, "revision": known})


def project_files(root, build):
  return call(root, "files.list", build=build)


def file_operation(root, build, request):
  return call(root, "files.change", build=build, body=request)


def search_project(root, build, q, *, case_sensitive=False, whole_word=False, regex=False, include="", exclude=""):
  return call(root, "search.query", build=build, query={
      "q": q, "case": str(case_sensitive).lower(), "word": str(whole_word).lower(),
      "regex": str(regex).lower(), "include": include, "exclude": exclude})


def replacement(root, build, request):
  return call(root, "search.replace", build=build, body=request)


def source_status(root, build):
  return call(root, "git.status", build=build)


def source_diff(root, build, path, staged=False):
  return call(root, "git.diff", build=build, query={"path": path, "staged": str(staged).lower()})


def source_operation(root, build, request):
  return call(root, "git.change", build=build, body=request)


def source_branches(root):
  return call(root, "git.branches")


def source_history(root, limit=50, path=None):
  return call(root, "git.history", query={"limit": limit, "path": path})


def source_commit_diff(root, id, path=None):
  return call(root, "git.commitDiff", query={"id": id, "path": path})


def staged_commit_diff(root, build, snapshot):
  return call(root, "git.stagedCommitDiff", build=build, body={"snapshot": snapshot})


def switch_source_branch(project, request):
  return call(project.root, "git.checkout", build=project.build, body=request)


def run_terminal_command(root, request):
  return call(root, "terminal.run", body=request)
