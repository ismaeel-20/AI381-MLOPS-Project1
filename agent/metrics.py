"""One process per pod. Never label time series with prompts or customer IDs."""
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()
SECONDS = (.05, .1, .25, .5, 1, 2, 5, 10, 20, 30, 45, 60, 90, 120, 180, 300, 480)


def counter(name, *labels):
    return Counter(name, name.replace("_", " "), labels, registry=REGISTRY)


def histogram(name, *labels, buckets=SECONDS):
    return Histogram(name, name.replace("_", " "), labels, buckets=buckets, registry=REGISTRY)


requests = counter("agent_requests_total", "status")
latency = histogram("agent_request_latency_seconds")
tokens = counter("llm_tokens_total", "direction", "model")
llm_latency = histogram("llm_request_latency_seconds")
calls = counter("tool_calls_total", "tool", "status")
tool_latency = histogram("tool_request_latency_seconds", "tool")
blocks = counter("guardrail_blocks_total", "reason")
features = histogram("churn_input_feature", "feature", buckets=(0, 1, 2, 3, 5, 10, 20, 30, 50, 75, 100, 150))
categories = counter("churn_input_category_total", "feature", "value")
predictions = histogram("churn_prediction", buckets=tuple(i / 10 for i in range(11)))

for status in ("ok", "error"):
    requests.labels(status)
    calls.labels("predict_churn", status)
for feature, values in {"contract": ("month-to-month", "one-year", "two-year"),
                        "internet_service": ("fiber", "dsl", "none")}.items():
    for value in values:
        categories.labels(feature, value)


def record_request(status, latency_s, blocked, reason=None):
    requests.labels(status).inc()
    latency.observe(latency_s)
    if blocked:
        reasons = {"pii", "prompt_injection", "too_long", "input_too_long", "empty_input"}
        blocks.labels(reason if reason in reasons else "other").inc()


def record_tokens(tokens_in, tokens_out, model):
    tokens.labels("in", model).inc(tokens_in)
    tokens.labels("out", model).inc(tokens_out)


def record_tool_call(name, status, latency_s):
    calls.labels(name, status).inc()
    tool_latency.labels(name).observe(latency_s)


def record_prediction(probability, args=None):
    predictions.observe(probability)
    if args:
        for key in ("tenure_months", "monthly_charges", "support_calls"):
            features.labels(key).observe(args[key])
        for key in ("contract", "internet_service"):
            categories.labels(key, args[key]).inc()


def render():
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
