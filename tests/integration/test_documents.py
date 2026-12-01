from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from ragforge.api.app import app
from ragforge.core.auth import issue_key
from ragforge.core.config import get_settings
from ragforge.core.storage import get_storage
from ragforge.db.models import Chunk, Document, Job, Tenant
from ragforge.db.session import SessionLocal
from ragforge.ingestion.worker import run_once
from tests.helpers import make_pdf


@pytest.fixture
def documents_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, UUID]]:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    monkeypatch.setattr(get_settings(), "embedding_provider", "fake")
    with SessionLocal() as db:
        tenant_id, secret = issue_key(db)
    try:
        with TestClient(app, headers={"Authorization": f"Bearer {secret}"}) as client:
            yield client, tenant_id
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Tenant).where(Tenant.id == tenant_id))


def test_duplicate_pdf_enqueued_once_and_deleted(documents_client: tuple[TestClient, UUID]) -> None:
    client, tenant = documents_client
    pdf = make_pdf("Our lighthouse uses an amber lamp.")

    def upload(_: int) -> str:
        response = client.post("/v1/documents", files={"file": ("../../LIGHT.PDF", pdf)})
        assert response.status_code == 202, response.text
        assert response.json()["filename"] == "LIGHT.PDF"
        return str(response.json()["id"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, duplicate = pool.map(upload, range(2))
    assert first == duplicate
    document_id = UUID(first)
    path = get_storage().path(tenant, document_id)
    assert path.read_bytes() == pdf
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Job.id)).where(Job.tenant_id == tenant)) == 1
    assert run_once()
    detail = client.get(f"/v1/documents/{first}").json()
    assert (detail["status"], detail["page_count"], detail["chunk_count"]) == ("ready", 1, 1)
    assert client.get("/v1/documents?limit=1").json()["items"] == [detail]
    assert client.get("/v1/documents?offset=1").json()["items"] == []
    assert client.delete(f"/v1/documents/{first}").status_code == 204
    assert not path.exists()
    assert client.get(f"/v1/documents/{first}").status_code == 404
    with SessionLocal() as db:
        assert db.scalar(select(Chunk.id).where(Chunk.tenant_id == tenant)) is None


def test_upload_boundaries(
    documents_client: tuple[TestClient, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, tenant = documents_client
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 3)
    for name, size, status in [
        ("file.exe", 3, 415),
        ("yes.txt", 4, 413),
        ("huge.md", 70000, 413),
        ("yes.txt", 3, 202),
    ]:
        response = client.post("/v1/documents", files={"file": (name, b"x" * size)})
        assert response.status_code == status
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Document.id)).where(Document.tenant_id == tenant)) == 1


def test_two_keys_share_upload_limit_and_other_tenants_are_isolated(
    documents_client: tuple[TestClient, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, first_tenant = documents_client
    monkeypatch.setattr(get_settings(), "uploads_per_minute", 1)
    with SessionLocal() as db:
        _, sibling_key = issue_key(db, first_tenant)
        other_tenant, other_key = issue_key(db)
    other = {"Authorization": f"Bearer {other_key}"}
    files = {"file": ("private.txt", b"An individual tenant owns this document.")}
    try:
        first = client.post("/v1/documents", files=files)
        assert first.status_code == 202
        path = "/v1/documents/" + first.json()["id"]
        limited = client.post(
            "/v1/documents", files=files, headers={"Authorization": f"Bearer {sibling_key}"}
        )
        assert limited.status_code == 429
        assert 1 <= int(limited.headers["Retry-After"]) <= 60
        assert client.get("/v1/documents", headers=other).json()["items"] == []
        assert client.get(path, headers=other).status_code == 404
        assert client.delete(path, headers=other).status_code == 404
        assert client.get(path).status_code == 200
        assert get_storage().path(first_tenant, UUID(first.json()["id"])).is_file()
        second = client.post("/v1/documents", files=files, headers=other)
        assert second.status_code == 202
        assert second.json()["id"] != first.json()["id"]
        assert client.get("/v1/documents", headers=other).json()["items"] == [second.json()]
        assert client.get("/v1/documents").json()["items"] == [first.json()]
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Tenant).where(Tenant.id == other_tenant))
