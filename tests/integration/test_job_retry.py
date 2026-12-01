from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ragforge.db.models import Chunk, Document, Job, Tenant
from ragforge.db.session import SessionLocal
from ragforge.ingestion import worker


def test_job_retry_rolls_back_partial_chunks_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    with SessionLocal.begin() as session:
        tenant = Tenant()
        session.add(tenant)
        session.flush()
        document = Document(
            tenant_id=tenant.id, filename="test.md", extension="md", sha256="0" * 64
        )
        session.add(document)
        session.flush()
        session.add(Job(tenant_id=tenant.id, document_id=document.id))

    def failing_ingest(session: Session, doc: Document) -> None:
        session.add(
            Chunk(
                tenant_id=doc.tenant_id,
                document_id=doc.id,
                position=0,
                text="partial",
                embedding=[1.0],
                embedding_model="test",
            )
        )
        session.flush()
        raise ConnectionError("secret test credential")

    monkeypatch.setattr(worker, "ingest", failing_ingest)
    try:
        for attempt in range(1, 5):
            assert worker.run_once()
            with SessionLocal.begin() as session:
                assert (
                    session.scalar(select(Chunk.id).where(Chunk.document_id == document.id)) is None
                )
                doc = session.get_one(Document, document.id)
                assert doc.error == "Ingestion failed (ConnectionError)"
                job = session.scalar(select(Job).where(Job.document_id == doc.id))
                if attempt == 4:
                    assert job is None
                    assert doc.status == "failed"
                else:
                    assert doc.status == "queued"
                    assert job is not None and job.attempts == attempt
                    assert job.available_at > datetime.now(UTC)
                    job.available_at = datetime.now(UTC) - timedelta(seconds=1)
    finally:
        with SessionLocal.begin() as session:
            session.execute(delete(Tenant).where(Tenant.id == tenant.id))
