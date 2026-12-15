"""Run the fixed synthetic agent set against the configured live model."""
import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.agent_eval import grade_turn, load_cases, summarize
from jinsuan.config import Settings
from jinsuan.datasets import DatasetStore, timestamp
from jinsuan.model import DeepSeekModel
from jinsuan.service import open_service


def effective_rounds(case_id: str | None, requested_rounds: int | None) -> int:
    rounds = requested_rounds if requested_rounds is not None else (1 if case_id else 3)
    if rounds < 1 or rounds > 3:
        raise ValueError("rounds must be between 1 and 3")
    if case_id and rounds > 1:
        raise ValueError("a single case can only run one round")
    return rounds


def create_run_dir(output_dir: Path, suite_version: int) -> Path:
    suite_dir = output_dir / f"agent-eval-v{suite_version}"
    suite_dir.mkdir(parents=True, exist_ok=True)
    run_dir = suite_dir / (
        datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S")
        + "-" + uuid4().hex[:6]
    )
    run_dir.mkdir()
    return run_dir


def clone_active_snapshot(data_dir: Path, isolated: Path):
    source = DatasetStore(data_dir)
    active = source.active("demo-v1")
    payload = source.version(active["version_id"])["payload"]
    target = DatasetStore(isolated)
    for digest in {
        row["file_sha256"] for row in payload["evidence"] if row.get("file_sha256")
    }:
        metadata, content = source.source(active["version_id"], digest)
        target.archive_source(metadata, content)
    preview = target.preview_records(
        "demo-v1", "synthetic", payload, "isolated fixed evaluation snapshot"
    )
    target.activate(preview["preview_id"])
    return active["version_id"], active["label"]


def public_turn(state: dict) -> dict:
    return {
        key: state.get(key)
        for key in (
            "status", "intent", "missing", "requirement", "evidence", "answer",
            "costs", "matches", "proposal", "trace", "tool_count", "active_seconds",
            "usage", "error", "run_id", "data_version_id", "pricing_date",
        )
    }


async def run(args):
    settings = Settings.load()
    manifest = load_cases()
    selected = manifest["cases"]
    if args.case:
        selected = [item for item in selected if item["id"] == args.case]
        if not selected:
            raise SystemExit(f"unknown case id: {args.case}")

    output_dir = settings.data_dir / "verification"
    output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = create_run_dir(output_dir, manifest["version"])
    report_path = run_dir / "report.json"
    isolated = run_dir / "state"
    snapshot_id, snapshot_label = clone_active_snapshot(settings.data_dir, isolated)
    report = {
        "suite": manifest["name"],
        "suite_version": manifest["version"],
        "source_kind": "synthetic",
        "model_id": settings.model,
        "rounds_requested": args.rounds,
        "dataset_id": "demo-v1",
        "source_snapshot_id": snapshot_id,
        "source_snapshot_label": snapshot_label,
        "started_at": timestamp(),
        "cases": [],
        "api_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "failures": [],
    }

    def save():
        report["updated_at"] = timestamp()
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    async with open_service(isolated, DeepSeekModel(settings)) as service:
        for round_number in range(1, args.rounds + 1):
            for case in selected:
                thread_id = service.create("demo-v1")["thread_id"]
                case_record = {
                    "id": case["id"],
                    "category": case["category"],
                    "complexity": case["complexity"],
                    "round": round_number,
                    "turns": [],
                    "passed": False,
                }
                report["cases"].append(case_record)
                previous_usage = {
                    "reported_calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                }
                for turn_number, turn in enumerate(case["turns"], start=1):
                    started = time.monotonic()
                    try:
                        state = await service.send(thread_id, turn["input"])
                        public = public_turn(state)
                        grade = grade_turn(turn["expected"], public)
                        usage = public.get("usage") or {}
                        usage_delta = {
                            key: max(0, int(usage.get(key, 0)) - previous_usage[key])
                            for key in previous_usage
                        }
                        previous_usage = {
                            key: int(usage.get(key, 0)) for key in previous_usage
                        }
                        report["api_calls"] += usage_delta["reported_calls"]
                        report["input_tokens"] += usage_delta["input_tokens"]
                        report["output_tokens"] += usage_delta["output_tokens"]
                    except Exception as exc:
                        public = {"status": "error", "error_type": type(exc).__name__}
                        grade = {"passed": False, "failures": ["model_or_service_error"]}
                        usage_delta = {}
                    turn_record = {
                        "turn": turn_number,
                        "input": turn["input"],
                        "expected": turn["expected"],
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        **grade,
                        "usage_delta": usage_delta,
                        "state": public,
                    }
                    case_record["turns"].append(turn_record)
                    case_record["passed"] = all(item["passed"] for item in case_record["turns"])
                    report["summary"] = summarize(report["cases"])
                    save()
                    print(json.dumps({
                        "round": round_number,
                        "case": case["id"],
                        "turn": turn_number,
                        "passed": grade["passed"],
                        "status": public["status"],
                        "failures": grade["failures"],
                    }, ensure_ascii=False), flush=True)

    report["summary"] = summarize(report["cases"])
    report["category_rounds"] = defaultdict(list)
    for item in report["cases"]:
        report["category_rounds"][item["category"]].append(item["passed"])
    report["category_rounds"] = {
        category: {
            "passed": sum(values),
            "total": len(values),
            "pass_rate": round(sum(values) / len(values), 4) if values else 0.0,
        }
        for category, values in report["category_rounds"].items()
    }
    report["finished_at"] = timestamp()
    save()
    print(json.dumps({
        "report": str(report_path),
        "passed": report["summary"]["passed"],
        "total": report["summary"]["total"],
        "api_calls": report["api_calls"],
        "input_tokens": report["input_tokens"],
        "output_tokens": report["output_tokens"],
    }, ensure_ascii=False), flush=True)
    return 0 if report["summary"]["failed"] == 0 else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, help="Number of independent rounds (default: 3 for all cases, 1 for --case)")
    parser.add_argument("--case", help="Run one case ID for a quick smoke evaluation")
    args = parser.parse_args()
    try:
        args.rounds = effective_rounds(args.case, args.rounds)
    except ValueError as exc:
        parser.error(str(exc))
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
