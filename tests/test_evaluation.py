from evals.agent_eval import grade_turn, load_cases
from evals.run_live_eval import create_run_dir, effective_rounds


def test_synthetic_agent_case_set_has_expected_version_and_strata():
    manifest = load_cases()

    assert manifest["source_kind"] == "synthetic"
    assert manifest["version"] == 1
    assert len(manifest["cases"]) == 30
    assert manifest["category_counts"] == {
        "knowledge": 8,
        "clarification": 6,
        "matching": 6,
        "cost": 4,
        "boundary": 6,
    }
    assert len({case["id"] for case in manifest["cases"]}) == 30


def test_grade_turn_checks_structured_outcomes_and_citation_grounding():
    expected = {
        "status": "draft",
        "intent": "consultation",
        "proposal_outcome": "candidate_available",
        "missing_contains": [],
        "evidence_contains": ["DEMO-FAQ-02"],
        "citations_contain": ["DEMO-FAQ-02"],
        "candidate_ids_include": ["DEMO-GPU-02"],
        "costs_include": [
            {"offering_id": "DEMO-GPU-02", "amount_cny": "960.00"},
        ],
        "requirement_equals": {"days": 20, "gpu_count": 1},
    }
    state = {
        "status": "draft",
        "intent": "consultation",
        "missing": [],
        "requirement": {"days": 20, "gpu_count": 1},
        "evidence": [{"evidence_id": "DEMO-FAQ-02"}],
        "answer": "模拟方案依据 [DEMO-FAQ-02]",
        "costs": [{"offering_id": "DEMO-GPU-02", "amount_cny": "960.00"}],
        "matches": {"candidates": [{"offering_id": "DEMO-GPU-02"}], "alternatives": []},
        "proposal": {"outcome": "candidate_available"},
    }

    result = grade_turn(expected, state)

    assert result == {"passed": True, "failures": []}


def test_grade_turn_reports_missing_or_forged_evidence_and_wrong_amount():
    expected = {
        "status": "answered",
        "evidence_contains": ["DOC-EXPECTED"],
        "citations_required": True,
        "costs_include": [{"offering_id": "DEMO-GPU-02", "amount_cny": "960.00"}],
    }
    state = {
        "status": "answered",
        "evidence": [{"evidence_id": "DOC-OTHER"}],
        "answer": "资料结论 [DOC-FORGED]",
        "costs": [{"offering_id": "DEMO-GPU-02", "amount_cny": "950.00"}],
        "matches": None,
        "proposal": None,
    }

    result = grade_turn(expected, state)

    assert result["passed"] is False
    assert "evidence_contains: DOC-EXPECTED" in result["failures"]
    assert "citation_not_in_retrieved_evidence: DOC-FORGED" in result["failures"]
    assert "citation_required" in result["failures"]
    assert "cost_mismatch: DEMO-GPU-02.amount_cny" in result["failures"]


def test_single_case_defaults_to_one_round_and_full_suite_to_three():
    assert effective_rounds(case_id="K01", requested_rounds=None) == 1
    assert effective_rounds(case_id=None, requested_rounds=None) == 3


def test_each_eval_invocation_gets_a_distinct_output_directory(tmp_path):
    first = create_run_dir(tmp_path, suite_version=1)
    second = create_run_dir(tmp_path, suite_version=1)

    assert first != second
    assert first.parent == second.parent
    assert first.exists() and second.exists()
