"""Talk to the LLM through the OpenAI-compatible API (vLLM and Ollama both serve it).

`openai` is imported only when a real client is built, so the agent tests (which use a fake
client) still run in Part 1's CI, which does not install it.
"""

import os
import time
from dataclasses import dataclass, field
from typing import Protocol

from agent import metrics
from agent.tracing import trace_span

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://llm:8000/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
LLM_API_KEY = os.getenv("LLM_API_KEY", "EMPTY")  # self-hosted: no real key needed
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "120"))  # CPU inference is slow
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "300"))


class LLMError(RuntimeError):
    """The LLM could not be reached or returned an error."""


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: str  # JSON string, as the model produced it


@dataclass
class LLMReply:
    content: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    finish_reason: str | None = None

    def as_assistant_message(self) -> dict:
        """The assistant turn to append to the conversation before the tool results."""
        message: dict = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in self.tool_calls
            ]
        return message


class ChatClient(Protocol):
    model: str

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> LLMReply: ...


def parse_completion(response) -> LLMReply:
    """Turn an OpenAI ChatCompletion into an LLMReply. Pure function: tested without `openai`."""
    choice = response.choices[0]
    message = choice.message
    calls = [
        ToolCallRequest(id=tc.id or f"call_{i}", name=tc.function.name, arguments=tc.function.arguments or "{}")
        for i, tc in enumerate(message.tool_calls or [])
    ]
    usage = getattr(response, "usage", None)
    return LLMReply(
        content=(message.content or "").strip(),
        tool_calls=calls,
        tokens_in=getattr(usage, "prompt_tokens", 0) or 0,
        tokens_out=getattr(usage, "completion_tokens", 0) or 0,
        finish_reason=choice.finish_reason,
    )


class OpenAIChatClient:
    """Real client. One instance per process."""

    def __init__(
        self,
        base_url: str = LLM_BASE_URL,
        model: str = LLM_MODEL,
        api_key: str = LLM_API_KEY,
        timeout_s: float = LLM_TIMEOUT_S,
        max_tokens: int = LLM_MAX_TOKENS,
    ):
        import openai  # lazy: see module docstring

        self._openai = openai
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=0)
        self.model = model
        self.max_tokens = max_tokens

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> LLMReply:
        kwargs = {"model": self.model, "messages": messages, "max_tokens": self.max_tokens, "temperature": 0}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        start = time.perf_counter()
        with trace_span("llm.chat", **{"llm.model": self.model, "llm.messages": len(messages)}) as span:
            try:
                response = self._client.chat.completions.create(**kwargs)
            except self._openai.APITimeoutError as exc:
                span.set_attribute("error", "timeout")
                raise LLMError(f"LLM timeout after {time.perf_counter() - start:.1f}s") from exc
            except self._openai.APIConnectionError as exc:
                span.set_attribute("error", "connection")
                raise LLMError("cannot reach the LLM") from exc
            except self._openai.APIStatusError as exc:
                span.set_attribute("error", f"http_{exc.status_code}")
                raise LLMError(f"LLM returned HTTP {exc.status_code}") from exc

            reply = parse_completion(response)
            span.set_attribute("llm.tokens_in", reply.tokens_in)
            span.set_attribute("llm.tokens_out", reply.tokens_out)
            span.set_attribute("llm.tool_calls", len(reply.tool_calls))

        metrics.record_tokens(reply.tokens_in, reply.tokens_out, self.model)
        return reply
