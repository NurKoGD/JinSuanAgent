"""Real-model milestone smoke checks; isolated from the user's active dataset."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jinsuan.config import Settings
from jinsuan.datasets import DatasetStore, timestamp
from jinsuan.model import DeepSeekModel
from jinsuan.service import open_service


async def main():
    settings = Settings.load()
    folder = settings.data_dir / "verification"
    folder.mkdir(parents=True, exist_ok=True)
    isolated = folder / "data-live-state"
    store = DatasetStore(isolated)
    original = DatasetStore(settings.data_dir)
    raw = original.version(original.active("demo-v1")["version_id"])["payload"]
    for digest in {row["file_sha256"] for row in raw["evidence"] if row.get("file_sha256")}:
        metadata, content = original.source(original.active("demo-v1")["version_id"], digest)
        store.archive_source(metadata, content)
    store.activate(store.preview_records("demo-v1", "synthetic", raw, "isolated company smoke")["preview_id"])
    report = {"started_at": timestamp(), "mode": "live_model", "cases": []}

    def save():
        (folder / "data-live-acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    async def case(service, label, query, check, thread=None):
        thread = thread or service.create()["thread_id"]
        try:
            state = await service.send(thread, query)
            passed = bool(check(state))
            record = {"name": label, "input": query, "passed": passed, "result": state}
        except Exception as exc:
            record = {"name": label, "passed": False, "error_type": type(exc).__name__}
            state = {}
        report["cases"].append(record)
        save()
        print(json.dumps({"name": label, "passed": record["passed"], "status": state.get("status")}, ensure_ascii=False), flush=True)
        return thread

    async with open_service(isolated, DeepSeekModel(settings)) as service:
        await case(service, "company_cooperation_page23", "请按公司材料介绍商业合作方向，引用资料。",
                   lambda s: s["status"] == "answered" and "DOC-f49a51977610c7ad-P023-C001" in s["answer"])
        await case(service, "schedule_conflict_pages3_5", "公司资料对内蒙古燚昇项目工期的说法是否一致？",
                   lambda s: s["status"] == "answered" and "2028" in s["answer"] and "核实" in s["answer"]
                   and {3, 5}.issubset({e["page"] for e in s["evidence"] if e.get("conflict_group")}))
        await case(service, "no_evidence", "公司董事长私人电话号码是多少？",
                   lambda s: s["status"] == "no_evidence" and not s["evidence"])
        await case(service, "investment_is_not_formal_price", "资料中B300的月租假设能作为当前正式报价吗？请说明依据。",
                   lambda s: s["status"] == "answered" and "不能" in s["answer"]
                   and "DOC-f49a51977610c7ad-P015-C001" in s["answer"])
        query = "推理验证，1张GPU，单卡最低48GiB，每天8小时，总20天，GPU资源预算1500元，地域限定演示区域A。"
        thread = await case(service, "old_price_960", query,
                            lambda s: s["status"] == "draft" and s["costs"][0]["amount_cny"] == "960.00")
        raw["prices"][1]["amount_cny"] = "7"
        service.datasets.activate(service.datasets.preview_records("demo-v1", "synthetic", raw, "price7 smoke")["preview_id"])
        await case(service, "new_price_1120", "按当前数据重新计算，客户需求全部不变。",
                   lambda s: s["status"] == "draft" and s["costs"][0]["amount_cny"] == "1120.00", thread)
        proposals = service.proposals(thread)
        report["historical_amounts"] = [item["proposal"]["costs"][0]["amount_cny"] for item in proposals]
        report["history_preserved"] = report["historical_amounts"][:2] == ["1120.00", "960.00"]
    report["passed"] = all(case["passed"] for case in report["cases"]) and report["history_preserved"]
    report["finished_at"] = timestamp()
    save()
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
