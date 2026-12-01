"""Re-embed stale chunks with one atomic transaction per document."""

from uuid import UUID

from sqlalchemy import select

from ragforge.core.config import get_settings
from ragforge.core.provider_keys import read_keys
from ragforge.db.models import Chunk, Document
from ragforge.db.session import SessionLocal
from ragforge.providers.embeddings import embed_batch, get_embedder


def reindex(tenant_id: UUID | None = None) -> int:
    batch_size = get_settings().embedding_batch_size
    total = 0
    visited: list[UUID] = []
    while True:
        with SessionLocal.begin() as session:
            query = select(Document).where(Document.status == "ready", Document.id.not_in(visited))
            if tenant_id is not None:
                query = query.where(Document.tenant_id == tenant_id)
            document = session.scalar(query.order_by(Document.id).limit(1).with_for_update())
            if document is None:
                return total
            visited.append(document.id)
            provider = get_embedder(read_keys(session, document.tenant_id))
            while chunks := list(
                session.scalars(
                    select(Chunk)
                    .where(
                        Chunk.tenant_id == document.tenant_id,
                        Chunk.document_id == document.id,
                        Chunk.embedding_model != provider.model_id,
                    )
                    .order_by(Chunk.position)
                    .limit(batch_size)
                )
            ):
                vectors = embed_batch(provider, [chunk.text for chunk in chunks])
                for chunk, vector in zip(chunks, vectors, strict=True):
                    chunk.embedding_model = provider.model_id
                    chunk.embedding = vector
                session.flush()
                total += len(chunks)
