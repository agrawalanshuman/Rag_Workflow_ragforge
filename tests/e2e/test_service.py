import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from ragforge.api.app import app
from ragforge.core.auth import issue_key
from ragforge.core.config import get_settings
from ragforge.db.models import Tenant
from ragforge.db.session import SessionLocal
from tests.helpers import make_pdf


@pytest.fixture
def service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str], dict[str, str]]]:
    for name, value in {
        "STORAGE_DIR": str(tmp_path),
        "EMBEDDING_PROVIDER": "fake",
        "LLM_PROVIDER": "fake",
        "JOB_POLL_SECONDS": "0.05",
        "WORKER_METRICS_PORT": "0",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    tenants: list[UUID] = []
    headers: list[dict[str, str]] = []
    with SessionLocal() as db:
        for _ in range(2):
            tenant, key = issue_key(db)
            tenants.append(tenant)
            headers.append({"Authorization": f"Bearer {key}"})
    worker = subprocess.Popen(
        [sys.executable, "-m", "ragforge.ingestion.worker"], env=os.environ.copy()
    )
    try:
        with TestClient(app) as client:
            yield client, headers[0], headers[1]
        assert worker.poll() is None
    finally:
        worker.terminate()
        worker.wait(timeout=10)
        with SessionLocal.begin() as db:
            for tenant in tenants:
                row = db.get(Tenant, tenant)
                if row:
                    db.delete(row)
        get_settings.cache_clear()


def await_status(client: TestClient, auth: dict[str, str], doc: str, status: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = client.get(f"/v1/documents/{doc}", headers=auth)
        response.raise_for_status()
        view = response.json()
        if view["status"] in {"failed", "ready"}:
            assert view["status"] == status, view
            return view
        time.sleep(0.05)
    pytest.fail(f"Document did not reach {status}")


def test_automatic_ingestion_and_worker_recovery(
    service: tuple[TestClient, dict[str, str], dict[str, str]],
) -> None:
    client, auth, other = service
    broken = client.post("/v1/documents", headers=auth, files={"file": ("bad.pdf", b"broken")})
    assert broken.status_code == 202
    failed = await_status(client, auth, broken.json()["id"], "failed")
    assert "PDF" in failed["error"]
    files = {"file": ("atlas.pdf", make_pdf("The Zephyr archive opens every Tuesday."))}
    upload = client.post("/v1/documents", headers=auth, files=files)
    assert upload.status_code == 202
    doc = upload.json()["id"]
    status = await_status(client, auth, doc, "ready")
    assert status["page_count"] == status["chunk_count"] == 1
    assert client.post("/v1/documents", headers=auth, files=files).json()["id"] == doc
    assert client.get(f"/v1/documents/{doc}", headers=other).status_code == 404
    assert client.get("/v1/documents", headers=other).json()["items"] == []
    assert client.delete(f"/v1/documents/{doc}", headers=other).status_code == 404
    query = {"question": "When does the Zephyr archive open?", "top_k": 3, "document_ids": [doc]}
    response = client.post("/v1/query", json=query, headers=auth)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert "Tuesday" in answer["answer"] and "[1]" in answer["answer"]
    assert answer["citations"][0]["document_id"] == doc
    assert answer["citations"][0]["page"] == 1
    assert answer["latency_ms"]["total"] > 0
    assert client.post("/v1/query", json=query, headers=other).json()["citations"] == []
    assert client.delete(f"/v1/documents/{doc}", headers=auth).status_code == 204
    assert client.post("/v1/query", json=query, headers=auth).json()["citations"] == []
    assert client.get(f"/v1/documents/{doc}", headers=auth).status_code == 404
