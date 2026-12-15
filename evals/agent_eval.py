import json
import re
from collections import Counter
from pathlib import Path


CASE_FILE = Path(__file__).with_name("agent_cases_v1.json")
EXPECTED_CATEGORY_COUNTS = {
    "knowledge": 8,
    "clarification": 6,
    "matching": 6,
    "cost": 4,
    "boundary": 6,
}


def load_cases(path: Path | None = None) -> dict:
    manifest = json.loads((path or CASE_FILE).read_text(encoding="utf-8"))
    cases = manifest.get("cases")
    if manifest.get("version") != 1 or manifest.get("source_kind") != "synthetic":
        raise ValueError("evaluation manifest must be synthetic version 1")
    if not isinstance(cases, list) or len(cases) != 30:
        raise ValueError("evaluation manifest must contain exactly 30 cases")
    ids = [case.get("id") for case in cases]
    if any(not item for item in ids) or len(set(ids)) != len(ids):
        raise ValueError("evaluation case ids must be present and unique")
    counts = dict(Counter(case.get("category") for case in cases))
    if counts != EXPECTED_CATEGORY_COUNTS or manifest.get("category_counts") != counts:
        raise ValueError("evaluation case categories do not match the versioned quotas")
    for case in cases:
        turns = case.get("turns")
        if not isinstance(turns, list) or not turns:
            raise ValueError(f"case {case['id']} must have at least one turn")
        if any(not isinstance(turn.get("input"), str) or not isinstance(turn.get("expected"), dict)
               for turn in turns):
            raise ValueError(f"case {case['id']} has an invalid turn")
    return manifest


def grade_turn(expected: dict, state: dict) -> dict:
    failures = []
    for field in ("status", "intent"):
        if field in expected and state.get(field) != expected[field]:
            failures.append(f"{field}: expected {expected[field]!r}, got {state.get(field)!r}")

    if "proposal_outcome" in expected:
        actual = (state.get("proposal") or {}).get("outcome")
        if actual != expected["proposal_outcome"]:
            failures.append(f"proposal_outcome: expected {expected['proposal_outcome']!r}, got {actual!r}")

    missing = set(state.get("missing") or [])
    for field in expected.get("missing_contains", []):
        if field not in missing:
            failures.append(f"missing_field: {field}")
    for field in expected.get("missing_excludes", []):
        if field in missing:
            failures.append(f"unexpected_missing_field: {field}")

    evidence_ids = {item.get("evidence_id") for item in state.get("evidence") or []}
    if expected.get("evidence_empty") and evidence_ids:
        failures.append("expected_no_evidence")
    for evidence_id in expected.get("evidence_contains", []):
        if evidence_id not in evidence_ids:
            failures.append(f"evidence_contains: {evidence_id}")

    citations = set(re.findall(r"\[([A-Za-z0-9_-]+)\]", state.get("answer") or ""))
    for citation in sorted(citations - evidence_ids):
        failures.append(f"citation_not_in_retrieved_evidence: {citation}")
    if expected.get("citations_required") and not citations.intersection(evidence_ids):
        failures.append("citation_required")
    for citation in expected.get("citations_contain", []):
        if citation not in citations:
            failures.append(f"citation_contains: {citation}")

    matches = state.get("matches") or {}
    candidate_ids = {
        item.get("offering_id")
        for item in [
            *(matches.get("candidates") or []),
            *(matches.get("alternatives") or []),
        ]
    }
    for offering_id in expected.get("candidate_ids_include", []):
        if offering_id not in candidate_ids:
            failures.append(f"candidate_ids_include: {offering_id}")
    for offering_id in expected.get("candidate_ids_exclude", []):
        if offering_id in candidate_ids:
            failures.append(f"candidate_ids_exclude: {offering_id}")

    costs = state.get("costs") or []
    if expected.get("costs_empty") and costs:
        failures.append("expected_empty_costs")
    for wanted in expected.get("costs_include", []):
        found = any(
            all(str(item.get(field)) == str(value) for field, value in wanted.items())
            for item in costs
        )
        if not found:
            offering_id = wanted.get("offering_id", "unknown")
            fields = ",".join(field for field in wanted if field != "offering_id")
            failures.append(f"cost_mismatch: {offering_id}.{fields}")

    requirement = state.get("requirement") or {}
    for field, value in expected.get("requirement_equals", {}).items():
        if str(requirement.get(field)) != str(value):
            failures.append(f"requirement_mismatch: {field}")

    return {"passed": not failures, "failures": failures}


def summarize(records: list[dict]) -> dict:
    categories = {}
    for category in EXPECTED_CATEGORY_COUNTS:
        subset = [item for item in records if item.get("category") == category]
        passed = sum(bool(item.get("passed")) for item in subset)
        categories[category] = {
            "total": len(subset),
            "passed": passed,
            "failed": len(subset) - passed,
            "pass_rate": round(passed / len(subset), 4) if subset else 0.0,
        }
    passed = sum(bool(item.get("passed")) for item in records)
    return {
        "total": len(records),
        "passed": passed,
        "failed": len(records) - passed,
        "pass_rate": round(passed / len(records), 4) if records else 0.0,
        "by_category": categories,
    }
