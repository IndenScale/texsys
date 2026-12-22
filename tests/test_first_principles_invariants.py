from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_MD_PATH = REPO_ROOT / "spec/standards/00-first-principles-invariants-and-fmea.md"
REGISTRY_JSON_PATH = REPO_ROOT / "spec/standards/invariants-registry.json"

EXPECTED_DOMAINS = {
    "structure",
    "electrical",
    "thermal",
    "fire_lightning",
    "seismic_nvh",
    "spatial",
    "controls_trust",
}
VALID_SEVERITIES = {"S1", "S2", "S3", "S4"}
VALID_TIERS = {"L0", "L1", "L2", "L3"}
INVARIANT_ID_PATTERN = re.compile(r"^INV-[A-Z]{3}-\d{3}$")
MD_HEADING_PATTERN = re.compile(r"^### `(INV-[A-Z]{3}-\d{3})`\s+.+$", re.MULTILINE)


def _load_registry() -> dict:
    assert REGISTRY_JSON_PATH.is_file(), f"Missing registry JSON: {REGISTRY_JSON_PATH}"
    return json.loads(REGISTRY_JSON_PATH.read_text(encoding="utf-8"))


def _load_spec_markdown() -> str:
    assert SPEC_MD_PATH.is_file(), f"Missing spec markdown: {SPEC_MD_PATH}"
    return SPEC_MD_PATH.read_text(encoding="utf-8")


def test_registry_schema_and_seven_domain_coverage() -> None:
    data = _load_registry()

    assert isinstance(data.get("schema_version"), str) and data["schema_version"].strip()
    assert data.get("spec_document") == "spec/standards/00-first-principles-invariants-and-fmea.md"

    domains = data.get("domains")
    assert isinstance(domains, list) and len(domains) == 7
    domain_ids = [d["id"] for d in domains]
    assert len(set(domain_ids)) == 7
    assert set(domain_ids) == EXPECTED_DOMAINS
    for d in domains:
        assert isinstance(d.get("index"), int)
        assert isinstance(d.get("name_zh"), str) and d["name_zh"].strip()
        assert isinstance(d.get("name_en"), str) and d["name_en"].strip()

    invariants = data.get("invariants")
    assert isinstance(invariants, list) and 28 <= len(invariants) <= 45

    counts_by_domain: dict[str, int] = {d: 0 for d in EXPECTED_DOMAINS}
    seen_ids: set[str] = set()
    for inv in invariants:
        inv_id = inv.get("id")
        assert isinstance(inv_id, str) and INVARIANT_ID_PATTERN.match(inv_id), f"Invalid id: {inv_id}"
        assert inv_id not in seen_ids, f"Duplicate invariant id: {inv_id}"
        seen_ids.add(inv_id)

        domain = inv.get("domain")
        assert domain in EXPECTED_DOMAINS, f"Unknown domain {domain} in {inv_id}"
        counts_by_domain[domain] += 1

    for domain, count in counts_by_domain.items():
        assert count >= 3, f"Domain {domain} has only {count} invariants (expected >= 3)"


def test_every_invariant_has_required_fields() -> None:
    data = _load_registry()

    for inv in data["invariants"]:
        inv_id = inv["id"]
        assert isinstance(inv.get("title"), str) and inv["title"].strip(), f"{inv_id}: empty title"
        assert isinstance(inv.get("physics_equation"), str) and inv["physics_equation"].strip(), (
            f"{inv_id}: empty physics_equation"
        )
        assert isinstance(inv.get("boundary_condition"), str) and inv["boundary_condition"].strip(), (
            f"{inv_id}: empty boundary_condition"
        )

        fmea = inv.get("fmea")
        assert isinstance(fmea, dict), f"{inv_id}: missing fmea"
        assert isinstance(fmea.get("failure_mode"), str) and fmea["failure_mode"].strip()
        assert fmea.get("severity") in VALID_SEVERITIES, f"{inv_id}: invalid severity {fmea.get('severity')}"
        assert isinstance(fmea.get("consequence"), str) and fmea["consequence"].strip()

        std = inv.get("standards_comparison")
        assert isinstance(std, dict), f"{inv_id}: missing standards_comparison"
        refs = std.get("references")
        assert isinstance(refs, list) and len(refs) >= 1 and all(isinstance(r, str) and r.strip() for r in refs), (
            f"{inv_id}: empty standards references"
        )
        assert isinstance(std.get("stricter_than_code"), str) and std["stricter_than_code"].strip(), (
            f"{inv_id}: empty stricter_than_code"
        )
        assert isinstance(std.get("more_flexible_than_code"), str) and std["more_flexible_than_code"].strip(), (
            f"{inv_id}: empty more_flexible_than_code"
        )

        assert isinstance(inv.get("review_scope"), str) and inv["review_scope"].strip()
        rule_ids = inv.get("rule_ids")
        fields = inv.get("result_fields", [])
        assert isinstance(rule_ids, list) and isinstance(fields, list)
        assert bool(rule_ids) != bool(fields), f"{inv_id}: require either rules or result fields"
        assert not fields, f"{inv_id}: all registered failure modes require explicit rules"
        if inv_id == "INV-STR-005":
            assert set(rule_ids) == {"AIDC_LATERAL_BEARING", "AIDC_LATERAL_SLIDING", "AIDC_LATERAL_CONTACT"}
        if inv_id == "INV-SPA-005":
            assert set(rule_ids) == {"EGR-EXIT-ACCESS-001", "EGR-COMMON-ACCESS-001", "EGR-CLEAR-WIDTH-001", "EGR-SHARED-CAPACITY-001"}
        keys = rule_ids or fields
        assert len(set(keys)) == len(keys) and all(isinstance(k, str) and k.strip() for k in keys)

        solver = inv.get("solver_mapping")
        assert isinstance(solver, dict), f"{inv_id}: missing solver_mapping"
        assert isinstance(solver.get("package"), str) and solver["package"].strip()
        assert isinstance(solver.get("module"), str) and solver["module"].strip()
        assert set(solver.get("rule_modules", {})) <= set(rule_ids)
        assert solver.get("tier") in VALID_TIERS, f"{inv_id}: invalid solver tier {solver.get('tier')}"


def test_markdown_and_registry_one_to_one_consistency() -> None:
    data = _load_registry()
    md_text = _load_spec_markdown()

    registry_ids = [inv["id"] for inv in data["invariants"]]
    md_ids = MD_HEADING_PATTERN.findall(md_text)

    assert len(md_ids) == len(set(md_ids)), "Duplicate invariant headings found in markdown spec"
    assert set(md_ids) == set(registry_ids), (
        f"Mismatch between markdown ({set(md_ids) - set(registry_ids)}) "
        f"and registry ({set(registry_ids) - set(md_ids)})"
    )
    assert md_ids == registry_ids, "Invariant order in markdown should match invariants-registry.json"

    # Verify each invariant section in markdown explicitly covers all 4 mandatory subsections.
    matches = list(MD_HEADING_PATTERN.finditer(md_text))
    for idx, match in enumerate(matches):
        inv_id = match.group(1)
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md_text)
        section = md_text[start:end]
        item = data["invariants"][idx]
        assert match.group(0).endswith(item["title"])
        assert item["review_scope"] in section
        assert f"`{item['fmea']['severity']}`" in section
        mapping = section.split("可执行规则 ID 与求解器映射", 1)[1].split("复核边界", 1)[0]
        assert re.findall(r"`([^`]+)`", mapping) == [
            *(item["rule_ids"] or item["result_fields"]),
            item["solver_mapping"]["module"],
            item["solver_mapping"]["tier"],
        ], inv_id
        assert "第一性原理物理方程与边界" in section, f"{inv_id}: missing physics section in markdown"
        assert "失效模式与后果分级（FMEA）" in section, f"{inv_id}: missing FMEA section in markdown"
        assert "比国标更严格" in section, f"{inv_id}: missing stricter-than-code note in markdown"
        assert "比国标更灵活" in section, f"{inv_id}: missing more-flexible-than-code note in markdown"
        assert "可执行规则 ID 与求解器映射" in section, f"{inv_id}: missing rule/solver mapping in markdown"


def test_referenced_solver_packages_exist() -> None:
    data = _load_registry()

    for inv in data["invariants"]:
        inv_id = inv["id"]
        pkg = inv["solver_mapping"]["package"]
        if pkg == "src/texsys":
            pkg_dir = REPO_ROOT / "src" / "texsys"
        else:
            pkg_dir = REPO_ROOT / "packages" / pkg
        assert pkg_dir.is_dir(), f"{inv_id}: referenced solver package directory does not exist: {pkg_dir}"
