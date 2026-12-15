"""Compare raw FTS5 with the current synonym and short-term retrieval path."""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.retrieval_eval import (
    fts5_keyword_baseline,
    load_retrieval_cases,
    score_query,
    summarize_method,
)
from jinsuan.config import Settings
from jinsuan.data import Catalog
from jinsuan.datasets import DatasetStore, timestamp


def summarize_by_category(records: list[dict], method: str) -> dict:
    result = {}
    categories = sorted({item["category"] for item in records})
    for category in categories:
        subset = [item for item in records if item["category"] == category]
        result[category] = summarize_method(subset, method)
    return result


def main():
    settings = Settings.load()
    manifest = load_retrieval_cases()
    source = DatasetStore(settings.data_dir)
    active = source.active("demo-v1")
    snapshot = source.version(active["version_id"])
    payload = snapshot["payload"]
    available = {item["evidence_id"] for item in payload["evidence"]}
    expected = {
        item for case in manifest["cases"] for item in case["expected_ids"]
    }
    missing = sorted(expected - available)
    if missing:
        raise SystemExit("active snapshot is missing expected evidence IDs: " + ", ".join(missing))

    base = settings.data_dir / "verification" / "retrieval-compare-v1"
    base.mkdir(parents=True, exist_ok=True)
    run_dir = base / (
        datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S")
        + "-" + uuid4().hex[:6]
    )
    run_dir.mkdir()
    catalog = Catalog.from_records(run_dir / "retrieval-index.db", payload)
    records = []
    for case in manifest["cases"]:
        started = time.perf_counter()
        baseline_ids = fts5_keyword_baseline(
            catalog, case["query"], "demo-v1", k=5
        )
        baseline_ms = (time.perf_counter() - started) * 1000

        started = time.perf_counter()
        current_items = catalog.search(case["query"], "demo-v1")
        current_ids = [item["evidence_id"] for item in current_items[:5]]
        current_ms = (time.perf_counter() - started) * 1000

        records.append({
            "id": case["id"],
            "category": case["category"],
            "query": case["query"],
            "expected_ids": case["expected_ids"],
            "baseline": {
                **score_query(baseline_ids, case["expected_ids"]),
                "result_ids": baseline_ids,
                "elapsed_ms": round(baseline_ms, 3),
            },
            "current": {
                **score_query(current_ids, case["expected_ids"]),
                "result_ids": current_ids,
                "returned_count_including_conflict_companions": len(current_items),
                "elapsed_ms": round(current_ms, 3),
            },
        })

    report = {
        "suite": manifest["name"],
        "suite_version": manifest["version"],
        "query_source_kind": manifest["query_source_kind"],
        "method_scope": manifest["method_scope"],
        "corpus": {
            "dataset_id": "demo-v1",
            "version_id": active["version_id"],
            "label": active["label"],
            "offerings": len(payload["offerings"]),
            "prices": len(payload["prices"]),
            "evidence": len(payload["evidence"]),
            "origin_kinds": sorted({item["source_kind"] for item in payload["evidence"]}),
        },
        "k": 5,
        "baseline_method": "raw SQLite FTS5 trigram keyword match; no synonym or short-term fallback",
        "current_method": "Catalog.search with synonym expansion, short-term fallback and conflict companions",
        "baseline_summary": summarize_method(records, "baseline"),
        "current_summary": summarize_method(records, "current"),
        "baseline_by_category": summarize_by_category(records, "baseline"),
        "current_by_category": summarize_by_category(records, "current"),
        "queries": records,
        "finished_at": timestamp(),
    }
    report_path = run_dir / "retrieval-comparison.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "report": str(report_path),
        "queries": len(records),
        "baseline": report["baseline_summary"],
        "current": report["current_summary"],
        "scope": report["method_scope"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
