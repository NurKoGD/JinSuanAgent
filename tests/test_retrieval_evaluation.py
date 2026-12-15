from evals.retrieval_eval import load_retrieval_cases, score_query


def test_retrieval_case_set_is_versioned_and_uses_explicit_synthetic_queries():
    manifest = load_retrieval_cases()

    assert manifest["version"] == 1
    assert manifest["query_count"] == 24
    assert manifest["method_scope"] == "lexical_ablation_not_vector_semantic_search"
    assert len({case["id"] for case in manifest["cases"]}) == 24
    assert all(case["expected_ids"] for case in manifest["cases"])


def test_retrieval_metrics_measure_recall_hit_and_reciprocal_rank():
    result = score_query(["DOC-A", "DOC-B", "DOC-C"], ["DOC-B", "DOC-D"], k=3)

    assert result == {
        "hit_at_k": True,
        "recall_at_k": 0.5,
        "reciprocal_rank": 0.5,
        "relevant_found": ["DOC-B"],
    }


def test_retrieval_metrics_return_zero_when_no_expected_source_is_found():
    result = score_query(["DOC-A", "DOC-B"], ["DOC-X"], k=2)

    assert result == {
        "hit_at_k": False,
        "recall_at_k": 0.0,
        "reciprocal_rank": 0.0,
        "relevant_found": [],
    }


def test_current_synonym_search_recovers_paraphrase_missed_by_raw_fts5(tmp_path):
    from evals.retrieval_eval import fts5_keyword_baseline
    from jinsuan.data import Catalog

    catalog = Catalog.demo(tmp_path / "knowledge.db")

    baseline = fts5_keyword_baseline(catalog, "显存适配", "demo-v1")
    current = [item["evidence_id"] for item in catalog.search("显存适配", "demo-v1")]

    assert "DEMO-FAQ-03" not in baseline
    assert "DEMO-FAQ-03" in current
