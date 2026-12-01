import json
import secrets
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete

from ragforge.api.app import app
from ragforge.core.auth import issue_key
from ragforge.core.config import get_settings
from ragforge.db.models import Tenant
from ragforge.db.session import SessionLocal
from ragforge.ingestion.worker import run_once


@pytest.fixture
def tenants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, str]]]:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_provider", "fake")
    monkeypatch.setattr(settings, "llm_provider", "fake")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(secrets.token_urlsafe()))
    monkeypatch.setattr(settings, "anthropic_api_key", SecretStr(secrets.token_urlsafe()))
    ids: list[UUID] = []
    headers: list[dict[str, str]] = []
    try:
        with SessionLocal() as db:
            for _ in range(2):
                tenant_id, token = issue_key(db)
                ids.append(tenant_id)
                headers.append({"Authorization": f"Bearer {token}"})
        yield headers
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Tenant).where(Tenant.id.in_(ids)))


@pytest.fixture
def provider_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def handle_request(transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/messages":
            calls.append(("anthropic", request.headers["x-api-key"]))
            return httpx.Response(
                200,
                json={
                    "id": "message",
                    "type": "message",
                    "role": "assistant",
                    "model": "test",
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 5, "output_tokens": 5},
                    "content": [{"type": "text", "text": "Amber [1]"}],
                },
            )
        token = request.headers["Authorization"].removeprefix("Bearer ")
        if path == "/v1/embeddings":
            calls.append(("embedding", token))
            inputs = json.loads(request.content)["input"]
            rows = [
                {"object": "embedding", "index": i, "embedding": [1.0, 0.0]}
                for i in range(len(inputs))
            ]
            return httpx.Response(
                200,
                json={
                    "data": rows,
                    "object": "list",
                    "model": "test",
                    "usage": {"prompt_tokens": 5, "total_tokens": 5},
                },
            )
        assert path == "/v1/chat/completions"
        calls.append(("chat", token))
        return httpx.Response(
            200,
            json={
                "id": "chat",
                "object": "chat.completion",
                "created": 0,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "Amber [1]"},
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    return calls


def test_two_tenants_use_their_own_keys_for_ingestion_and_queries(
    tenants: list[dict[str, str]],
    provider_calls: list[tuple[str, str]],
) -> None:
    endpoint = "/v1/provider-keys/openai"
    keys = [secrets.token_urlsafe(), secrets.token_urlsafe()]
    with TestClient(app) as client:
        assert client.put(endpoint, json={"api_key": keys[0]}).status_code == 401
        assert client.get("/v1/provider-keys").status_code == 401
        assert client.delete(endpoint).status_code == 401
        doc_ids = []
        for headers, key in zip(tenants, keys, strict=True):
            assert client.get("/v1/provider-keys", headers=headers).json() == {"providers": []}
            saved = client.put(endpoint, headers=headers, json={"api_key": key})
            assert saved.status_code == 204 and saved.content == b""
            assert client.get("/v1/provider-keys", headers=headers).json() == {
                "providers": ["openai"]
            }
            for bad_key in ({"secret": key}, key + "\nextra"):
                invalid = client.put(endpoint, headers=headers, json={"api_key": bad_key})
                assert invalid.status_code == 422
                assert key not in invalid.text
            upload = client.post(
                "/v1/documents",
                headers=headers,
                files={"file": ("color.txt", b"The recording lamp is amber.")},
            )
            assert upload.status_code == 202
            doc_ids.append(upload.json()["id"])
        # Pending jobs must resolve the current key from their own tenant's database row.
        keys[0] = secrets.token_urlsafe()
        assert (
            client.put(endpoint, headers=tenants[0], json={"api_key": keys[0]}).status_code == 204
        )
        assert run_once() and run_once()
        assert sorted(provider_calls) == sorted(("embedding", key) for key in keys)
        for headers, key, doc in zip(tenants, keys, doc_ids, strict=True):
            provider_calls.clear()
            answer = client.post("/v1/query", headers=headers, json={"question": "Which color?"})
            assert answer.status_code == 200, answer.text
            assert [c["document_id"] for c in answer.json()["citations"]] == [doc]
            assert provider_calls == [("embedding", key), ("chat", key)]
        assert client.delete(endpoint, headers=tenants[0]).status_code == 204
        assert client.get("/v1/provider-keys", headers=tenants[0]).json() == {"providers": []}
        assert client.get("/v1/provider-keys", headers=tenants[1]).json() == {
            "providers": ["openai"]
        }


def test_anthropic_only_uses_offline_embeddings_and_its_owner_key(
    tenants: list[dict[str, str]],
    provider_calls: list[tuple[str, str]],
) -> None:
    key = secrets.token_urlsafe()
    with TestClient(app, headers=tenants[0]) as client:
        assert client.put("/v1/provider-keys/anthropic", json={"api_key": key}).status_code == 204
        assert client.get("/v1/provider-keys").json() == {"providers": ["anthropic"]}
        upload = client.post("/v1/documents", files={"file": ("lamp.txt", b"Amber lamps.")})
        assert upload.status_code == 202
        assert run_once()
        answer = client.post("/v1/query", json={"question": "Which lamp?"})
        assert answer.status_code == 200
        assert answer.json()["citations"][0]["document_id"] == upload.json()["id"]
        assert provider_calls == [("anthropic", key)]


def test_unconfigured_tenant_cannot_use_deployment_openai_key(
    tenants: list[dict[str, str]],
    provider_calls: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "embedding_provider", "openai")
    with TestClient(app, headers=tenants[0]) as client:
        upload = client.post("/v1/documents", files={"file": ("lamp.txt", b"Amber lamps.")})
        assert upload.status_code in (409, 422)
        assert client.post("/v1/query", json={"question": "Which lamp?"}).status_code in (409, 422)
        assert provider_calls == []


def test_credentials_are_encrypted_and_bound_to_tenant(
    tenants: list[dict[str, str]],
) -> None:
    from sqlalchemy import select

    from ragforge.core.provider_keys import ProviderKeyError, read_keys
    from ragforge.db.models import ProviderKey

    secret = secrets.token_urlsafe()
    with TestClient(app) as client:
        for headers in tenants:
            assert (
                client.put(
                    "/v1/provider-keys/openai", headers=headers, json={"api_key": secret}
                ).status_code
                == 204
            )
        with SessionLocal() as db:
            rows = list(db.scalars(select(ProviderKey)))
            assert len(rows) == 2
            assert all(secret.encode() not in row.ciphertext for row in rows)
            assert rows[0].ciphertext != rows[1].ciphertext
            rows[0].ciphertext = rows[1].ciphertext
            db.flush()
            with pytest.raises(ProviderKeyError):
                read_keys(db, rows[0].tenant_id)
