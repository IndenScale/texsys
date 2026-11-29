from texsys.results import engineering_result


def test_result_assessment_uses_shared_status_precedence() -> None:
  checks = [{"status": "pass"}, {"status": "indeterminate"}, {"status": "fail"}]
  result = engineering_result(checks=checks, execution="completed", execution_status="error")
  assert result["assessment"] == "error"
  assert result["checks"] == checks


def test_result_without_checks_is_indeterminate() -> None:
  result = engineering_result(checks=[], execution="completed")
  assert result["assessment"] == "indeterminate"
  assert "verification" not in result
