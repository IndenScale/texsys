"""Public local API: one authority for builds, behavior experiments and checks."""

from texsys.dependencies import (add_dependency, add_registry_dependency, apply_dependency_change, dependency_status,
                                 lock_project as lock_dependencies, plan_dependency_change, remove_dependency,
                                 sync_project as sync_dependencies)
from texsys.editing import apply_edit, apply_generation, plan_edit, plan_generation, read_design
from texsys.layouts import load_project_layout, resolve_poses
from texsys.engineering import inspect_engineering, run_engineering
from texsys.execution import ExecutionResult, build_project as build, evaluate_project as evaluate
from texsys.formal import check_project as check, lint_project as lint
from texsys.project import ProjectError
from texsys.project_operations import run_project_operation
from texsys.registry import pack_package, package_details, publish_package, search_packages
from texsys.requirements import trace_requirements, verify_requirements
from texsys.signoff import (
  SignoffGateError,
  attest_signoff_deck,
  diff_signoff_decks,
  generate_signoff_keypair,
  init_signoff_deck_spec,
  load_signoff_decks,
  pack_signoff_deck,
  verify_signoff_deck,
)
from texsys.package_tests import test_capability_package

__all__ = [
  "ExecutionResult", "ProjectError", "SignoffGateError", "add_dependency", "apply_edit", "build", "check", "evaluate", "lint",
  "lock_dependencies", "plan_edit", "read_design", "remove_dependency", "sync_dependencies",
  "inspect_engineering", "run_engineering",
  "add_registry_dependency", "apply_dependency_change", "dependency_status", "plan_dependency_change",
  "pack_package", "package_details", "publish_package", "search_packages", "test_capability_package",
  "trace_requirements", "verify_requirements",
  "attest_signoff_deck", "diff_signoff_decks", "generate_signoff_keypair", "init_signoff_deck_spec",
  "load_signoff_decks", "pack_signoff_deck", "verify_signoff_deck",
  "run_project_operation", "apply_generation", "plan_generation", "load_project_layout", "resolve_poses",
]
