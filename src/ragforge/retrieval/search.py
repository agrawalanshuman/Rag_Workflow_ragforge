"""Tenant-scoped exact cosine search and lexical search with reciprocal rank fusion."""

import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Hit:
    chunk_id: UUID
    document_id: UUID
    filename: str
    page: int | None
    heading: str | None
    content: str


# Score only each ranker's strongest candidates, then fetch the winning excerpts.
_SEARCH = text("""
    WITH eligible AS NOT MATERIALIZED (
        SELECT c.* FROM chunks c JOIN documents d
          ON (c.document_id, c.tenant_id) = (d.id, d.tenant_id)
        WHERE c.tenant_id = :tenant AND d.status = 'ready' AND c.embedding_model = :model
          AND (CAST(:ids AS uuid[]) IS NULL OR c.document_id = ANY(CAST(:ids AS uuid[])))
    ), terms AS (
        SELECT CAST(string_agg(plainto_tsquery('simple', term)::text, ' | ') AS tsquery) AS q
        FROM unnest(tsvector_to_array(to_tsvector('simple', :question))) AS term
    ), semantic AS (
        SELECT id, embedding <=> CAST(:embedding AS vector) AS distance FROM eligible
        ORDER BY distance, id LIMIT :pool
    ), lexical AS (
        SELECT id, ts_rank_cd(search_vector, q) AS relevance FROM eligible, terms
        WHERE search_vector @@ q ORDER BY relevance DESC, id LIMIT :pool
    ), ranks AS (
        SELECT id, row_number() OVER (ORDER BY distance, id) AS rank FROM semantic
        UNION ALL
        SELECT id, row_number() OVER (ORDER BY relevance DESC, id) AS rank FROM lexical
    ), fused AS (
        SELECT id, sum(1.0 / (60 + rank)) AS score FROM ranks GROUP BY id
        ORDER BY score DESC, id LIMIT :count
    )
    SELECT c.id AS chunk_id, d.id AS document_id, d.filename, c.page,
           left(c.heading, 500) AS heading, left(c.text, 8000) AS content
    FROM fused f JOIN chunks c ON c.id = f.id JOIN documents d ON d.id = c.document_id
    ORDER BY f.score DESC, f.id
""")


def hybrid_search(
    db: Session,
    tenant: UUID,
    question: str,
    vector: list[float],
    model: str,
    document_ids: list[UUID] | None,
    count: int,
) -> list[Hit]:
    rows = db.execute(
        _SEARCH,
        {
            "tenant": tenant,
            "question": question,
            "embedding": json.dumps(vector, allow_nan=False),
            "model": model,
            "ids": document_ids,
            "pool": max(40, count * 2),
            "count": count,
        },
    ).mappings()
    return [Hit(**row) for row in rows]
