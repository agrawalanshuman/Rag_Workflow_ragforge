from uuid import uuid4

import pytest

from ragforge.api.query import cited_answer
from ragforge.providers.llm import UNKNOWN
from ragforge.retrieval import rerank
from ragforge.retrieval.search import Hit


def hit(content: str) -> Hit:
    return Hit(uuid4(), uuid4(), "notes.txt", 3, "Shelters", content)


def test_citations_point_to_original_rank() -> None:
    hits = [hit("first"), hit("second")]
    text, citations = cited_answer("Evidence [2]. Again [2].", hits)
    assert text == "Evidence [2]. Again [2]."
    assert [(item.number, item.chunk_id) for item in citations] == [(2, hits[1].chunk_id)]
    for invalid in ("unsupported", "too far [3]", "zero [0]", "[1] and [935001]"):
        assert cited_answer(invalid, hits) == (UNKNOWN, [])


def test_optional_cross_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    class Encoder:
        def predict(self, pairs: list[tuple[str, str]], *, show_progress_bar: bool) -> list[float]:
            assert pairs == [("where", "first"), ("where", "second")]
            return [0.25, 0.75]

    monkeypatch.setattr(rerank, "_encoder", lambda _: Encoder())
    hits = [hit("first"), hit("second")]
    assert rerank.rerank("where", hits, "test-model") == list(reversed(hits))
