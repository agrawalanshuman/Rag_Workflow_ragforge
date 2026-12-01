import json
import logging

from fastapi.testclient import TestClient

from ragforge.api.app import app
from ragforge.core.logging import JsonFormatter


def test_health_metrics_and_request_id() -> None:
    with TestClient(app) as client:
        result = client.get("/readyz", headers={"X-Request-ID": "ready-check"})
        assert result.json() == {"status": "ready"}
        assert result.headers["X-Request-ID"] == "ready-check"
        assert client.get("/healthz").json()["status"] == "ok"
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        for name in (
            "queue_depth",
            "ingestion_duration_seconds_count",
            "query_latency_seconds_count",
        ):
            assert f"ragforge_{name} " in metrics.text
        assert client.get("/v1/documents").status_code == 401
    record = logging.makeLogRecord({"msg": "indexed", "document_id": "doc"})
    fields = json.loads(JsonFormatter().format(record))
    assert fields["document_id"] == "doc" and "request_id" in fields
