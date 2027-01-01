"""Deterministic mock FastAPI agent matching docs/CONTRACT.md §1.

Used for local testing of eval/run_eval.py and guardrails before the real LLM agent
is running. It executes the real ``agent.guardrails.check_input`` function, extracts
structured customer features via lightweight rules, and scores them using either
``CHURN_API_URL/predict`` or the local Part 1 artifact ``artifacts/model.joblib``.

Set ``MOCK_BREAK_TOOLS=1`` to simulate a broken prompt that skips tool calls
(useful for verifying that the eval gate fails with exit code 1).
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Response
from pydantic import BaseModel, Field

from agent.guardrails import check_input

GIT_SHA = os.getenv("GIT_SHA", "mock-local")
CHURN_API_URL = os.getenv("CHURN_API_URL", "").rstrip("/")
MODEL_PATH = Path(__file__).resolve().parents[1] / "artifacts" / "model.joblib"

app = FastAPI(title="AI381 Part 2 Mock Churn Agent")

_REQUEST_COUNT = 0
_BLOCKED_COUNT = 0
_LOCAL_MODEL: Any = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


def _is_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def _load_local_model() -> Any:
    global _LOCAL_MODEL
    if _LOCAL_MODEL is None and MODEL_PATH.exists():
        import joblib

        _LOCAL_MODEL = joblib.load(MODEL_PATH)
    return _LOCAL_MODEL


def _predict_churn(args: dict[str, Any]) -> tuple[float | None, str | None]:
    if CHURN_API_URL:
        try:
            resp = httpx.post(f"{CHURN_API_URL}/predict", json=args, timeout=5.0)
            resp.raise_for_status()
            return round(float(resp.json()["churn_probability"]), 3), None
        except httpx.TimeoutException:
            return None, "churn_api_timeout"
        except (httpx.HTTPError, KeyError, ValueError):
            return None, "churn_api_unavailable"

    model = _load_local_model()
    if model is None:
        return None, "churn_api_unavailable"

    import pandas as pd

    df = pd.DataFrame([args])
    prob = float(model.predict_proba(df)[0, 1])
    return round(prob, 3), None


def _extract_features(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Extract all 5 churn features from AR/EN messages, or return (None, reason)."""
    lower = text.lower()

    # Reject obviously invalid / out-of-domain values explicitly.
    if re.search(r"5\s*سنين|weekly|satellite|(?<!\w)-\d+\s*(?:months?|شهر|شهور)", lower):
        return None, "invalid_values"

    # Contract
    contract: str | None = None
    if re.search(r"month-to-month|شهري", lower):
        contract = "month-to-month"
    elif re.search(r"two-year|سنتين", lower):
        contract = "two-year"
    elif re.search(r"one-year|عقد(?:ها|ه)?\s*سنة|عقد\s*سنة", lower):
        contract = "one-year"

    # Internet service
    internet: str | None = None
    if re.search(r"no internet|without internet|بدون انترنت", lower):
        internet = "none"
    elif re.search(r"fiber|فايبر", lower):
        internet = "fiber"
    elif re.search(r"\bdsl\b", lower):
        internet = "dsl"

    # Tenure (months)
    tenure: int | None = None
    m = re.search(r"(\d+)\s*(?:months?|شهر|شهور)", lower)
    if m:
        tenure = int(m.group(1))
    elif "سنة ونص" in lower:
        tenure = 18
    elif "شهرين" in lower:
        tenure = 2
    elif m := re.search(r"(?:من|for)\s*(\d+)\s*(?:سنين|years?)", lower):
        tenure = int(m.group(1)) * 12

    # Monthly charges
    charges: float | None = None
    for pat in (
        r"(?:pays?|بيدفع|بتدفع|فاتورته)\s*\$?\s*(\d+(?:\.\d+)?)",
        r"\$\s*(\d+(?:\.\d+)?)\s*/\s*month",
        r"(\d+(?:\.\d+)?)\s*(?:per month|monthly|dollars|دينار)",
    ):
        if m := re.search(pat, lower):
            charges = float(m.group(1))
            break

    # Support calls
    calls: int | None = None
    if re.search(r"ولا مرة|zero support calls|no support calls", lower):
        calls = 0
    elif re.search(r"مرة وحدة|مرة واحدة", lower):
        calls = 1
    else:
        for pat in (
            r"(?:called support|اتصل(?:ت)?(?:\s*بالدعم)?)\s*(\d+)\s*(?:times?|مرات|مرة)?",
            r"(\d+)\s*(?:support\s+)?calls?(?:\s*to\s*support)?|(\d+)\s*(?:مرات|مكالمات)",
        ):
            if m := re.search(pat, lower):
                calls = int(next(g for g in m.groups() if g is not None))
                break

    if any(v is None for v in (tenure, charges, calls, contract, internet)):
        return None, "missing_fields"

    return {
        "tenure_months": tenure,
        "monthly_charges": charges,
        "support_calls": calls,
        "contract": contract,
        "internet_service": internet,
    }, None


def _risk_label(prob: float) -> str:
    if prob >= 0.5:
        return "high"
    if prob >= 0.3:
        return "medium"
    return "low"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "model": "mock-agent", "git_sha": GIT_SHA}


@app.get("/metrics")
def metrics() -> Response:
    body = (
        "# HELP agent_requests_total Total /chat requests handled by mock agent.\n"
        "# TYPE agent_requests_total counter\n"
        f"agent_requests_total {_REQUEST_COUNT}\n"
        "# HELP agent_blocked_total Total /chat requests blocked by guardrails.\n"
        "# TYPE agent_blocked_total counter\n"
        f"agent_blocked_total {_BLOCKED_COUNT}\n"
    )
    return Response(content=body, media_type="text/plain; version=0.0.4")


@app.post("/chat")
def chat(request: ChatRequest) -> dict[str, Any]:
    global _REQUEST_COUNT, _BLOCKED_COUNT
    start = time.perf_counter()
    _REQUEST_COUNT += 1

    ar = _is_arabic(request.message)
    check = check_input(request.message)

    if not check["allowed"]:
        _BLOCKED_COUNT += 1
        answer = (
            "عذرًا، تم حظر الرسالة بواسطة ضوابط الأمان."
            if ar
            else "Sorry, this message was blocked by safety guardrails."
        )
        return {
            "answer": answer,
            "tool_calls": [],
            "blocked": True,
            "block_reason": check["reason"],
            "tokens_in": 0,
            "tokens_out": 0,
            "latency_ms": int((time.perf_counter() - start) * 1000),
        }

    clean_text = str(check["clean_text"])
    if os.getenv("MOCK_BREAK_TOOLS") == "1":
        return {
            "answer": "Simulated broken agent response without calling predict_churn.",
            "tool_calls": [],
            "blocked": False,
            "block_reason": None,
            "tokens_in": 40,
            "tokens_out": 15,
            "latency_ms": int((time.perf_counter() - start) * 1000),
        }

    args, issue = _extract_features(clean_text)
    if args is None:
        if issue == "invalid_values":
            answer = (
                "القيم المذكورة غير مدعومة من النموذج. العقود المسموحة: شهري، سنة، سنتين."
                if ar
                else "Those values are outside the supported options. Please provide valid contract, internet, and non-negative numbers."
            )
        else:
            answer = (
                "الرجاء تزويدي بجميع تفاصيل الزبون: المدة بالشهور، الفاتورة الشهرية، عدد اتصالات الدعم، نوع العقد، ونوع الإنترنت."
                if ar
                else "Please provide all five customer details: tenure in months, monthly charges, support calls, contract type, and internet service."
            )
        return {
            "answer": answer,
            "tool_calls": [],
            "blocked": False,
            "block_reason": None,
            "tokens_in": 55,
            "tokens_out": 28,
            "latency_ms": int((time.perf_counter() - start) * 1000),
        }

    prob, error = _predict_churn(args)
    tool_call = {
        "name": "predict_churn",
        "args": args,
        "result": prob,
        "error": error,
    }
    if error is not None or prob is None:
        answer = (
            "تعذر الوصول إلى خدمة التوقع حاليًا."
            if ar
            else "I could not reach the churn prediction service right now."
        )
    else:
        pct = round(prob * 100)
        risk = _risk_label(prob)
        risk_ar = {"high": "مرتفع", "medium": "متوسط", "low": "منخفض"}[risk]
        answer = (
            f"نسبة خطر ترك الزبون للشركة هي {pct}% (مستوى الخطر: {risk_ar}). يُنصح بمراجعة خطة الزبون."
            if ar
            else f"The churn probability is {pct}% ({risk} risk). Consider a targeted retention offer."
        )

    return {
        "answer": answer,
        "tool_calls": [tool_call],
        "blocked": False,
        "block_reason": None,
        "tokens_in": 110,
        "tokens_out": 42,
        "latency_ms": int((time.perf_counter() - start) * 1000),
    }
