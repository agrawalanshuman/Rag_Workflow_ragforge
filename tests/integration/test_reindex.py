import pytest
from sqlalchemy import delete, select

from ragforge.db.models import Chunk, Document, Tenant
from ragforge.db.session import SessionLocal
from ragforge.ingestion import reindex as module
from ragforge.providers.embeddings import FakeEmbedder


def test_reindex_resumes_per_tenant_and_keeps_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    with SessionLocal.begin() as db:
        left, right = Tenant(), Tenant()
        db.add_all([left, right])
        db.flush()
        ids = []
        for tenant in (left, right):
            doc = Document(
                tenant_id=tenant.id,
                sha256="a" * 64,
                status="ready",
                filename="doc.txt",
                extension="txt",
            )
            db.add(doc)
            db.flush()
            chunk = Chunk(
                tenant_id=tenant.id,
                document_id=doc.id,
                position=0,
                text="old tea kettle",
                embedding=[1.0],
                embedding_model="old",
            )
            db.add(chunk)
            db.flush()
            ids.append(chunk.id)

    monkeypatch.setattr(module, "get_embedder", lambda keys: FakeEmbedder())
    try:
        assert module.reindex(left.id) == 1
        assert module.reindex(left.id) == 0
        with SessionLocal() as db:
            updated = db.get_one(Chunk, ids[0])
            assert updated.embedding_model == FakeEmbedder.model_id
            assert len(updated.embedding) == 256
            assert db.scalar(select(Chunk.embedding_model).where(Chunk.id == ids[1])) == "old"
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Tenant).where(Tenant.id.in_([left.id, right.id])))
