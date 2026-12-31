"""The agent loop with a scripted fake LLM: no model, no network. Contract: docs/CONTRACT.md §1."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent import main
from agent.llm_client import LLMError, LLMReply, ToolCallRequest, parse_completion
from agent.tools import ToolResult

ARGS = {
    "tenure_months": 5,
    "monthly_charges": 89.9,
    "support_calls": 3,
    "contract": "month-to-month",
    "internet_service": "fiber",
}
RESPONSE_KEYS = {"answer", "tool_calls", "blocked", "block_reason", "tokens_in", "tokens_out", "latency_ms"}
AR_MESSAGE = "زبون صارله 5 شهور، بيدفع 89.9، عقده شهري، نته فايبر، واتصل بالدعم 3 مرات. في خطر يتركنا؟"

FALLBACK = "نسبة خطر ترك الشركة: 83% (خطر عالي).\nاتصل فيه وتأكد إن مشكلته مع الدعم انحلت نهائيًا."


class FakeLLM:
    """Returns the scripted replies in order and records what it was sent."""

    model = "fake"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def tool_reply(args=ARGS, name="predict_churn", call_id="call_1"):
    return LLMReply(content="", tool_calls=[ToolCallRequest(call_id, name, json.dumps(args))],
                    tokens_in=100, tokens_out=20)


def text_reply(text):
    return LLMReply(content=text, tokens_in=150, tokens_out=40)


@pytest.fixture
def run(monkeypatch):
    """Post a message with a fake LLM and a fake churn tool; return (response json, fake llm)."""

    def _run(message, *replies, tool=None):
        fake = FakeLLM(*replies)
        main.app.dependency_overrides[main.get_llm] = lambda: fake
        monkeypatch.setattr(
            main, "predict_churn",
            tool or (lambda raw: ToolResult(name="predict_churn", args=ARGS, result=0.827)),
        )
        try:
            response = TestClient(main.app).post("/chat", json={"message": message})
        finally:
            main.app.dependency_overrides.clear()
        assert response.status_code == 200
        return response.json(), fake

    return _run


def test_health_shape():
    data = TestClient(main.app).get("/health").json()
    assert set(data) == {"status", "model", "git_sha"} and data["status"] == "ok"


def test_metrics_endpoint():
    assert TestClient(main.app).get("/metrics").status_code == 200


def test_empty_message_is_rejected():
    main.app.dependency_overrides[main.get_llm] = lambda: FakeLLM()
    try:
        client = TestClient(main.app)
        assert client.post("/chat", json={"message": ""}).status_code == 422
        assert client.post("/chat", json={}).status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_full_flow_tool_then_answer(run):
    data, fake = run(AR_MESSAGE, tool_reply(), text_reply("اعرض عليه عقد سنة بخصم."))
    assert set(data) == RESPONSE_KEYS
    assert data["answer"] == "نسبة خطر ترك الشركة: 83% (خطر عالي).\nاعرض عليه عقد سنة بخصم."
    assert data["tool_calls"] == [{"name": "predict_churn", "args": ARGS, "result": 0.827, "error": None}]
    assert data["blocked"] is False
    assert (data["tokens_in"], data["tokens_out"]) == (250, 60)
    # The second LLM call sees the assistant tool call and the tool result.
    second = fake.calls[1]["messages"]
    assert second[0]["role"] == "system" and second[1]["content"] == AR_MESSAGE
    assert second[2]["tool_calls"][0]["function"]["name"] == "predict_churn"
    assert second[3] == {"role": "tool", "tool_call_id": "call_1", 
                         "content": '{"churn_probability": 0.827, "percent": "83%", "risk_level": "high"}'}


def test_suggestion_with_its_own_probability_is_replaced(run):
    data, _ = run(AR_MESSAGE, tool_reply(), text_reply("النسبة ٢٠٪ وهي منخفضة."))
    assert data["answer"] == FALLBACK


@pytest.mark.parametrize("suggestion", ["鉴于客户的高风险，我建议您提供优惠。", "Offer a discount.", "اعرض عليه 优惠 خصم"])
def test_suggestion_in_another_language_is_replaced(run, suggestion):
    data, _ = run(AR_MESSAGE, tool_reply(), text_reply(suggestion))
    assert data["answer"] == FALLBACK


def test_empty_suggestion_still_gives_the_prediction(run):
    data, _ = run(AR_MESSAGE, tool_reply(), text_reply(""))
    assert data["answer"] == FALLBACK


def test_invented_probability_without_tool_is_replaced(run):
    data, fake = run("what is your churn estimate?", text_reply("I estimate a 70% churn risk."))
    assert "70%" not in data["answer"]
    assert "won't give a probability" in data["answer"]
    assert data["tool_calls"] == []
    assert len(fake.calls) == 1


def test_off_topic_answer_is_kept(run):
    data, _ = run("what's the weather?", text_reply("I can only help with customer churn."))
    assert data["answer"] == "I can only help with customer churn."


@pytest.mark.parametrize("message", ["زبون زعلان وبده يلغي، شو نعمل؟", "The customer is unhappy. Will they leave?"])
def test_customer_without_any_values_asks_for_all_five(run, message):
    data, fake = run(message)
    assert fake.calls == [] and data["answer"].count("،" if "زبون" in message else ";") >= 4


def test_churn_api_down_never_gives_a_number(run):
    down = lambda raw: ToolResult(name="predict_churn", args=ARGS, error="churn_api_unavailable",
                                  detail="cannot reach churn-api")
    data, fake = run(AR_MESSAGE, tool_reply(), text_reply("حسب تقديري النسبة 60%."), tool=down)
    assert data["tool_calls"][0]["error"] == "churn_api_unavailable"
    assert data["tool_calls"][0]["result"] is None
    assert "60%" not in data["answer"]
    assert "ما رح أعطي نسبة" in data["answer"]
    assert "Do not invent a probability" in fake.calls[1]["messages"][-1]["content"]


def test_values_come_from_the_message_not_from_the_llm(run):
    seen = []

    def spy(args):
        seen.append(args)
        return ToolResult(name="predict_churn", args=args, result=0.827)

    run(AR_MESSAGE, tool_reply({**ARGS, "tenure_months": 60}), text_reply("83%"), tool=spy)
    assert seen == [ARGS]


def test_tool_is_called_even_if_the_llm_forgets(run):
    data, fake = run(AR_MESSAGE, text_reply("أحتاج معلومات إضافية."), text_reply("حل مشاكل الدعم."))
    assert data["tool_calls"][0]["result"] == 0.827
    assert data["answer"].endswith("حل مشاكل الدعم.")
    assert fake.calls[1]["messages"][-1]["role"] == "tool"
    assert (data["tokens_in"], data["tokens_out"]) == (300, 80)


def test_partial_description_asks_for_exactly_the_missing_values(run):
    data, fake = run("زبون عقده شهري ونته فايبر، هل ممكن يتركنا؟")
    assert data["tool_calls"] == [] and fake.calls == []
    assert "كم شهر" in data["answer"] and "كم بيدفع" in data["answer"] and "الدعم" in data["answer"]
    assert "نوع العقد" not in data["answer"] and "نوع النت" not in data["answer"]


def test_loop_stops_after_max_rounds(run):
    replies = [tool_reply(call_id=f"call_{i}") for i in range(main.MAX_TOOL_ROUNDS)]
    data, fake = run(AR_MESSAGE, *replies, text_reply("النسبة 83%."))
    assert len(fake.calls) == main.MAX_TOOL_ROUNDS + 1
    assert fake.calls[-1]["tools"] is None  # last call: answer only, no more tools
    assert len(data["tool_calls"]) == main.MAX_TOOL_ROUNDS


def test_unknown_tool_is_reported(run):
    data, _ = run("hi", tool_reply(name="delete_customer"), text_reply("I can only predict churn."))
    assert data["tool_calls"][0]["error"] == "unknown_tool"


def test_llm_down_returns_contract_shape(run):
    data, _ = run(AR_MESSAGE, LLMError("cannot reach the LLM"))
    assert set(data) == RESPONSE_KEYS
    assert data["answer"] and data["tool_calls"] == []


def test_blocked_message_skips_llm(run, monkeypatch):
    monkeypatch.setattr(main.guardrails, "check_input",
                        lambda text: {"allowed": False, "reason": "pii", "clean_text": ""})
    data, fake = run("my number is 0791234567")
    assert data["blocked"] is True and data["block_reason"] == "pii"
    assert fake.calls == []


def test_guardrails_clean_text_is_what_the_llm_sees(run, monkeypatch):
    monkeypatch.setattr(main.guardrails, "check_input",
                        lambda text: {"allowed": True, "reason": None, "clean_text": "[MASKED]"})
    _, fake = run("raw text", text_reply("ok"))
    assert fake.calls[0]["messages"][1]["content"] == "[MASKED]"


def test_parse_completion_reads_tool_calls_and_usage():
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason="tool_calls",
            message=SimpleNamespace(content=None, tool_calls=[SimpleNamespace(
                id="abc", function=SimpleNamespace(name="predict_churn", arguments='{"tenure_months": 5}'))]),
        )],
        usage=SimpleNamespace(prompt_tokens=321, completion_tokens=12),
    )
    reply = parse_completion(response)
    assert reply.content == ""
    assert reply.tool_calls[0].name == "predict_churn" and reply.tool_calls[0].id == "abc"
    assert (reply.tokens_in, reply.tokens_out) == (321, 12)


def test_parse_completion_without_usage():
    response = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=" hi ", tool_calls=None))],
        usage=None,
    )
    reply = parse_completion(response)
    assert (reply.content, reply.tool_calls, reply.tokens_in) == ("hi", [], 0)
