"""Phase 0: the agent answers in the contract shape (docs/CONTRACT.md §1)."""

from fastapi.testclient import TestClient

from agent.main import app

client = TestClient(app)

RESPONSE_KEYS = {"answer", "tool_calls", "blocked", "block_reason", "tokens_in", "tokens_out", "latency_ms"}


def test_health_shape():
    response = client.get("/health")
    assert response.status_code == 200
    assert set(response.json()) == {"status", "model", "git_sha"}
    assert response.json()["status"] == "ok"


def test_chat_shape():
    response = client.post("/chat", json={"message": "customer, 5 months, monthly contract, fiber"})
    assert response.status_code == 200
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["blocked"] is False
    call = data["tool_calls"][0]
    assert call["name"] == "predict_churn"
    assert 0 <= call["result"] <= 1


def test_chat_rejects_empty_message():
    assert client.post("/chat", json={"message": ""}).status_code == 422
    assert client.post("/chat", json={}).status_code == 422


def test_metrics_endpoint():
    assert client.get("/metrics").status_code == 200
