from functools import lru_cache
from importlib import import_module
from typing import Protocol

from pydantic import TypeAdapter

from ragforge.retrieval.search import Hit


class Encoder(Protocol):
    def predict(self, pairs: list[tuple[str, str]], *, show_progress_bar: bool) -> object: ...


@lru_cache(maxsize=1)
def _encoder(model_name: str) -> Encoder:
    try:
        module = import_module("sentence_transformers")
    except ImportError as exc:
        raise RuntimeError("Install ragforge[local] for cross-encoder reranking") from exc
    encoder: Encoder = module.CrossEncoder(model_name, trust_remote_code=False)
    return encoder


def rerank(question: str, hits: list[Hit], model: str) -> list[Hit]:
    if len(hits) < 2:
        return hits
    pairs = [(question, hit.content[:8000]) for hit in hits]
    scores = TypeAdapter(list[float]).validate_python(
        _encoder(model).predict(pairs, show_progress_bar=False)
    )
    ranked = sorted(zip(scores, hits, strict=True), key=lambda item: item[0], reverse=True)
    return [hit for _, hit in ranked]
