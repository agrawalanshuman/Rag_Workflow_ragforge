import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from ragforge.db.models import Chunk, Document, Job, Tenant
from ragforge.db.session import SessionLocal


def test_tenant_constraint_search_vector_and_cascade() -> None:
    with SessionLocal() as session:
        first, other = Tenant(), Tenant()
        session.add_all([first, other])
        session.flush()
        document = Document(tenant_id=first.id, filename="doc.md", extension="md", sha256="1" * 64)
        session.add(document)
        session.flush()
        assert document.status == "queued"
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(Job(tenant_id=other.id, document_id=document.id))
            session.flush()
        chunk = Chunk(
            tenant_id=first.id,
            document_id=document.id,
            position=0,
            text="tea kettle",
            embedding=[0.3, 0.4],
            embedding_model="test",
        )
        session.add_all([chunk, Job(tenant_id=first.id, document_id=document.id)])
        session.flush()
        assert (
            session.scalar(
                select(Chunk.id).where(
                    Chunk.id == chunk.id,
                    Chunk.search_vector.bool_op("@@")(func.plainto_tsquery("simple", "kettle")),
                )
            )
            == chunk.id
        )
        session.execute(delete(Document).where(Document.id == document.id))
        assert session.scalar(select(Chunk.id).where(Chunk.document_id == document.id)) is None
        assert session.scalar(select(Job.id).where(Job.document_id == document.id)) is None
