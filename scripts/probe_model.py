"""One real-model capability probe, without printing provider errors or secrets."""
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from jinsuan.config import Settings
from jinsuan.model import DeepSeekModel
from jinsuan.tools import tool_schemas


async def main():
    settings = Settings.load()
    model = DeepSeekModel(settings)
    report = {"model_id": model.model_id, "mode": model.mode}
    try:
        extraction, raw = await model.extract(
            "推理验证，需要1张GPU，单卡显存至少32GiB，每天8小时，共20天，GPU资源预算1500元。", {}
        )
        report["extraction"] = extraction.model_dump(mode="json")
        report["usage"] = getattr(raw, "usage_metadata", None)
        schemas = tool_schemas()
        messages = [
            SystemMessage(content="这是接口探测。必须调用search_knowledge工具查询算力费用，收到结果后只说明所见，不猜测。"),
            HumanMessage(content="查一下算力费用。"),
        ]
        response = await model.client.bind_tools(
            [schemas[0]], tool_choice="search_knowledge"
        ).ainvoke(messages)
        report["tool_calls"] = response.tool_calls
        if response.tool_calls:
            messages.append(response)
            for invocation in response.tool_calls:
                messages.append(ToolMessage(
                    content=json.dumps({"probe_only": True, "note": "模拟接口探针，非业务证据"}, ensure_ascii=False),
                    tool_call_id=invocation["id"],
                ))
            final = await model.client.ainvoke(messages)
            report["tool_result_followup"] = bool(final.content)
        report["passed"] = (
            extraction.updates.days == 20
            and str(extraction.updates.min_vram_gib) == "32"
            and bool(response.tool_calls)
            and report.get("tool_result_followup", False)
        )
    except Exception as exc:
        report.update(passed=False, error_type=type(exc).__name__)
    report["time"] = datetime.now(timezone(timedelta(hours=8))).isoformat()
    folder = settings.data_dir / "verification"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model-probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
