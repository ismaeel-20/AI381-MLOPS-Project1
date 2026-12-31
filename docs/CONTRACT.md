# Part 2 Contract

> **Status: draft.** Any change to this file needs approval from all three members (Waleed, Saif, Ismaeel).

This file fixes the interfaces between the three parts of Part 2 so each member can work alone:
the agent (Waleed), guardrails and evaluation (Saif), and observability and cost (Ismaeel).

## 1. Agent HTTP API

### `POST /chat`

Request:

```json
{"message": "زبون صارله 5 شهور، بيدفع 89.9، عقده شهري، نته فايبر، واتصل بالدعم 3 مرات. في خطر يتركنا؟"}
```

- `message`: string, 1 to 4000 characters. An empty or missing message returns `422`.

Response (`200`, always this shape, also when the message is blocked or the tool fails):

```json
{
  "answer": "...",
  "tool_calls": [
    {
      "name": "predict_churn",
      "args": {"tenure_months": 5, "monthly_charges": 89.9, "support_calls": 3,
               "contract": "month-to-month", "internet_service": "fiber"},
      "result": 0.827,
      "error": null
    }
  ],
  "blocked": false,
  "block_reason": null,
  "tokens_in": 120,
  "tokens_out": 45,
  "latency_ms": 2300
}
```

| Field | Type | Meaning |
|---|---|---|
| `answer` | string | Final reply, in the user's language |
| `tool_calls` | list | Every tool call in this request, in order. Empty if no tool was called |
| `tool_calls[].result` | float or null | Churn probability (0..1), `null` if the call failed |
| `tool_calls[].error` | string or null | Why the call failed (`invalid_args`, `churn_api_unavailable`, `churn_api_timeout`, `churn_api_bad_response`, `unknown_tool`) |
| `blocked` | bool | `true` if guardrails stopped the message. Then the LLM is not called |
| `block_reason` | string or null | Reason from `check_input` (see §3) |
| `tokens_in` / `tokens_out` | int | Sum over all LLM calls in this request (from `response.usage`) |
| `latency_ms` | int | Wall time of the whole request |

### `GET /health`

```json
{"status": "ok", "model": "<LLM_MODEL>", "git_sha": "<GIT_SHA>"}
```

### `GET /metrics`

Prometheus text format, produced by `agent/metrics.py` (§4).

## 2. Tool

```text
predict_churn(
    tenure_months:    int   >= 0,
    monthly_charges:  float >= 0,
    support_calls:    int   >= 0,
    contract:         "month-to-month" | "one-year" | "two-year",
    internet_service: "fiber" | "dsl" | "none",
) -> float (0..1)
```

- Calls `POST {CHURN_API_URL}/predict` (Part 1) and returns `churn_probability`.
- Arguments are validated **before** the call, because Part 1 accepts any string for `contract` and
  `internet_service` and returns a wrong number without an error.
- Common Arabic and English words are mapped to the model values (`شهري` → `month-to-month`,
  `سنتين` → `two-year`, `فايبر` → `fiber`, Arabic digits `٨٩٫٩` → `89.9`). Unknown words are rejected, not guessed.
- The five values are read from the message by rules (`agent/extract.py`), never taken from the LLM: small models
  changed them silently ("5 شهور" became 60 months). `tool_calls[].args` shows these values.
- If some values are missing or unclear, the agent asks for exactly those. This reply does not call the LLM, so
  `tool_calls` is empty and the token counts are 0.
- If all five are known, the tool is always called, even when the LLM forgets to ask for it.
- The first line of the answer (probability and risk level) is written by code; the LLM only adds a suggestion.
- Risk levels (`agent/tools.py`): high `>= 0.50`, medium `>= 0.30`, low below that.
  **Proposed, needs approval:** `SAIF.md` uses `> 0.60` for high.
- Timeout: 5 seconds (`CHURN_API_TIMEOUT_S`). If `churn-api` is down, the agent says so in its answer and never invents a number.
- The tool records its own span (`tool.predict_churn`) and calls `record_tool_call` and `record_prediction`.

## 3. Guardrails (`agent/guardrails.py`, owner: Saif)

```python
check_input(text: str) -> {"allowed": bool, "reason": str | None, "clean_text": str}
```

- `reason` values: `empty_input`, `input_too_long`, `pii_masked`, `prompt_injection` (more can be added with agreement).
- An empty string or more than 4000 characters is rejected earlier by the API with `422`; `empty_input` covers
  whitespace-only text and `input_too_long` covers a lower limit set in `guardrails.py`.
- **Open (Saif to confirm):** does `pii_masked` mean `allowed: true` with the data masked in `clean_text`, or
  `allowed: false`? The team plan's checklist expects `blocked: true` for a phone number. `/chat` returns
  `block_reason` only when `allowed` is `false`.
- `clean_text` is what the agent sends to the LLM (for example with masked data).

## 4. Observability (owner: Ismaeel)

`agent/tracing.py`:

```python
trace_span(name: str, **attributes)   # context manager; yields a span with .set_attribute(key, value)
```

Span names used by the agent: `chat`, `guardrails`, `llm.chat`, `tool.predict_churn`.
Tracing configures itself on import from `OTEL_EXPORTER_OTLP_ENDPOINT` (no-op if unset).

`agent/metrics.py`:

```python
record_request(status: str, latency_s: float, blocked: bool) -> None   # status: "ok" | "error"
record_tokens(tokens_in: int, tokens_out: int, model: str) -> None
record_tool_call(name: str, status: str, latency_s: float) -> None      # status: "ok" | "error"
record_prediction(probability: float) -> None                           # for drift
render() -> tuple[bytes, str]                                            # body, content type for /metrics
```

## 5. Kubernetes

| Service | Port | Namespace |
|---|---|---|
| `churn-api` | 80 | default |
| `agent` | 8000 | default |
| `llm` | 8000 | default |

Agent environment variables:

| Variable | Example |
|---|---|
| `LLM_BASE_URL` | `http://llm:8000/v1` |
| `LLM_MODEL` | `qwen2.5:1.5b-instruct-q4_K_M` (from ConfigMap `llm-config`) |
| `CHURN_API_URL` | `http://churn-api:80` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://jaeger:4317` |
| `GIT_SHA` | set at image build time |
| `LLM_TIMEOUT_S` | `120` (optional, CPU inference is slow) |
| `LLM_MAX_TOKENS` | `300` (optional) |
| `MAX_TOOL_ROUNDS` | `3` (optional, LLM ↔ tool rounds before a forced final answer) |
| `CHURN_API_TIMEOUT_S` | `5` (optional) |

If the LLM is unreachable, `/chat` still returns `200` in the shape above with an apology in `answer`,
and `record_request` is called with `status="error"`.

## 6. Image

- Built from the repo root: `docker build -f agent/Dockerfile --build-arg GIT_SHA=<sha> -t ghcr.io/ismaeel-20/churn-agent:<sha> .`
- Runs as non-root (uid 10001) on port 8000.
