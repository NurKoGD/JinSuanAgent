from contextlib import asynccontextmanager

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command


COMPLETE = {
    "purpose": "inference_validation", "gpu_count": 1,
    "min_vram_gib": "32", "hours_per_day": "8", "days": 20, "budget_cny": "1500",
}


def call(name, args=None, index=0):
    return AIMessage(content="", tool_calls=[{
        "name": name, "args": args or {}, "id": f"call-{index}", "type": "tool_call",
    }])


class ScriptedModel:
    mode = "test_double"
    model_id = "scripted-boundary"

    def __init__(self, updates, replies=None, intent="consultation"):
        self.updates = list(updates)
        self.replies = list(replies or [])
        self.intent = intent

    async def extract(self, text, current):
        from jinsuan.models import Extraction

        return Extraction(intent=self.intent, updates=self.updates.pop(0), query=text), None

    async def respond(self, messages, schemas):
        return self.replies.pop(0)


def normal_script():
    return [
        call("search_knowledge", {"query": "算力费用适配"}),
        call("find_offerings", index=1),
        call("estimate_cost", {"offering_id": "DEMO-GPU-02"}, 2),
        call("estimate_cost", {"offering_id": "DEMO-GPU-03"}, 3),
        call("build_proposal", {"evidence_ids": ["DEMO-FAQ-01", "DEMO-FAQ-02"]}, 4),
        AIMessage(content="已形成模拟方案，引用 [DEMO-FAQ-01] [DEMO-FAQ-02]。"),
    ]


@asynccontextmanager
async def opened(tmp_path, model):
    from jinsuan.agent import build_graph
    from jinsuan.data import Catalog

    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db")) as saver:
        yield build_graph(model, Catalog.demo(tmp_path / "knowledge.db"), saver)


def start_input(text="simulate"):
    from jinsuan.agent import new_turn

    return new_turn(text, "demo-v1")


async def test_graph_uses_tools_and_authoritative_costs(tmp_path):
    model = ScriptedModel([COMPLETE], normal_script())
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "one"}})
        assert result["status"] == "draft"
        assert result["proposal"]["costs"][0]["amount_cny"] == "960.00"
        assert result["proposal"]["source_kind"] == "synthetic"
        assert result["tool_count"] == 5
        assert result["mode"] == "test_double"


async def test_clarification_survives_reopened_checkpoint(tmp_path):
    incomplete = {key: value for key, value in COMPLETE.items() if key not in {"days", "hours_per_day"}}
    config = {"configurable": {"thread_id": "pending"}}
    async with opened(tmp_path, ScriptedModel([incomplete])) as graph:
        result = await graph.ainvoke(start_input("test"), config)
        assert result["status"] == "needs_input"
        assert set(result["missing"]) == {"days", "hours_per_day"}
        assert result["__interrupt__"]
        assert result["dialogue"][-1]["role"] == "assistant"
        assert "小时" in result["dialogue"][-1]["text"]
        run_id = result["run_id"]
    async with opened(tmp_path, ScriptedModel([{"days": 20, "hours_per_day": "8"}], normal_script())) as graph:
        result = await graph.ainvoke(Command(resume="每天8小时，共20天"), config)
        assert result["status"] == "draft"
        assert result["run_id"] == run_id
        assert result["requirement"]["days"] == 20
        assert result["proposal"]["costs"][0]["amount_cny"] == "960.00"


async def test_budget_change_invalidates_previous_outputs(tmp_path):
    model = ScriptedModel([COMPLETE, {"budget_cny": "800"}], normal_script() + normal_script())
    config = {"configurable": {"thread_id": "change"}}
    async with opened(tmp_path, model) as graph:
        before = await graph.ainvoke(start_input(), config)
        after = await graph.ainvoke(start_input("预算改为800元"), config)
        assert after["requirement_revision"] > before["requirement_revision"]
        assert after["proposal"]["costs"][0]["over_budget_cny"] == "160.00"
        assert after["proposal"]["requirements"]["days"] == 20
        assert after["proposal"]["run_id"] != before["proposal"]["run_id"]
        history = [entry async for entry in graph.aget_state_history(config)]
        assert any(entry.values.get("proposal", {}).get("run_id") == before["run_id"]
                   for entry in history if entry.values.get("proposal"))


async def test_unknown_tool_and_premature_proposal_do_not_produce_draft(tmp_path):
    model = ScriptedModel([COMPLETE], [
        call("execute_python", {"code": "1+1"}),
        call("build_proposal", {"evidence_ids": ["INVENTED"]}, 1),
        AIMessage(content="无法完成方案。"),
    ])
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "bad"}})
        assert result["status"] == "partial"
        assert result["proposal"] is None
        assert any(item.get("error") == "unknown_tool" for item in result["trace"])


async def test_tool_limit_stops_the_loop(tmp_path):
    model = ScriptedModel([COMPLETE], [
        call("search_knowledge", {"query": "算力"}, i) for i in range(20)
    ])
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "loop"}})
        assert result["tool_count"] == 8
        assert result["status"] == "partial"
        assert result["proposal"] is None


async def test_forged_citation_rejected_even_if_model_finishes(tmp_path):
    model = ScriptedModel([{}], [
        call("search_knowledge", {"query": "算力"}),
        AIMessage(content="正式报价已确认 [FAKE-SOURCE-999]。"),
    ], intent="knowledge")
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input("算力"), {"configurable": {"thread_id": "citation"}})
        assert result["status"] == "partial"
        assert "FAKE-SOURCE-999" not in result["answer"]


async def test_source_prefix_is_accepted_without_bypassing_citation_validation(tmp_path):
    model = ScriptedModel([{}], [
        call("search_knowledge", {"query": "算力"}),
        AIMessage(content="这只是模拟资料 [来源 DEMO-FAQ-01]。"),
    ], intent="knowledge")
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input("算力"), {"configurable": {"thread_id": "prefix"}})
        assert result["status"] == "answered"
        assert "[DEMO-FAQ-01]" in result["answer"]


async def test_forged_prefixed_citation_is_rejected(tmp_path):
    model = ScriptedModel([{}], [
        call("search_knowledge", {"query": "算力"}),
        AIMessage(content="说明 [DEMO-FAQ-01] [来源 FAKE-SOURCE-999]。"),
    ], intent="knowledge")
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input("算力"), {"configurable": {"thread_id": "fake-prefix"}})
        assert result["status"] == "partial"
        assert "FAKE-SOURCE" not in result["answer"]


async def test_model_failure_is_visible_without_leaking_exception(tmp_path):
    class BrokenModel(ScriptedModel):
        async def extract(self, text, current):
            raise RuntimeError("sensitive-provider-response")

    async with opened(tmp_path, BrokenModel([])) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "fail"}})
        assert result["status"] == "error"
        assert "sensitive-provider-response" not in result["answer"]


async def test_thread_requirements_are_isolated(tmp_path):
    model = ScriptedModel([COMPLETE, {"purpose": "inference_validation"}], normal_script())
    async with opened(tmp_path, model) as graph:
        await graph.ainvoke(start_input(), {"configurable": {"thread_id": "full"}})
        result = await graph.ainvoke(start_input("测试"), {"configurable": {"thread_id": "empty"}})
        assert result["status"] == "needs_input"
        assert result["requirement"]["budget_cny"] is None


async def test_rejected_offering_does_not_poison_corrected_proposal(tmp_path):
    replies = normal_script()
    replies.insert(2, call("estimate_cost", {"offering_id": "NOT-A-CANDIDATE"}, 9))
    model = ScriptedModel([COMPLETE], replies)
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "corrected"}})
        assert result["status"] == "draft"
        assert result["proposal"]["outcome"] == "candidate_available"
        assert result["proposal"]["cost_errors"] == {}


async def test_successful_estimate_clears_transient_price_error(tmp_path, monkeypatch):
    from jinsuan.data import Catalog

    original = Catalog.price_for
    attempts = 0

    def transient(self, offering_id, dataset_id, as_of=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ValueError("price temporarily unavailable")
        return original(self, offering_id, dataset_id, as_of)

    monkeypatch.setattr(Catalog, "price_for", transient)
    replies = normal_script()
    replies.insert(3, call("estimate_cost", {"offering_id": "DEMO-GPU-02"}, 9))
    async with opened(tmp_path, ScriptedModel([COMPLETE], replies)) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "price-retry"}})
        assert result["status"] == "draft"
        assert result["proposal"]["cost_errors"] == {}


async def test_tool_deadline_prevents_later_tools(tmp_path, monkeypatch):
    import time
    from jinsuan.data import Catalog
    from jinsuan.agent import new_turn

    def slow_search(self, query, dataset_id):
        time.sleep(0.15)
        return []

    class BatchModel(ScriptedModel):
        async def respond(self, messages, schemas):
            return AIMessage(content="", tool_calls=[
                {"name": "search_knowledge", "args": {"query": "算力"}, "id": "first"},
                {"name": "find_offerings", "args": {}, "id": "second"},
            ])

    monkeypatch.setattr(Catalog, "search", slow_search)
    async with opened(tmp_path, BatchModel([COMPLETE])) as graph:
        payload = new_turn("test")
        payload["active_seconds"] = 119.95
        result = await graph.ainvoke(payload, {"configurable": {"thread_id": "deadline"}})
        assert result["status"] == "partial"
        assert result["tool_count"] == 1
        assert result["matches"] is None
        assert result["error"] == "active_time_exceeded"


async def test_provider_connection_error_is_retried_once(tmp_path):
    from openai import APIConnectionError
    from httpx2 import Request

    class RecoveringModel(ScriptedModel):
        attempts = 0

        async def extract(self, text, current):
            self.attempts += 1
            if self.attempts == 1:
                raise APIConnectionError(request=Request("POST", "https://api.example.invalid"))
            return await super().extract(text, current)

    model = RecoveringModel([COMPLETE], normal_script())
    async with opened(tmp_path, model) as graph:
        result = await graph.ainvoke(start_input(), {"configurable": {"thread_id": "retry"}})
        assert result["status"] == "draft"
        assert result["retry_count"] == 1
        assert model.attempts == 2


def test_single_card_memory_phrase_does_not_infer_gpu_count():
    from jinsuan.agent import _sanitize_extraction
    from jinsuan.models import Extraction

    extraction = Extraction(
        intent="consultation",
        updates={"gpu_count": 1, "min_vram_gib": "32"},
    )
    updates, _, _ = _sanitize_extraction("单卡显存至少32GiB", extraction)
    assert "gpu_count" not in updates
    assert updates["min_vram_gib"] == 32


def test_one_single_card_is_an_explicit_gpu_count():
    from jinsuan.agent import _sanitize_extraction
    from jinsuan.models import Extraction

    extraction = Extraction(
        intent="consultation",
        updates={"gpu_count": 1, "min_vram_gib": "128"},
    )
    updates, _, _ = _sanitize_extraction("需要1张单卡至少128GiB的GPU", extraction)
    assert updates["gpu_count"] == 1


def test_ambiguous_gb_does_not_become_gib():
    from jinsuan.agent import _sanitize_extraction
    from jinsuan.models import Extraction

    extraction = Extraction(
        intent="consultation",
        updates={"gpu_count": 1, "min_vram_gib": "32"},
    )
    updates, _, notes = _sanitize_extraction("1张GPU，单卡至少32 GB", extraction)
    assert updates["gpu_count"] == 1
    assert "min_vram_gib" not in updates
    assert notes == ["GB口径未明确，需要确认是否按GiB计算。"]
