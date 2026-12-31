"""The predict_churn tool: validate the LLM's arguments, then call the Part 1 churn-api.

Contract: docs/CONTRACT.md §2. Part 1's /predict accepts any string for `contract` and
`internet_service` and returns a wrong number without an error, so every argument is checked
here first. Only httpx and pydantic are imported, so these tests also run in Part 1's CI.
"""

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from agent import metrics
from agent.tracing import failed, trace_span

CHURN_API_URL = os.getenv("CHURN_API_URL", "http://churn-api:80")
TIMEOUT_S = float(os.getenv("CHURN_API_TIMEOUT_S", "5"))

# Risk levels are computed here, not by the LLM. Changing HIGH_RISK needs team agreement (docs/CONTRACT.md §2).
HIGH_RISK = 0.50
MEDIUM_RISK = 0.30


def risk_level(probability: float) -> str:
    return "high" if probability >= HIGH_RISK else "medium" if probability >= MEDIUM_RISK else "low"


CONTRACTS = ("month-to-month", "one-year", "two-year")
INTERNET_SERVICES = ("fiber", "dsl", "none")

# Common words, in Arabic and English, mapped to the values the Part 1 model was trained on.
CONTRACT_SYNONYMS = {
    "month-to-month": "month-to-month", "month to month": "month-to-month", "monthly": "month-to-month",
    "mtm": "month-to-month", "شهري": "month-to-month", "شهرية": "month-to-month",
    "شهر بشهر": "month-to-month", "عقد شهري": "month-to-month",
    "one-year": "one-year", "one year": "one-year", "1 year": "one-year", "1-year": "one-year",
    "yearly": "one-year", "annual": "one-year", "سنة": "one-year", "سنه": "one-year",
    "سنوي": "one-year", "عقد سنة": "one-year", "سنة وحدة": "one-year",
    "two-year": "two-year", "two year": "two-year", "two years": "two-year", "2 year": "two-year",
    "2 years": "two-year", "2-year": "two-year", "سنتين": "two-year", "سنتان": "two-year",
    "عقد سنتين": "two-year",
}
INTERNET_SYNONYMS = {
    "fiber": "fiber", "fibre": "fiber", "fiber optic": "fiber", "fiber-optic": "fiber",
    "فايبر": "fiber", "الياف": "fiber", "ألياف": "fiber", "الياف ضوئية": "fiber", "ألياف ضوئية": "fiber",
    "dsl": "dsl", "adsl": "dsl", "vdsl": "dsl", "دي اس ال": "dsl",
    "none": "none", "no": "none", "no internet": "none", "بدون": "none", "بدون انترنت": "none",
    "بدون نت": "none", "ما في": "none", "ما عنده": "none", "لا يوجد": "none",
}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")


def _normalize_word(value: object, synonyms: dict[str, str]) -> object:
    """Lower-case and map a known synonym to its model value. Unknown words pass through unchanged
    so validation rejects them: the agent must ask, never guess."""
    if not isinstance(value, str):
        return value
    text = " ".join(value.strip().lower().replace("_", "-").split())
    if text in synonyms:
        return synonyms[text]
    if text.startswith("ال") and text[2:] in synonyms:  # "الفايبر" -> "فايبر"
        return synonyms[text[2:]]
    return text


def _normalize_number(value: object) -> object:
    """Accept Arabic-Indic digits ("٨٩٫٩") and surrounding spaces in numbers."""
    if isinstance(value, str):
        return value.strip().translate(ARABIC_DIGITS)
    return value


class ChurnArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenure_months: int = Field(ge=0, le=600)
    monthly_charges: float = Field(ge=0, le=10_000)
    support_calls: int = Field(ge=0, le=1_000)
    contract: Literal["month-to-month", "one-year", "two-year"]
    internet_service: Literal["fiber", "dsl", "none"]

    @field_validator("tenure_months", "monthly_charges", "support_calls", mode="before")
    @classmethod
    def _numbers(cls, value):
        return _normalize_number(value)

    @field_validator("contract", mode="before")
    @classmethod
    def _contract(cls, value):
        return _normalize_word(value, CONTRACT_SYNONYMS)

    @field_validator("internet_service", mode="before")
    @classmethod
    def _internet(cls, value):
        return _normalize_word(value, INTERNET_SYNONYMS)


# OpenAI-compatible tool definition (works with vLLM and Ollama).
TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "predict_churn",
        "description": (
            "Predict the probability (0 to 1) that a telecom customer will leave the company. "
            "Call it only when all five values are known from the user's message; if any value is "
            "missing or unclear, ask the user instead of guessing."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tenure_months": {"type": "integer", "minimum": 0,
                                  "description": "Months the customer has been with the company (years x 12)."},
                "monthly_charges": {"type": "number", "minimum": 0,
                                    "description": "Monthly bill amount."},
                "support_calls": {"type": "integer", "minimum": 0,
                                  "description": "Number of calls to customer support."},
                "contract": {"type": "string", "enum": list(CONTRACTS),
                             "description": "شهري = month-to-month, سنة = one-year, سنتين = two-year."},
                "internet_service": {"type": "string", "enum": list(INTERNET_SERVICES),
                                     "description": "فايبر = fiber, DSL = dsl, بدون انترنت = none."},
            },
            "required": ["tenure_months", "monthly_charges", "support_calls", "contract", "internet_service"],
            "additionalProperties": False,
        },
    },
}


@dataclass
class ToolResult:
    """Outcome of one tool call. `result` is set on success, `error` on failure (never both)."""

    name: str
    args: dict
    result: float | None = None
    error: str | None = None  # invalid_args | churn_api_timeout | churn_api_unavailable | churn_api_bad_response
    detail: str | None = None
    missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.error is None

    def to_llm_message(self) -> str:
        """Content of the `role: tool` message sent back to the LLM."""
        if self.ok:
            return json.dumps({
                "churn_probability": self.result,
                "percent": f"{round(self.result * 100)}%",
                "risk_level": risk_level(self.result),
            })
        payload = {"error": self.error, "detail": self.detail}
        if self.missing:
            payload["missing"] = self.missing
            payload["instruction"] = "Ask the user for the missing values. Do not guess."
        elif self.error == "invalid_args":
            payload["instruction"] = "Ask the user to clarify the invalid values. Do not guess."
        else:
            payload["instruction"] = (
                "The prediction service is unavailable. Tell the user you cannot get a prediction "
                "right now. Do not invent a probability."
            )
        return json.dumps(payload, ensure_ascii=False)

    def to_contract(self) -> dict:
        """Shape of one item in the /chat `tool_calls` list."""
        data = asdict(self)
        return {k: data[k] for k in ("name", "args", "result", "error")}


def validate_args(raw: dict) -> ChurnArgs:
    return ChurnArgs.model_validate(raw)


def _invalid(raw: dict, exc: ValidationError) -> ToolResult:
    missing = [str(e["loc"][0]) for e in exc.errors() if e["type"] == "missing"]
    problems = [
        f"{e['loc'][0]}: {e['msg']}" for e in exc.errors() if e["type"] != "missing" and e["loc"]
    ]
    detail = "; ".join(problems) or None
    if missing:
        detail = "; ".join(filter(None, [f"missing: {', '.join(missing)}", detail]))
    return ToolResult(name="predict_churn", args=raw, error="invalid_args", detail=detail, missing=missing)


def predict_churn(
    raw_args: dict | str,
    *,
    base_url: str | None = None,
    timeout_s: float | None = None,
    client: httpx.Client | None = None,
) -> ToolResult:
    """Validate the arguments, call POST /predict and return a ToolResult. Never raises."""
    start = time.perf_counter()
    with trace_span("tool.predict_churn") as span:
        result = _predict(raw_args, base_url or CHURN_API_URL, timeout_s or TIMEOUT_S, client)
        span.set_attribute("tool.status", "ok" if result.ok else result.error)
        if result.ok:
            span.set_attribute("tool.result", result.result)
            span.set_attribute("tool.args", json.dumps(result.args, sort_keys=True))
        else:
            failed(span, result.error)
    metrics.record_tool_call("predict_churn", "ok" if result.ok else "error", time.perf_counter() - start)
    if result.ok:
        metrics.record_prediction(result.result, result.args)
    return result


def _predict(raw_args: dict | str, base_url: str, timeout_s: float, client: httpx.Client | None) -> ToolResult:
    if isinstance(raw_args, str):  # LLMs return tool arguments as a JSON string
        try:
            raw_args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            return ToolResult(name="predict_churn", args={}, error="invalid_args",
                              detail="arguments are not valid JSON")
    if not isinstance(raw_args, dict):
        return ToolResult(name="predict_churn", args={}, error="invalid_args",
                          detail="arguments must be a JSON object")

    try:
        args = validate_args(raw_args)
    except ValidationError as exc:
        return _invalid(raw_args, exc)

    payload = args.model_dump()
    url = base_url.rstrip("/") + "/predict"
    try:
        if client is not None:
            response = client.post(url, json=payload, timeout=timeout_s)
        else:
            with httpx.Client(timeout=timeout_s) as own_client:
                response = own_client.post(url, json=payload)
    except httpx.TimeoutException:
        return ToolResult(name="predict_churn", args=payload, error="churn_api_timeout",
                          detail=f"no answer from churn-api within {timeout_s:g}s")
    except httpx.HTTPError as exc:
        return ToolResult(name="predict_churn", args=payload, error="churn_api_unavailable",
                          detail=f"cannot reach churn-api: {type(exc).__name__}")

    from opentelemetry import trace
    trace.get_current_span().set_attribute("http.status_code", response.status_code)
    if response.status_code != 200:
        return ToolResult(name="predict_churn", args=payload, error="churn_api_unavailable",
                          detail=f"churn-api returned HTTP {response.status_code}")
    try:
        probability = float(response.json()["churn_probability"])
    except (ValueError, KeyError, TypeError):
        return ToolResult(name="predict_churn", args=payload, error="churn_api_bad_response",
                          detail="churn-api response has no valid churn_probability")
    if not 0.0 <= probability <= 1.0:
        return ToolResult(name="predict_churn", args=payload, error="churn_api_bad_response",
                          detail=f"churn_probability out of range: {probability}")
    return ToolResult(name="predict_churn", args=payload, result=probability)
