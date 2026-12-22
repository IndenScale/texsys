"""Partially observed engineering models must preserve verified counterexamples."""
from dataclasses import dataclass

import pytest

from texsys.solver import Assertion, Solution, Stimulus, TestCase as Case, run_test


@dataclass
class Measurements:
  status: str

  def solve(self, stimulus):
    return Solution(self.status, stimulus.model, "fixture", "v1")


def assess(status, **values):
  return run_test(Case("mixed", Stimulus(values), Measurements(status), (
    Assertion("gap", ">=", 50, "clearance"), Assertion("width", ">=", 500, "support"),
  )))


@pytest.mark.parametrize("status", ["indeterminate", "solved"])
def test_known_violation_survives_missing_measurement(status):
  result = assess(status, gap=-70)
  assert [item.status for item in result.assertions] == ["fail", "indeterminate"]
  assert result.status == "fail"


def test_missing_measurement_does_not_pass():
  assert assess("solved", gap=70).status == "indeterminate"
  assert assess("indeterminate", gap=70, width=510).status == "indeterminate"


def test_explicit_solver_failure_cannot_turn_into_pass():
  assert assess("fail", gap=70, width=510).status == "fail"


def test_computation_error_withholds_measurements():
  result = assess("error", gap=-70, width=510)
  assert result.status == "error"
  assert not result.assertions


def test_valid_solution_still_passes():
  assert assess("solved", gap=50, width=500).status == "pass"


@pytest.mark.parametrize(("status", "tag"), [("fail", "failure"), ("indeterminate", "skipped")])
def test_junit_keeps_unrepresented_solver_verdict(tmp_path, status, tag):
  import xml.etree.ElementTree as ET
  from texsys.runner import write_junit_xml

  result = assess(status, gap=70, width=510)
  report = ET.parse(write_junit_xml(tmp_path / "report.xml", (result,)))
  assert len(report.findall(f".//{tag}")) == 1
  assert report.getroot().get("tests") == "3"


def test_junit_does_not_double_count_failed_measurements(tmp_path):
  import xml.etree.ElementTree as ET
  from texsys.runner import write_junit_xml

  report = ET.parse(write_junit_xml(tmp_path / "report.xml", (assess("indeterminate", gap=-70),)))
  assert report.getroot().get("tests") == "2"
  assert len(report.findall(".//failure")) == len(report.findall(".//skipped")) == 1
