"""Agent API: guardrails -> LLM with the predict_churn tool -> answer. Contract: docs/CONTRACT.md §1."""

import os
import re
import time
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, Response
from pydantic import BaseModel, Field

from agent import guardrails, metrics
from agent.llm_client import LLM_MODEL, ChatClient, LLMError, OpenAIChatClient
from agent.prompts import SYSTEM_PROMPT, TOOLS, reply
from agent.tools import ToolResult, predict_churn
from agent.tracing import failed, trace_span

GIT_SHA = os.getenv("GIT_SHA", "local")
MAX_TOOL_ROUNDS = int(os.getenv("MAX_TOOL_ROUNDS", "3"))

# A probability-like number in the answer: "83%", "٨٣٪", "0.83", "83 percent", "83 بالمية".
NUMBER = r"[0-9٠-٩]+(?:[.,٫][0-9٠-٩]+)?"
PROBABILITY_PATTERN = re.compile(
    rf"{NUMBER}\s*(?:%|٪|percent|بالمية|بالمئة)|\b0\.[0-9]+", re.IGNORECASE
)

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


@lru_cache(maxsize=1)
def get_llm() -> ChatClient:
    return OpenAIChatClient()


@app.get("/health")
def health():
    return {"status": "ok", "model": LLM_MODEL, "git_sha": GIT_SHA}


@app.get("/metrics")
def metrics_endpoint():
    body, content_type = metrics.render()
    return Response(content=body, media_type=content_type)


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, http_response: Response,
         llm: Annotated[ChatClient, Depends(get_llm)]) -> ChatResponse:
    start = time.perf_counter()
    status = "ok"
    with trace_span("chat") as span:
        span.set_attribute("user.lang", "ar" if re.search(r"[\u0600-\u06ff]", request.message) else "en")
        with trace_span("guardrails") as guard:
            check = guardrails.check_input(request.message)

            guard.set_attribute("allowed", check["allowed"])
            guard.set_attribute("reason", check["reason"] or "none")

        if not check["allowed"]:
            span.set_attribute("blocked", True)
            span.set_attribute("block_reason", check["reason"])
            response = ChatResponse(
                answer=reply("blocked", request.message), blocked=True, block_reason=check["reason"]
            )
        else:
            try:
                response = run_agent(check["clean_text"], llm)
            except LLMError:
                status = "error"
                failed(span, "llm_error")
                response = ChatResponse(answer=reply("llm_unavailable", request.message))

        if any(call.error for call in response.tool_calls):
            status = "error"
            failed(span, "tool_error")
        span.set_attribute("blocked", response.blocked)
        latency_s = time.perf_counter() - start
        response.latency_ms = int(latency_s * 1000)
        span.set_attribute("tokens_in", response.tokens_in)
        span.set_attribute("tokens_out", response.tokens_out)
        http_response.headers["X-Agent-Status"] = status
        metrics.record_request(status, latency_s, response.blocked, response.block_reason)
        return response


def run_agent(text: str, llm: ChatClient) -> ChatResponse:
    """LLM <-> tool loop. At most MAX_TOOL_ROUNDS rounds with tools, then one final answer without tools."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}]
    results: list[ToolResult] = []
    tokens_in = tokens_out = 0
    answer = ""

    for round_no in range(MAX_TOOL_ROUNDS + 1):
        allow_tools = round_no < MAX_TOOL_ROUNDS
        llm_reply = llm.chat(messages, tools=TOOLS if allow_tools else None)
        tokens_in += llm_reply.tokens_in
        tokens_out += llm_reply.tokens_out

        if not llm_reply.tool_calls or not allow_tools:
            answer = llm_reply.content
            break

        messages.append(llm_reply.as_assistant_message())
        for call in llm_reply.tool_calls:
            if call.name == "predict_churn":
                result = predict_churn(call.arguments)
            else:
                result = ToolResult(name=call.name, args={}, error="unknown_tool",
                                    detail="only predict_churn is available")
            results.append(result)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result.to_llm_message()})

    return ChatResponse(
        answer=check_answer(answer, results, text),
        tool_calls=[ToolCall(**r.to_contract()) for r in results],
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def check_answer(answer: str, results: list[ToolResult], user_text: str) -> str:
    """Last line of defence against invented numbers.

    - No successful prediction but the answer contains a probability: the LLM made it up, replace it.
    - Successful prediction but the answer does not state it: add the model's number.
    """
    successes = [r for r in results if r.ok]
    if not successes:
        if not answer or PROBABILITY_PATTERN.search(answer):
            return reply("no_prediction", user_text)
        return answer

    pct = round(successes[-1].result * 100)
    stated = {m.group(0) for m in re.finditer(rf"{NUMBER}", answer.translate(_ARABIC_DIGITS))}
    if not answer:
        return reply("probability_line", user_text).format(pct=pct)
    if str(pct) not in stated and f"{successes[-1].result * 100:.1f}" not in stated:
        return f"{answer}\n\n{reply('probability_line', user_text).format(pct=pct)}"
    return answer


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
