import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

from jinsuan.ingestion import normalized


RETRIEVAL_CASE_FILE = Path(__file__).with_name("retrieval_cases_v1.json")
RETRIEVAL_METHOD_SCOPE = "lexical_ablation_not_vector_semantic_search"


def load_retrieval_cases(path: Path | None = None) -> dict:
    manifest = json.loads((path or RETRIEVAL_CASE_FILE).read_text(encoding="utf-8"))
    cases = manifest.get("cases")
    if manifest.get("version") != 1 or manifest.get("method_scope") != RETRIEVAL_METHOD_SCOPE:
        raise ValueError("retrieval manifest has an unsupported version or method scope")
    if not isinstance(cases, list) or len(cases) != 24:
        raise ValueError("retrieval manifest must contain exactly 24 queries")
    ids = [case.get("id") for case in cases]
    if any(not item for item in ids) or len(set(ids)) != len(ids):
        raise ValueError("retrieval query ids must be present and unique")
    counts = dict(Counter(case.get("category") for case in cases))
    if manifest.get("query_count") != len(cases) or manifest.get("category_counts") != counts:
        raise ValueError("retrieval query counts do not match the manifest")
    for case in cases:
        if not isinstance(case.get("query"), str) or not case.get("expected_ids"):
            raise ValueError(f"retrieval query {case['id']} is incomplete")
    return manifest


def fts5_keyword_baseline(catalog, query: str, dataset_id: str, k: int = 5) -> list[str]:
    query = normalized(query)
    terms = set(re.findall(r"[a-zA-Z0-9_-]+|[\u4e00-\u9fff]+", query))
    long_terms = [term for term in terms if len(term) >= 3]
    if not long_terms:
        return []
    expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in long_terms)
    with sqlite3.connect(catalog.db_path) as db:
        rows = db.execute(
            "SELECT evidence_id FROM knowledge WHERE knowledge MATCH ? AND dataset_id = ?",
            (expression, dataset_id),
        )
        found = {row[0] for row in rows}
    matches = [
        item for item in catalog.evidence
        if item.dataset_id == dataset_id and item.evidence_id in found
    ]
    matches.sort(
        key=lambda item: sum(term.lower() in normalized(item.text).lower() for term in terms),
        reverse=True,
    )
    return [item.evidence_id for item in matches[:k]]


def score_query(result_ids: list[str], expected_ids: list[str], k: int = 5) -> dict:
    ranked = result_ids[:k]
    expected = set(expected_ids)
    relevant = [item for item in ranked if item in expected]
    first_rank = next((index for index, item in enumerate(ranked, start=1) if item in expected), None)
    return {
        "hit_at_k": bool(relevant),
        "recall_at_k": round(len(set(relevant)) / len(expected), 4) if expected else 0.0,
        "reciprocal_rank": round(1 / first_rank, 4) if first_rank else 0.0,
        "relevant_found": relevant,
    }


def summarize_method(records: list[dict], method: str) -> dict:
    rows = [item[method] for item in records]
    total = len(rows)
    return {
        "queries": total,
        "hit_at_5": round(sum(item["hit_at_k"] for item in rows) / total, 4) if total else 0.0,
        "recall_at_5": round(sum(item["recall_at_k"] for item in rows) / total, 4) if total else 0.0,
        "mrr_at_5": round(sum(item["reciprocal_rank"] for item in rows) / total, 4) if total else 0.0,
    }
