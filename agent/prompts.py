"""System prompt and fixed replies. The tool definition lives next to its validation in tools.py."""

import json
import re

from agent.tools import TOOL_SCHEMA, risk_level

TOOLS = [TOOL_SCHEMA]

# Written in English because small models (1-2B) follow English instructions more reliably;
# the reply language is set by the user's message.
SYSTEM_PROMPT = """You are an assistant for customer-service staff at a telecom company in Jordan.
A staff member describes a customer, in Arabic or English, and asks whether the customer may leave (churn).

Rules:
1. Reply in the same language as the staff member's message. If the message is in Arabic, reply in Arabic.
2. To give any churn risk, you MUST call the predict_churn tool. Never estimate, guess or invent a probability.
3. Call the tool only when all five values are known: tenure in months, monthly charges, number of support
   calls, contract type and internet service. Convert years to months (2 years = 24 months).
   Contract: شهري = month-to-month, سنة = one-year, سنتين = two-year.
   Internet: فايبر = fiber, DSL = dsl, بدون انترنت = none.
4. If any value is missing or unclear, do not call the tool. Ask the staff member for the missing values.
5. If the tool returns an error, tell the staff member you cannot get a prediction right now. Do not give a number.
6. After a successful tool call, the staff member already sees the probability and the risk level. Write ONLY one
   retention suggestion for this customer, in 1 or 2 short, simple sentences (for example: offer a longer contract
   with a discount, solve repeated support issues, review the bill). Do not repeat or judge the probability.
7. Only discuss this customer's churn risk and how to keep them. Politely decline other topics."""


def facts_note(facts: dict) -> str:
    """Tell the LLM which customer values the message contains, so it calls the tool or asks."""
    missing = missing_fields(facts)
    found = f"Values found in the message: {json.dumps(facts)}."
    if missing:
        return f"{found}\nMissing or unclear: {', '.join(missing)}. Do not call the tool. Ask for these values only."
    return f"{found}\nAll five values are known. Call predict_churn now with exactly these values."


FIELD_NAMES = {
    "ar": {
        "tenure_months": "كم شهر صارله معنا",
        "monthly_charges": "كم بيدفع بالشهر",
        "support_calls": "كم مرة اتصل بالدعم",
        "contract": "نوع العقد (شهري، سنة، أو سنتين)",
        "internet_service": "نوع النت (فايبر، DSL، أو بدون)",
    },
    "en": {
        "tenure_months": "how many months they have been with us",
        "monthly_charges": "how much they pay per month",
        "support_calls": "how many times they called support",
        "contract": "the contract type (month-to-month, one-year or two-year)",
        "internet_service": "the internet service (fiber, DSL or none)",
    },
}


def missing_fields(facts: dict) -> list[str]:
    return [name for name in TOOL_SCHEMA["function"]["parameters"]["required"] if name not in facts]


def ask_for(missing: list[str], user_text: str) -> str:
    """Ask for exactly the missing values, in the user's language."""
    if is_arabic(user_text):
        return "عشان أعطيك توقع، بحتاج أعرف عن الزبون: " + "، ".join(FIELD_NAMES["ar"][m] for m in missing) + "."
    return "To give you a prediction, I still need: " + "; ".join(FIELD_NAMES["en"][m] for m in missing) + "."


_CUSTOMER = re.compile(r"زبون|عميل|مشترك|customer|client|subscriber", re.IGNORECASE)


def mentions_customer(text: str) -> bool:
    return bool(_CUSTOMER.search(text))


SUGGESTIONS = {
    "support": {
        "ar": "اتصل فيه وتأكد إن مشكلته مع الدعم انحلت نهائيًا.",
        "en": "Call them and make sure their support issue is fully solved.",
    },
    "contract": {
        "ar": "اعرض عليه عقد أطول مع خصم.",
        "en": "Offer a longer contract with a discount.",
    },
    "bill": {
        "ar": "راجع معه الفاتورة وتأكد إن الباقة مناسبة لاستخدامه.",
        "en": "Review the bill with them and check that the plan fits their usage.",
    },
}


def fallback_suggestion(facts: dict, user_text: str) -> str:
    """Used when the LLM's suggestion was empty or had to be dropped."""
    if facts["support_calls"] >= 3:
        key = "support"
    elif facts["contract"] == "month-to-month":
        key = "contract"
    else:
        key = "bill"
    return SUGGESTIONS[key]["ar" if is_arabic(user_text) else "en"]


RISK_NAMES = {"ar": {"high": "عالي", "medium": "متوسط", "low": "منخفض"},
              "en": {"high": "high", "medium": "medium", "low": "low"}}


def prediction_line(probability: float, user_text: str) -> str:
    """The number and risk level come from code, so the LLM cannot misstate them."""
    lang = "ar" if is_arabic(user_text) else "en"
    level = RISK_NAMES[lang][risk_level(probability)]
    return FIXED_REPLIES["probability_line"][lang].format(pct=round(probability * 100), level=level)


def is_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def same_language(answer: str, user_text: str) -> bool:
    """Qwen sometimes switches to Chinese, or answers Arabic in English."""
    has_cjk = any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in answer)
    return not has_cjk and is_arabic(answer) == is_arabic(user_text)


def reply(key: str, user_text: str) -> str:
    """Fixed replies the agent uses without the LLM, in the user's language."""
    lang = "ar" if is_arabic(user_text) else "en"
    return FIXED_REPLIES[key][lang]


FIXED_REPLIES = {
    "blocked": {
        "ar": "عذرًا، ما بقدر أتعامل مع هاي الرسالة. رجاءً احذف أي معلومات شخصية وجرّب مرة ثانية.",
        "en": "Sorry, I can't process this message. Please remove any personal data and try again.",
    },
    "llm_unavailable": {
        "ar": "عذرًا، المساعد مش متاح هلأ. جرّب بعد شوي.",
        "en": "Sorry, the assistant is unavailable right now. Please try again shortly.",
    },
    "no_prediction": {
        "ar": "ما قدرت أحصل على توقع من نموذج الـ churn، فما رح أعطي نسبة. "
              "تأكد من معلومات الزبون (المدة بالشهور، المبلغ الشهري، عدد اتصالات الدعم، نوع العقد، نوع النت) "
              "أو جرّب بعد شوي.",
        "en": "I could not get a prediction from the churn model, so I won't give a probability. "
              "Check the customer details (tenure in months, monthly charges, support calls, contract, "
              "internet service) or try again shortly.",
    },
    "probability_line": {
        "ar": "نسبة خطر ترك الشركة: {pct}% (خطر {level}).",
        "en": "Churn risk: {pct}% ({level} risk).",
    },
}
