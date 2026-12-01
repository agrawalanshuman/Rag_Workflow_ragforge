import re
from time import perf_counter
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from ragforge.core.auth import limit_query
from ragforge.core.config import get_settings
from ragforge.core.metrics import QUERY_LATENCY
from ragforge.core.provider_keys import read_keys
from ragforge.db.session import get_db
from ragforge.providers import MissingProviderKey
from ragforge.providers.embeddings import embed_batch, get_embedder
from ragforge.providers.llm import UNKNOWN, get_llm
from ragforge.retrieval.rerank import rerank
from ragforge.retrieval.search import Hit, hybrid_search

router = APIRouter(tags=["query"])


class Question(BaseModel):
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]*$"
        ),
    ]
    top_k: int = Field(default=5, ge=1, le=20)
    document_ids: list[UUID] | None = Field(default=None, max_length=1000)


class Citation(BaseModel):
    number: int
    document_id: UUID
    filename: str
    page: int | None
    chunk_id: UUID
    snippet: str


class Answer(BaseModel):
    answer: str
    citations: list[Citation]
    latency_ms: dict[str, float]


def cited_answer(answer: str, hits: list[Hit]) -> tuple[str, list[Citation]]:
    references = re.findall(r"\[([0-9]+)\]", answer)
    if answer == UNKNOWN or not references or any(len(ref) > 2 for ref in references):
        return UNKNOWN, []
    numbers = sorted({int(ref) for ref in references})
    if numbers[0] < 1 or numbers[-1] > len(hits):
        return UNKNOWN, []
    citations = []
    for number in numbers:
        hit = hits[number - 1]
        citations.append(
            Citation(
                number=number,
                document_id=hit.document_id,
                filename=hit.filename,
                page=hit.page,
                chunk_id=hit.chunk_id,
                snippet=hit.content[:500],
            )
        )
    return answer, citations


@router.post("/v1/query")
def query(
    request: Question,
    tenant: Annotated[UUID, Depends(limit_query)],
    db: Annotated[Session, Depends(get_db)],
) -> Answer:
    with QUERY_LATENCY.time():
        started = perf_counter()
        try:
            keys = read_keys(db, tenant)
            db.rollback()
            embedder = get_embedder(keys)
            vector = embed_batch(embedder, [request.question])[0]
        except MissingProviderKey as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "Query embedding provider unavailable") from exc
        embedded = perf_counter()
        settings = get_settings()
        count = request.top_k * 3 if settings.rerank_enabled else request.top_k
        hits = hybrid_search(
            db, tenant, request.question, vector, embedder.model_id, request.document_ids, count
        )
        db.rollback()
        retrieved = perf_counter()
        if settings.rerank_enabled:
            try:
                hits = rerank(request.question, hits, settings.rerank_model)[: request.top_k]
            except Exception as exc:
                raise HTTPException(503, "Cross-encoder reranker unavailable") from exc
        ranked = perf_counter()
        answer = UNKNOWN
        if hits:
            contexts = [hit.content[:4000] for hit in hits]
            try:
                answer = get_llm(keys).answer(request.question, contexts)
            except MissingProviderKey as exc:
                raise HTTPException(409, str(exc)) from exc
            except Exception as exc:
                raise HTTPException(503, "Answer provider unavailable") from exc
        answer, citations = cited_answer(answer, hits)
        finished = perf_counter()
        return Answer(
            answer=answer,
            citations=citations,
            latency_ms={
                "embedding": (embedded - started) * 1000,
                "retrieval": (retrieved - embedded) * 1000,
                "rerank": (ranked - retrieved) * 1000,
                "generation": (finished - ranked) * 1000,
                "total": (finished - started) * 1000,
            },
        )
