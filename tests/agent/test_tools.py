"""predict_churn: argument validation, Arabic/English mapping, and churn-api failures (mocked)."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import tools
from agent.tools import TOOL_SCHEMA, predict_churn

VALID = {
    "tenure_months": 5,
    "monthly_charges": 89.9,
    "support_calls": 3,
    "contract": "month-to-month",
    "internet_service": "fiber",
}


def mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def ok_handler(probability=0.827, calls=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(json.loads(request.content))
        return httpx.Response(200, json={"churn_probability": probability})

    return handler


def never_called(request: httpx.Request) -> httpx.Response:
    raise AssertionError("churn-api must not be called with invalid arguments")


# --- success ---------------------------------------------------------------


def test_valid_args_return_probability_and_send_clean_payload():
    calls = []
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(ok_handler(calls=calls)))
    assert result.ok
    assert result.result == 0.827
    assert calls == [VALID]


def test_args_as_json_string_from_llm():
    result = predict_churn(json.dumps(VALID), base_url="http://churn-api", client=mock_client(ok_handler()))
    assert result.ok and result.result == 0.827


def test_real_part1_model_end_to_end():
    """Same numbers as sample_request.json, through the real Part 1 app: 0.827."""
    from src.app.main import app as churn_app

    result = predict_churn(VALID, base_url="http://testserver", client=TestClient(churn_app))
    assert result.ok
    assert result.result == pytest.approx(0.827, abs=0.001)


# --- Arabic / English mapping ------------------------------------------------


@pytest.mark.parametrize(
    ("contract", "expected"),
    [
        ("شهري", "month-to-month"),
        ("عقد شهري", "month-to-month"),
        ("Monthly", "month-to-month"),
        ("Month To Month", "month-to-month"),
        ("month_to_month", "month-to-month"),
        ("سنة", "one-year"),
        ("annual", "one-year"),
        ("سنتين", "two-year"),
        ("2 years", "two-year"),
    ],
)
def test_contract_mapping(contract, expected):
    assert tools.validate_args({**VALID, "contract": contract}).contract == expected


@pytest.mark.parametrize(
    ("internet", "expected"),
    [
        ("فايبر", "fiber"),
        ("الفايبر", "fiber"),
        ("Fibre", "fiber"),
        ("ألياف ضوئية", "fiber"),
        ("ADSL", "dsl"),
        ("بدون انترنت", "none"),
        ("no internet", "none"),
    ],
)
def test_internet_mapping(internet, expected):
    assert tools.validate_args({**VALID, "internet_service": internet}).internet_service == expected


def test_arabic_digits_and_numeric_strings():
    args = tools.validate_args({**VALID, "tenure_months": "٥", "monthly_charges": "٨٩٫٩", "support_calls": " 3 "})
    assert (args.tenure_months, args.monthly_charges, args.support_calls) == (5, 89.9, 3)


# --- invalid arguments: never call churn-api --------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"contract": "weekly"},
        {"contract": "أسبوعي"},
        {"internet_service": "satellite"},
        {"tenure_months": -1},
        {"monthly_charges": -5},
        {"support_calls": 2.5},
        {"tenure_months": "five"},
        {"contract": 1},
    ],
)
def test_invalid_values_are_rejected_before_calling_api(bad):
    result = predict_churn({**VALID, **bad}, base_url="http://churn-api", client=mock_client(never_called))
    assert result.error == "invalid_args"
    assert result.result is None
    assert "Do not guess" in result.to_llm_message()


def test_missing_values_are_listed_so_the_agent_asks():
    partial = {"contract": "شهري", "internet_service": "فايبر"}
    result = predict_churn(partial, base_url="http://churn-api", client=mock_client(never_called))
    assert result.error == "invalid_args"
    assert set(result.missing) == {"tenure_months", "monthly_charges", "support_calls"}
    message = json.loads(result.to_llm_message())
    assert message["missing"] == result.missing
    assert "Ask the user" in message["instruction"]


def test_extra_field_is_rejected():
    result = predict_churn({**VALID, "age": 30}, base_url="http://churn-api", client=mock_client(never_called))
    assert result.error == "invalid_args"


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", ""])
def test_bad_json_arguments(raw):
    result = predict_churn(raw, base_url="http://churn-api", client=mock_client(never_called))
    assert result.error == "invalid_args"


# --- churn-api failures (the demo outage) ----------------------------------


def raising(exc):
    def handler(request):
        raise exc

    return handler


def test_churn_api_down():
    handler = raising(httpx.ConnectError("connection refused"))
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(handler))
    assert result.error == "churn_api_unavailable"
    assert result.result is None
    assert "Do not invent a probability" in result.to_llm_message()


def test_churn_api_timeout():
    handler = raising(httpx.ReadTimeout("timed out"))
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(handler))
    assert result.error == "churn_api_timeout"


def test_real_connection_refused_without_mock():
    # Port 9 on localhost is closed: a real network error, no mock.
    result = predict_churn(VALID, base_url="http://127.0.0.1:9", timeout_s=1)
    assert result.error in {"churn_api_unavailable", "churn_api_timeout"}


@pytest.mark.parametrize("status", [500, 503, 422])
def test_churn_api_error_status(status):
    handler = lambda request: httpx.Response(status, json={"detail": "boom"})
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(handler))
    assert result.error == "churn_api_unavailable"


@pytest.mark.parametrize("body", [{"wrong": 1}, {"churn_probability": "abc"}, {"churn_probability": 1.7}])
def test_churn_api_bad_response(body):
    handler = lambda request: httpx.Response(200, json=body)
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(handler))
    assert result.error == "churn_api_bad_response"


# --- contract shape ---------------------------------------------------------


def test_contract_item_shape():
    result = predict_churn(VALID, base_url="http://churn-api", client=mock_client(ok_handler()))
    assert result.to_contract() == {"name": "predict_churn", "args": VALID, "result": 0.827, "error": None}


@pytest.mark.parametrize(("probability", "level"), [
    (0.0, "low"), (0.299, "low"), (0.30, "medium"), (0.499, "medium"), (0.50, "high"), (1.0, "high"),
])
def test_risk_level(probability, level):
    assert tools.risk_level(probability) == level


def test_schema_enums_match_validation():
    props = TOOL_SCHEMA["function"]["parameters"]["properties"]
    assert tuple(props["contract"]["enum"]) == tools.CONTRACTS
    assert tuple(props["internet_service"]["enum"]) == tools.INTERNET_SERVICES
    assert set(TOOL_SCHEMA["function"]["parameters"]["required"]) == set(VALID)
