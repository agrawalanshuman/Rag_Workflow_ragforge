import hashlib
import importlib
import math
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from openai import OpenAI
from pydantic import SecretStr, TypeAdapter

from ragforge.core.config import get_settings
from ragforge.providers import MissingProviderKey


class Embedder(Protocol):
    @property
    def model_id(self) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class FakeEmbedder:
    """Deterministic bag of hashed words for offline development and tests."""

    model_id = "fake:hashed-words-v1"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * 256
            for word in re.findall(r"\w+", text.casefold()) or [text]:
                bucket = hashlib.sha256(word.encode()).digest()[0]
                vector[bucket] += 1.0
            length = math.hypot(*vector)
            vectors.append([value / length for value in vector])
        return vectors


def embed_batch(provider: Embedder, texts: list[str]) -> list[list[float]]:
    for attempt in range(3):
        try:
            vectors = provider.embed(texts)
            if len(vectors) != len(texts) or not vectors:
                raise ValueError("embedding provider returned an incorrect batch size")
            dimension = len(vectors[0])
            if any(
                not any(vector) or len(vector) != dimension or not all(map(math.isfinite, vector))
                for vector in vectors
            ):
                raise ValueError("embedding provider returned an invalid vector")
            return vectors
        except Exception:
            if attempt == 2:
                raise
            time.sleep(0.25 * (2**attempt))
    raise AssertionError("unreachable")


@dataclass
class OpenAIEmbedder:
    client: OpenAI
    model: str

    @property
    def model_id(self) -> str:
        return f"openai:{self.model}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = self.client.embeddings.create(
            input=texts, model=self.model, encoding_format="float"
        )
        rows = sorted(response.data, key=lambda row: row.index)
        if [row.index for row in rows] != list(range(len(texts))):
            raise ValueError("embedding response indices do not match inputs")
        return [row.embedding for row in rows]


class LocalEmbedder:
    def __init__(self, model: str) -> None:
        try:
            transformers = importlib.import_module("sentence_transformers")
        except ImportError as exc:
            raise RuntimeError("Install ragforge[local] for local embeddings") from exc
        self.model_id = f"local:{model}"
        self.encoder = transformers.SentenceTransformer(model, trust_remote_code=False)

    def embed(self, texts: list[str]) -> list[list[float]]:
        array = self.encoder.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return TypeAdapter(list[list[float]]).validate_python(array.tolist())


def _openai_embedder(key: SecretStr, timeout: float, model: str) -> OpenAIEmbedder:
    return OpenAIEmbedder(
        OpenAI(api_key=key.get_secret_value(), timeout=timeout, max_retries=0), model
    )


_local_embedder = lru_cache(maxsize=1)(LocalEmbedder)


def get_embedder(keys: dict[str, SecretStr] | None = None) -> Embedder:
    settings = get_settings()
    if keys is None:
        keys = {"openai": settings.openai_api_key} if settings.openai_api_key else {}
    if settings.embedding_provider == "local":
        return _local_embedder(settings.local_embedding_model)
    if "openai" in keys:
        return _openai_embedder(
            keys["openai"], settings.provider_timeout_seconds, settings.openai_embedding_model
        )
    if settings.embedding_provider == "fake":
        return FakeEmbedder()
    raise MissingProviderKey("Register an OpenAI key at /v1/provider-keys/openai")
