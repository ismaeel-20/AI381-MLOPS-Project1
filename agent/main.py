"""Agent API. Phase 0 STUB: /chat returns a fixed reply in the contract shape (docs/CONTRACT.md §1).

The LLM and the churn tool are wired in later; guardrails, tracing and metrics are already called
through their contract functions so teammates can swap in the real modules without touching this file.
"""

import os
import time

from fastapi import FastAPI, Response
from pydantic import BaseModel, Field

from agent import guardrails, metrics
from agent.tracing import trace_span

LLM_MODEL = os.getenv("LLM_MODEL", "stub")
GIT_SHA = os.getenv("GIT_SHA", "local")

STUB_ARGS = {
    "tenure_months": 5,
    "monthly_charges": 89.9,
    "support_calls": 3,
    "contract": "month-to-month",
    "internet_service": "fiber",
}
STUB_PROBABILITY = 0.827

app = FastAPI(title="AI381 Part 2 Churn Agent")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ToolCall(BaseModel):
    name: str
    args: dict
    result: float | None = None
    error: str | None = None


class ChatResponse(BaseModel):
    answer: str
    tool_calls: list[ToolCall] = []
    blocked: bool = False
    block_reason: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0


@app.get("/health")
def health():
    return {"status": "ok", "model": LLM_MODEL, "git_sha": GIT_SHA}


@app.get("/metrics")
def metrics_endpoint():
    body, content_type = metrics.render()
    return Response(content=body, media_type=content_type)


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    start = time.perf_counter()
    with trace_span("chat") as span:
        with trace_span("guardrails"):
            check = guardrails.check_input(request.message)

        if not check["allowed"]:
            span.set_attribute("blocked", True)
            response = ChatResponse(
                answer="Sorry, I can't process this message.",
                blocked=True,
                block_reason=check["reason"],
            )
        else:
            # STUB: replaced by the LLM + predict_churn loop.
            metrics.record_tool_call("predict_churn", "ok", 0.0)
            metrics.record_prediction(STUB_PROBABILITY)
            response = ChatResponse(
                answer=f"[stub] Churn risk is {STUB_PROBABILITY:.0%}.",
                tool_calls=[ToolCall(name="predict_churn", args=STUB_ARGS, result=STUB_PROBABILITY)],
            )

        latency_s = time.perf_counter() - start
        response.latency_ms = int(latency_s * 1000)
        metrics.record_tokens(response.tokens_in, response.tokens_out, LLM_MODEL)
        metrics.record_request("ok", latency_s, response.blocked)
        return response
