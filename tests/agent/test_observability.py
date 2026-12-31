import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent import main, metrics, tools, tracing


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "tracer", provider.get_tracer("test"))
    yield exporter
    provider.shutdown()


def test_blocked_chat(monkeypatch, spans):
    monkeypatch.setattr(main.guardrails, "check_input", lambda text: {
        "allowed": False, "reason": "pii", "clean_text": ""})
    main.app.dependency_overrides[main.get_llm] = lambda: object()
    try:
        client = TestClient(main.app)
        response = client.post("/chat", json={"message": "private-example"})
        assert response.json()["blocked"]
        body = client.get("/metrics").text
        assert 'guardrail_blocks_total{reason="pii"}' in body
        assert "private-example" not in body
        guard, chat = spans.get_finished_spans()
        assert guard.parent.span_id == chat.context.span_id
        assert chat.attributes["blocked"]
        assert "private-example" not in str(chat.attributes)
    finally:
        main.app.dependency_overrides.pop(main.get_llm)


@pytest.mark.parametrize("status", [200, 503])
def test_tool_trace(spans, status):
    args = dict(tenure_months=5, monthly_charges=89.9, support_calls=3,
                contract="two-year", internet_service="fiber")
    transport = httpx.MockTransport(lambda req: httpx.Response(status, json={"churn_probability": 0.83}))
    before = metrics.REGISTRY.get_sample_value("churn_prediction_count")
    with httpx.Client(transport=transport) as client:
        result = tools.predict_churn(args, client=client)
    span, = spans.get_finished_spans()
    assert span.attributes["http.status_code"] == status
    assert span.status.is_ok == result.ok == (status == 200)
    assert metrics.REGISTRY.get_sample_value("churn_prediction_count") == before + int(result.ok)


def test_exception_redaction(spans):
    with pytest.raises(ValueError):
        with tracing.trace_span("llm.chat"):
            raise ValueError("secret-message")
    span, = spans.get_finished_spans()
    assert not span.status.is_ok
    assert span.attributes["llm.latency_ms"] >= 0
    assert span.events[0].name == "exception"
    assert "secret-message" not in str(span.events[0].attributes)
