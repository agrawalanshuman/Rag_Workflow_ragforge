import json
from types import SimpleNamespace

import httpx
import pytest
from openai import OpenAI

from ragforge.providers.embeddings import LocalEmbedder, OpenAIEmbedder


def test_openai_orders_and_validates_indices() -> None:
    indices = [1, 0]

    def reply(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["input"] == ["first", "second"]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "test",
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
                "data": [
                    {"object": "embedding", "index": i, "embedding": [float(i + 1)]}
                    for i in indices
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        provider = OpenAIEmbedder(OpenAI(api_key="test-only", http_client=http), "test")
        assert provider.embed(["first", "second"]) == [[1.0], [2.0]]
        indices[:] = [0, 0]
        with pytest.raises(ValueError, match="indices"):
            provider.embed(["first", "second"])


def test_local_encodes_batched_normalized_vectors(monkeypatch: pytest.MonkeyPatch) -> None:
    class Encoder:
        def __init__(self, model: str, *, trust_remote_code: bool) -> None:
            assert model == "local-test" and not trust_remote_code

        def encode(
            self,
            texts: list[str],
            *,
            normalize_embeddings: bool,
            show_progress_bar: bool,
        ) -> SimpleNamespace:
            assert texts == ["one", "two"] and normalize_embeddings and not show_progress_bar
            return SimpleNamespace(tolist=lambda: [[1.0, 0.0], [0.0, 1.0]])

    monkeypatch.setattr(
        "ragforge.providers.embeddings.importlib.import_module",
        lambda _: SimpleNamespace(SentenceTransformer=Encoder),
    )
    provider = LocalEmbedder("local-test")
    assert provider.model_id == "local:local-test"
    assert provider.embed(["one", "two"]) == [[1.0, 0.0], [0.0, 1.0]]
