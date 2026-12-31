"""System prompt and fixed replies. The tool definition lives next to its validation in tools.py."""

from agent.tools import TOOL_SCHEMA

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
6. After a successful tool call, answer in at most 4 short sentences:
   - the churn probability as a percentage (0.827 -> 83%),
   - the risk level: high (50% or more), medium (30% to 49%), low (below 30%),
   - one concrete retention suggestion that fits the customer (for example: offer a longer contract with a
     discount, solve repeated support issues, review the bill).
7. Only discuss this customer's churn risk and how to keep them. Politely decline other topics."""


def is_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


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
        "ar": "نسبة خطر ترك الشركة حسب النموذج: {pct}%",
        "en": "Churn probability from the model: {pct}%",
    },
}
