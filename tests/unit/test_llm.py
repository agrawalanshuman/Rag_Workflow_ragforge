import json

import httpx
import pytest
from anthropic import Anthropic
from openai import OpenAI

from ragforge.providers.llm import UNKNOWN, AnthropicLLM, FakeLLM, OpenAILLM


@pytest.mark.parametrize("vendor", ["openai", "anthropic"])
def test_llm_request_and_text(vendor: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content)
        sources = json.loads(data["messages"][-1]["content"])["sources"]
        assert sources == [{"number": 1, "excerpt": "Document text."}]
        if vendor == "openai":
            assert "only" in data["messages"][0]["content"]
            result = {
                "id": "m1",
                "object": "chat.completion",
                "created": 0,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Answer [1]"},
                    }
                ],
            }
        else:
            assert "only" in data["system"]
            result = {
                "id": "m1",
                "model": "test",
                "role": "assistant",
                "type": "message",
                "usage": {"input_tokens": 3, "output_tokens": 2},
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Answer [1]"}],
            }
        return httpx.Response(200, json=result)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        if vendor == "openai":
            model = OpenAILLM(OpenAI(api_key="test-only", http_client=client), "test")
        else:
            model = AnthropicLLM(Anthropic(api_key="test-only", http_client=client), "test")
        assert model.answer("A question?", ["Document text."]) == "Answer [1]"


def test_extractive_adapter_abstains_and_cites() -> None:
    model = FakeLLM()
    assert model.answer("Zephyr?", ["Monday.", "Zephyr is green."]) == "Zephyr is green. [2]"
    assert model.answer("Cobalt?", ["Monday."]) == UNKNOWN
