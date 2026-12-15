"""Small real-model acceptance run. This is not the full 30-case evaluation."""
import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jinsuan.config import Settings
from jinsuan.service import open_service


COMPLETE = "推理验证，需要1张GPU，单卡显存至少32GiB，每天8小时，共20天，GPU资源预算1500元。地域不限，软件兼容待验证。"
INCOMPLETE = "做推理验证，1张GPU，单卡显存至少32GiB，GPU资源预算1500元。"
NO_MATCH = "做推理验证，1张GPU，单卡显存至少160GiB，每天8小时，共20天，GPU资源预算1500元。"


def evidence(state):
    return {
        key: state.get(key) for key in (
            "thread_id", "run_id", "mode", "model_id", "status", "requirement",
            "requirement_revision", "missing", "costs", "proposal", "evidence",
            "answer", "trace", "tool_count", "active_seconds", "usage", "error",
        )
    }


async def main():
    settings = Settings.load()
    folder = settings.data_dir / "verification"
    folder.mkdir(parents=True, exist_ok=True)
    report = {
        "started_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
        "mode": "live_model", "dataset_id": "demo-v1", "source_kind": "synthetic",
        "cases": [],
    }

    def save():
        (folder / "live-acceptance.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    async def run(service, name, thread_id, text, check):
        started = time.monotonic()
        try:
            state = await service.send(thread_id, text)
            passed = bool(check(state))
            record = {
                "name": name, "input": text, "passed": passed,
                "elapsed_seconds": round(time.monotonic() - started, 2), "result": evidence(state),
            }
        except Exception as exc:
            state = None
            record = {"name": name, "input": text, "passed": False, "error_type": type(exc).__name__}
        report["cases"].append(record)
        save()
        print(json.dumps({
            "case": name, "passed": record["passed"], "status": state.get("status") if state else None,
            "seconds": record.get("elapsed_seconds"),
        }, ensure_ascii=False), flush=True)
        return state

    async with open_service() as service:
        first = service.create()["thread_id"]
        await run(
            service, "complete_consultation", first, COMPLETE,
            lambda s: s["status"] == "draft"
            and any(c["amount_cny"] == "960.00" for c in s["costs"])
            and bool(s["proposal"]["sources"]),
        )
        await run(
            service, "budget_changed", first, "预算改为800元，其余条件保持不变。",
            lambda s: s["status"] == "draft" and s["proposal"]["outcome"] == "budget_exceeded"
            and any(c["over_budget_cny"] == "160.00" for c in s["costs"])
            and s["requirement"]["days"] == 20,
        )
        pending = service.create()["thread_id"]
        before = await run(
            service, "missing_time", pending, INCOMPLETE,
            lambda s: s["status"] == "needs_input"
            and {"days", "hours_per_day"}.issubset(set(s["missing"])),
        )
        pending_run = before.get("run_id") if before else None
    # Reopen all connections to verify pending state persists independently of memory.
    async with open_service() as service:
        await run(
            service, "clarification_after_restart", pending, "每天使用8小时，共20天。",
            lambda s: s["status"] == "draft" and s["run_id"] == pending_run
            and any(c["amount_cny"] == "960.00" for c in s["costs"]),
        )
        no_match = service.create()["thread_id"]
        await run(
            service, "no_matching_offering", no_match, NO_MATCH,
            lambda s: s["status"] == "draft" and s["proposal"]["outcome"] == "no_match"
            and s["costs"] == [],
        )
        question = service.create()["thread_id"]
        await run(
            service, "cited_knowledge_answer", question, "目录启用是否表示现在有现货？",
            lambda s: s["status"] == "answered" and "[DEMO-FAQ-04]" in s["answer"],
        )
    report["passed"] = sum(item["passed"] for item in report["cases"])
    report["total"] = len(report["cases"])
    report["finished_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat()
    save()
    print(f'Real-model acceptance: {report["passed"]}/{report["total"]}', flush=True)
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
