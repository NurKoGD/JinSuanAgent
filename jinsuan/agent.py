import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import TypedDict
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from openai import APIConnectionError, APIStatusError
from pydantic import ValidationError

from .data import Catalog
from .models import EmptyArgs, EstimateArgs, ProposalArgs, Requirement, SearchArgs
from .tools import compute_cost, tool_schemas


FIELD_LABELS = {
    "purpose": "使用用途", "gpu_count": "GPU张数", "min_vram_gib": "单卡最低显存（GiB）",
    "hours_per_day": "每天使用小时数", "days": "总使用天数", "budget_cny": "GPU资源预算（元）",
}


class AgentState(TypedDict, total=False):
    input: str
    dataset_id: str
    data_version_id: str
    source_kind: str
    pricing_date: str
    run_id: str
    mode: str
    model_id: str
    requirement: dict
    requirement_revision: int
    intent: str
    query: str
    missing: list[str]
    notes: list[str]
    messages: list
    dialogue: list[dict]
    evidence: list[dict]
    matches: dict | None
    costs: list[dict]
    cost_errors: dict
    proposal: dict | None
    trace: list[dict]
    tool_count: int
    retry_count: int
    active_seconds: float
    status: str
    answer: str
    error: str | None
    usage: dict


def new_turn(text: str, dataset_id: str = "demo-v1") -> dict:
    return {
        "input": text, "dataset_id": dataset_id, "run_id": uuid4().hex,
        "messages": [], "evidence": [], "matches": None, "costs": [], "cost_errors": {},
        "proposal": None, "trace": [], "tool_count": 0, "retry_count": 0,
        "active_seconds": 0.0, "status": "running", "answer": "", "error": None,
        "usage": {"input_tokens": 0, "output_tokens": 0, "reported_calls": 0},
        "pricing_date": datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
    }


def _trace(state, node, **details):
    return [*state.get("trace", []), {"node": node, **details}]


def _add_usage(previous: dict, raw) -> dict:
    metadata = getattr(raw, "usage_metadata", None)
    if not metadata:
        return previous
    return {
        "input_tokens": previous.get("input_tokens", 0) + metadata.get("input_tokens", 0),
        "output_tokens": previous.get("output_tokens", 0) + metadata.get("output_tokens", 0),
        "reported_calls": previous.get("reported_calls", 0) + getattr(raw, "response_metadata", {}).get("provider_calls", 1),
    }


def _sanitize_extraction(text: str, extracted):
    updates = extracted.updates.model_dump(exclude_none=True)
    clear_fields = list(extracted.clear_fields)
    notes = list(extracted.notes)
    compact = re.sub(r"\s+", "", text).casefold()

    # "单卡显存" describes the memory unit; it is not a one-GPU quantity.
    has_explicit_count = bool(re.search(
        r"(?:\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*张?\s*(?:gpu|单?卡)",
        compact,
        re.IGNORECASE,
    ))
    if "单卡显存" in compact or "单卡最低" in compact or "单卡至少" in compact:
        if not has_explicit_count:
            updates.pop("gpu_count", None)

    # Do not silently reinterpret ambiguous GB as GiB.
    has_gib = bool(re.search(r"gib", compact, re.IGNORECASE))
    has_ambiguous_gb = bool(re.search(r"(?<![a-z])gb(?![a-z])", compact, re.IGNORECASE))
    if has_ambiguous_gb and not has_gib:
        updates.pop("min_vram_gib", None)
        note = "GB口径未明确，需要确认是否按GiB计算。"
        if note not in notes:
            notes.append(note)

    return updates, clear_fields, notes


async def _bounded_call(factory, state):
    started = time.monotonic()
    remaining = 120 - state.get("active_seconds", 0)
    retry_count = state.get("retry_count", 0)
    try:
        if remaining <= 0:
            raise TimeoutError
        try:
            result = await asyncio.wait_for(factory(), timeout=min(45, remaining))
        except Exception as exc:
            recoverable = isinstance(exc, (TimeoutError, ConnectionError, APIConnectionError))
            if isinstance(exc, APIStatusError):
                recoverable = exc.status_code == 429 or exc.status_code >= 500
            if not recoverable:
                raise
            if retry_count >= 1:
                raise
            retry_count += 1
            remaining -= time.monotonic() - started
            if remaining <= 0:
                raise TimeoutError
            result = await asyncio.wait_for(factory(), timeout=min(45, remaining))
        return result, None, retry_count, time.monotonic() - started
    except Exception as exc:
        return None, type(exc).__name__, retry_count, time.monotonic() - started


def _proposal(state, evidence_ids):
    if not state.get("matches"):
        raise ValueError("find_offerings must run first")
    req = Requirement.model_validate(state["requirement"])
    if req.missing():
        raise ValueError("requirements are incomplete")
    by_id = {item["evidence_id"]: item for item in state["evidence"]}
    if not evidence_ids or any(item not in by_id for item in evidence_ids):
        raise ValueError("evidence must come from current retrieval")
    candidates = state["matches"]["candidates"]
    estimated = {item["offering_id"] for item in state["costs"]}
    failed = set(state["cost_errors"])
    if any(item["offering_id"] not in estimated | failed for item in candidates):
        raise ValueError("calculate each candidate before building proposal")
    if not candidates:
        outcome = "no_match"
    elif failed:
        outcome = "incomplete_price"
    elif any(item["within_budget"] for item in state["costs"]):
        outcome = "candidate_available"
    else:
        outcome = "budget_exceeded"
    return {
        "run_id": state["run_id"], "dataset_id": state["dataset_id"],
        "data_version_id": state.get("data_version_id", "legacy-demo-v1"),
        "source_kind": state.get("source_kind", "synthetic"), "requirements": req.model_dump(mode="json"),
        "pricing_date": state.get("pricing_date"),
        "requirement_revision": state["requirement_revision"],
        "outcome": outcome, "candidates": candidates,
        "excluded": state["matches"]["excluded"], "costs": state["costs"],
        "alternatives": state["matches"].get("alternatives", []),
        "cost_errors": state["cost_errors"], "sources": [by_id[item] for item in evidence_ids],
        "pending": [
            "仅为模拟数据上的字段初筛，非正式报价。" if state.get("source_kind", "synthetic") == "synthetic"
            else "基于已导入企业资料的字段初筛，仍需人工复核，非正式报价。",
            "软件兼容、性能、实时库存及交付均未验证。",
            "费用未包含税费、存储、带宽及技术服务。",
        ],
    }


def render_proposal(proposal):
    outcomes = {
        "no_match": "没有满足当前硬约束的候选。",
        "incomplete_price": "部分候选缺少可用价格，费用不完整。",
        "candidate_available": "已完成字段初筛，存在资源费用在预算内的候选。",
        "budget_exceeded": "所有候选资源费用均超出预算；已保留原张数和使用时间。",
    }
    title = "模拟售前方案草稿" if proposal["source_kind"] == "synthetic" else "企业资料售前方案草稿"
    lines = [title, outcomes[proposal["outcome"]]]
    for cost in proposal["costs"]:
        inputs = cost["inputs"]
        lines.append(
            f'{cost["offering_id"]}：{inputs["gpu_count"]} × {inputs["hours_per_day"]}小时/天'
            f' × {inputs["days"]}天 × {inputs["unit_price_cny"]}元 = {cost["amount_cny"]}元；'
            f'超预算 {cost["over_budget_cny"]}元。'
        )
    lines.extend(proposal["pending"])
    if proposal.get("alternatives"):
        lines.append(f'另有{len(proposal["alternatives"])}条符合字段约束的服务；本轮比较排序前3条，完整候选保留在方案中。')
    lines.append("资料依据：" + " ".join(f'[{item["evidence_id"]}]' for item in proposal["sources"]))
    return "\n".join(lines)


def build_graph(model, catalog: Catalog, checkpointer):
    schemas = tool_schemas()

    def current_catalog(state):
        if hasattr(catalog, "catalog"):
            return catalog.catalog(state.get("data_version_id", "legacy-demo-v1"))
        return catalog

    async def extract(state):
        result, error, retries, elapsed = await _bounded_call(
            lambda: model.extract(state["input"], state.get("requirement", {})), state
        )
        base = {
            "mode": model.mode, "model_id": model.model_id,
            "active_seconds": state.get("active_seconds", 0) + elapsed, "retry_count": retries,
        }
        dialogue = [*state.get("dialogue", []), {"role": "user", "text": state["input"]}][-60:]
        if error:
            return {
                **base, "status": "error", "error": error,
                "trace": _trace(state, "extract", error=error, seconds=round(elapsed, 3)),
                "dialogue": dialogue,
            }
        extracted, raw = result
        updates, clear_fields, notes = _sanitize_extraction(state["input"], extracted)
        try:
            previous = Requirement.model_validate(state.get("requirement", {}))
            updated = previous.model_dump()
            updated.update(updates)
            updated.update({key: None for key in clear_fields})
            req = Requirement.model_validate(updated)
        except ValidationError:
            return {**base, "status": "error", "error": "invalid_requirements", "dialogue": dialogue}
        changed = req != previous
        revision = state.get("requirement_revision", 0) + int(changed)
        return {
            **base, "requirement": req.model_dump(mode="json"),
            "requirement_revision": revision, "intent": extracted.intent,
            "query": extracted.query or state["input"], "notes": notes,
            "missing": req.missing() if extracted.intent == "consultation" else [],
            "status": "running", "usage": _add_usage(state["usage"], raw),
            "trace": _trace(state, "extract", revision=revision, seconds=round(elapsed, 3)),
            "dialogue": dialogue,
        }

    def validate(state):
        if state["intent"] == "out_of_scope":
            return {"status": "out_of_scope", "answer": "该需求超出单机研发与推理验证范围，需要技术人员另行确认。"}
        if state["missing"]:
            labels = [FIELD_LABELS[item] for item in state["missing"][:3]]
            question = "请补充：" + "、".join(labels) + "。已有信息会保留。"
            return {
                "status": "needs_input",
                "answer": question,
                "dialogue": [*state.get("dialogue", []), {"role": "assistant", "text": question}][-60:],
            }
        context = {
            "input": state["input"], "intent": state["intent"],
            "requirement": state["requirement"], "revision": state["requirement_revision"],
            "dataset_id": state["dataset_id"], "notes": state["notes"],
            "data_version_id": state.get("data_version_id"),
            "source_kind": state.get("source_kind", "synthetic"),
        }
        return {
            "status": "running",
            "messages": [HumanMessage(content=json.dumps(context, ensure_ascii=False))],
            "trace": _trace(state, "validate", status="ready"),
        }

    def clarify(state):
        reply = interrupt({"questions": state["answer"], "missing": state["missing"]})
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError("clarification must be a nonempty string")
        return {"input": reply.strip(), "status": "running", "answer": ""}

    async def agent(state):
        if state["tool_count"] >= 8 or state["active_seconds"] >= 120:
            return {"status": "partial", "error": "execution_budget_exceeded"}
        result, error, retries, elapsed = await _bounded_call(
            lambda: model.respond(state["messages"], schemas), state
        )
        base = {
            "active_seconds": state["active_seconds"] + elapsed, "retry_count": retries,
            "trace": _trace(state, "agent", error=error, seconds=round(elapsed, 3)),
        }
        if error:
            return {**base, "status": "error", "error": error}
        if getattr(result, "invalid_tool_calls", []):
            return {**base, "status": "partial", "error": "invalid_tool_arguments"}
        return {
            **base, "messages": [*state["messages"], result],
            "usage": _add_usage(state["usage"], result),
        }

    def execute_one(state, name, args):
        # Work on a local snapshot: timed-out workers must not mutate graph state.
        working = dict(state)
        error, params, is_candidate = None, None, False
        try:
            req = Requirement.model_validate(working["requirement"])
            source = current_catalog(working)
            if name == "search_knowledge":
                params = SearchArgs.model_validate(args)
                result = source.search(params.query, working["dataset_id"])
                merged = {item["evidence_id"]: item for item in working["evidence"]}
                merged.update({item["evidence_id"]: item for item in result})
                working["evidence"] = list(merged.values())
            elif name == "find_offerings":
                EmptyArgs.model_validate(args)
                if req.missing():
                    raise ValueError("missing required fields")
                result = source.find_offerings(req, working["dataset_id"])
                def sort_key(item):
                    try:
                        return source.price_for(item["offering_id"], working["dataset_id"], working.get("pricing_date")).amount_cny
                    except ValueError:
                        return float("inf")
                ranked = sorted(result["candidates"], key=sort_key)
                result["candidates"], result["alternatives"] = ranked[:3], ranked[3:]
                working.update(matches=result, costs=[], cost_errors={}, proposal=None)
            elif name == "estimate_cost":
                params = EstimateArgs.model_validate(args)
                if working["matches"] is None:
                    raise ValueError("find_offerings must run first")
                is_candidate = params.offering_id in {
                    item["offering_id"] for item in working["matches"]["candidates"]
                }
                if not is_candidate:
                    raise ValueError("offering is not a current candidate")
                result = compute_cost(source, req, params.offering_id, working["dataset_id"],
                                      working["requirement_revision"], working.get("pricing_date"))
                result["data_version_id"] = working.get("data_version_id", "legacy-demo-v1")
                working["costs"] = [
                    item for item in working["costs"] if item["offering_id"] != params.offering_id
                ] + [result]
                working["cost_errors"] = {
                    key: value for key, value in working["cost_errors"].items()
                    if key != params.offering_id
                }
            elif name == "build_proposal":
                params = ProposalArgs.model_validate(args)
                if working["intent"] != "consultation":
                    raise ValueError("proposal requires consultation intent")
                result = _proposal(working, params.evidence_ids)
                working["proposal"] = result
            else:
                error = "unknown_tool"
                raise ValueError("tool is not registered")
        except (ValueError, ValidationError) as exc:
            result = {"error": error or "tool_validation_failed", "message": str(exc)[:400]}
            error = result["error"]
            if name == "estimate_cost" and is_candidate:
                working["cost_errors"] = {**working["cost_errors"], params.offering_id: result}
        return working, result, error

    async def execute(state):
        started = time.monotonic()
        working = dict(state)
        messages, trace = list(state["messages"]), list(state["trace"])
        for invocation in state["messages"][-1].tool_calls:
            remaining = 120 - state["active_seconds"] - (time.monotonic() - started)
            if remaining <= 0:
                working.update(status="partial", error="active_time_exceeded")
                break
            if working["tool_count"] >= 8:
                working.update(status="partial", error="tool_budget_exceeded")
                break
            working["tool_count"] += 1
            name, args = invocation["name"], invocation["args"]
            try:
                working, result, error = await asyncio.wait_for(
                    asyncio.to_thread(execute_one, working, name, args), timeout=remaining
                )
            except TimeoutError:
                working.update(status="partial", error="active_time_exceeded")
                trace.append({"node": "tools", "tool": name, "error": "active_time_exceeded"})
                break
            messages.append(ToolMessage(content=json.dumps(result, ensure_ascii=False), tool_call_id=invocation["id"]))
            trace.append({"node": "tools", "tool": name, "args": args, "error": error})
        working["messages"], working["trace"] = messages, trace
        working["active_seconds"] = state["active_seconds"] + time.monotonic() - started
        return working

    def finalize(state):
        if state.get("proposal"):
            status = "partial" if state["proposal"]["outcome"] == "incomplete_price" else "draft"
            answer = render_proposal(state["proposal"])
        elif state.get("intent") == "knowledge" and state.get("messages") and isinstance(state["messages"][-1], AIMessage):
            answer = state["messages"][-1].content
            answer = answer if isinstance(answer, str) else ""
            answer = re.sub(r"\[(?:来源|引用)\s+([A-Za-z0-9_-]+)\]", r"[\1]", answer)
            citations = re.findall(r"\[([A-Za-z0-9_-]+)\]", answer)
            allowed = {item["evidence_id"] for item in state["evidence"]}
            if state.get("error") or any(item not in allowed for item in citations) or (allowed and not citations):
                status, answer = "partial", "回答未通过引用校验，请查看已检索原文或重新提问。"
            else:
                status = "answered" if state["evidence"] else "no_evidence"
                if not state["evidence"]:
                    answer = "当前资料没有检索到可用依据，无法据此确认。"
                conflicts = [item for item in state["evidence"] if item.get("conflict_group")]
                if conflicts:
                    answer = "资料存在口径差异，需核实项目范围、阶段与资料版本，不能据此确认当前工期。\n" + "\n".join(
                        f'{item["source_file"]} {item["section"]}：{item["text"]} [{item["evidence_id"]}]'
                        for item in conflicts)
        elif state.get("status") == "out_of_scope":
            status, answer = state["status"], state["answer"]
        else:
            status = "error" if state.get("status") == "error" else "partial"
            answer = "本轮未形成完整方案。已保留当前需求和工具结果，请检查后重试。"
        return {
            "status": status, "answer": answer,
            "dialogue": [*state.get("dialogue", []), {"role": "assistant", "text": answer}][-60:],
            "trace": _trace(state, "finalize", status=status),
        }

    builder = StateGraph(AgentState)
    for name, func in [
        ("extract", extract), ("validate", validate), ("clarify", clarify),
        ("agent", agent), ("tools", execute), ("finalize", finalize),
    ]:
        builder.add_node(name, func)
    builder.add_edge(START, "extract")
    builder.add_conditional_edges("extract", lambda s: "finalize" if s["status"] == "error" else "validate")
    builder.add_conditional_edges(
        "validate", lambda s: "clarify" if s["status"] == "needs_input"
        else "finalize" if s["status"] == "out_of_scope" else "agent"
    )
    builder.add_edge("clarify", "extract")
    builder.add_conditional_edges(
        "agent", lambda s: "finalize" if s["status"] in {"error", "partial"}
        else "tools" if s["messages"][-1].tool_calls else "finalize"
    )
    builder.add_conditional_edges("tools", lambda s: "finalize" if s["status"] == "partial" else "agent")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)
