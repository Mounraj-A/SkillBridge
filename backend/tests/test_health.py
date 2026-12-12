from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session


def test_health_endpoint_returns_standard_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Trace-ID": "trace-health-123"})

    assert response.status_code == 200
    assert response.headers["X-Trace-ID"] == "trace-health-123"

    body = response.json()
    assert body["success"] is True
    assert body["error"] is None
    assert body["traceId"] == "trace-health-123"
    assert body["data"]["status"] == "ok"
    assert body["data"]["database"] == "ok"


def test_health_generates_trace_id_when_missing(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["traceId"]
    assert response.headers["X-Trace-ID"] == body["traceId"]


def test_pgvector_extension_is_enabled(db_session: Session) -> None:
    ext = db_session.execute(
        text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
    ).scalar()
    assert ext == "vector"
