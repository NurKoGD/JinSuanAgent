import pytest
from langchain_core.messages import AIMessage

from jinsuan.config import Settings
from jinsuan.model import DeepSeekModel
from jinsuan.models import Extraction


def test_deepseek_client_disables_thinking_for_forced_tool_calls(tmp_path):
    from pydantic import SecretStr

    settings = Settings(
        api_key=SecretStr("test-key"),
        model="deepseek-flash",
        data_dir=tmp_path,
    )

    model = DeepSeekModel(settings)

    assert model.client.extra_body == {"thinking": {"type": "disabled"}}


async def test_invalid_structured_result_is_repaired_once():
    class Extractor:
        calls = 0

        async def ainvoke(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 2:
                assert "notes" in messages[-1].content
                assert "invalid" in messages[-1].content
            raw = AIMessage(content="", usage_metadata={
                "input_tokens": 10, "output_tokens": 2, "total_tokens": 12,
            })
            return {
                "parsed": None if self.calls == 1 else Extraction(intent="knowledge"),
                "raw": raw, "parsing_error": ValueError("invalid") if self.calls == 1 else None,
            }

    model = DeepSeekModel.__new__(DeepSeekModel)
    model.extractor = Extractor()
    extracted, raw = await model.extract("missing company fact", {})
    assert extracted.intent == "knowledge"
    assert model.extractor.calls == 2
    assert raw.usage_metadata["input_tokens"] == 20


async def test_repair_does_not_loop_forever():
    class Extractor:
        calls = 0

        async def ainvoke(self, messages, **kwargs):
            self.calls += 1
            return {"parsed": None, "raw": None, "parsing_error": ValueError("invalid")}

    model = DeepSeekModel.__new__(DeepSeekModel)
    model.extractor = Extractor()
    with pytest.raises(ValueError, match="structured output"):
        await model.extract("question", {})
    assert model.extractor.calls == 2
