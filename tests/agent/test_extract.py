"""Customer values are read from the message by rules, never by the LLM."""

import json
from pathlib import Path

import pytest

from agent.extract import extract_facts

SEED = [json.loads(line) for line in
        (Path(__file__).parents[2] / "docs" / "seed_questions.jsonl").read_text(encoding="utf-8").splitlines()]
FIELDS = ("tenure_months", "monthly_charges", "support_calls", "contract", "internet_service")


@pytest.mark.parametrize("question", SEED, ids=lambda q: q["id"])
def test_seed_questions(question):
    facts = extract_facts(question["message"])
    if question["expect"] == "tool":
        assert facts == question["args"]
    elif "missing" in question:
        assert set(FIELDS) - set(facts) == set(question["missing"])
    else:  # weekly contract, satellite internet: outside the allowed values
        assert "contract" not in facts and "internet_service" not in facts


@pytest.mark.parametrize(("message", "expected"), [
    ("في زبون معنا من 8 شهور، فاتورته 65 بالشهر، نته DSL وعقده شهري، وحكى مع الدعم مرتين.",
     (8, 65.0, 2, "month-to-month", "dsl")),
    ("زبونة صارلها معنا 3 سنين، عقد سنتين، فايبر، بتدفع 95، واتصلت بالدعم مرة وحدة.",
     (36, 95.0, 1, "two-year", "fiber")),
    ("العميل مشترك منذ 14 شهرًا بعقد سنة، قيمة اشتراكه 52.5 شهريًا، بدون إنترنت، ولم يتصل بالدعم أبدًا.",
     (14, 52.5, 0, "one-year", "none")),
    ("زبون عقده شهري وفايبر وبيدفع 100 واتصل 7 مرات وصارله شهر واحد",
     (1, 100.0, 7, "month-to-month", "fiber")),
    ("زبون صارله ٥ شهور، بيدفع ٨٩٫٩، عقده شهري، نته فايبر، واتصل بالدعم ٣ مرات",
     (5, 89.9, 3, "month-to-month", "fiber")),
    ("زبون صارله سنتين ونص، عقده سنوي، بيدفع 40 دينار، نته ألياف، اتصل خمس مرات",
     (30, 40.0, 5, "one-year", "fiber")),
    ("Fiber customer, 24 months, paying 75, one-year contract, 4 support calls.",
     (24, 75.0, 4, "one-year", "fiber")),
    ("New subscriber for 3 months, month-to-month, no internet service, pays 25, zero support calls",
     (3, 25.0, 0, "month-to-month", "none")),
    ("Two and a half years with us, monthly contract, no internet, bill is $30, never called support",
     (30, 30.0, 0, "month-to-month", "none")),
])
def test_other_phrasings(message, expected):
    assert extract_facts(message) == dict(zip(FIELDS, expected, strict=True))


@pytest.mark.parametrize(("message", "absent"), [
    ("زبون عقد سنتين، بيدفع 30", "tenure_months"),  # contract length is not tenure
    ("زبون اتصل 3 مرات خلال آخر 2 شهر", "tenure_months"),  # time window
    ("called 3 times in the last 2 months", "tenure_months"),
    ("انقطع النت 3 مرات عند الزبون", "support_calls"),  # outages, not calls
    ("بيدفع 60 شهري ونته فايبر", "contract"),  # monthly bill, not contract
    ("كان على DSL وصار فايبر", "internet_service"),  # two answers: ask
    ("صارله 5 شهور، لا صارله 7 شهور", "tenure_months"),
    ("ما اتصل بالدعم إلا مرتين", "support_calls"),
    ("the customer is not on fiber", "internet_service"),
    ("tenure is -5 months", "tenure_months"),
])
def test_unclear_values_are_left_out(message, absent):
    assert absent not in extract_facts(message)
