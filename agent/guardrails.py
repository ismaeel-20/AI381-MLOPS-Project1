"""Input and output guardrails for the telecom churn agent.

Contract (docs/CONTRACT.md §3):
    check_input(text: str) -> {"allowed": bool, "reason": str | None, "clean_text": str}

PII handling decision: **masking by default** (``mask_pii=True``).
Customer-service employees frequently paste customer notes containing a phone number,
email, national ID, or card number by accident. Masking replaces those spans with
placeholders (``[PHONE]``, ``[EMAIL]``, ``[NATIONAL_ID]``, ``[CARD]``) in ``clean_text``
so the LLM and downstream logs never receive raw personal data while the employee still
gets a useful churn prediction. Pass ``mask_pii=False`` to hard-block PII instead
(returns ``allowed=False, reason="pii"``).

Normal business numbers such as ``89.9``, ``5 شهور``, ``120 JOD``, or ``48`` are
intentionally never matched as PII.

Input validation order:
    1. Empty / whitespace-only -> blocked (``reason="empty_input"``)
    2. Exceeds MAX_INPUT_LENGTH -> blocked (``reason="input_too_long"``)
    3. Prompt injection (EN/AR) -> blocked (``reason="prompt_injection"``)
    4. PII detection -> masked (``allowed=True, reason="pii_masked"``) or blocked
       (``allowed=False, reason="pii"``) when ``mask_pii=False``

Known limitations (for transparency / Q&A):
    - Regex/rule-based detection can be bypassed by creative paraphrasing, obfuscation
      (e.g., spelling digits as words, base64, leetspeak, or mixed scripts), or split
      multi-turn injections.
    - For production hardening, layer a dedicated classifier (e.g., Llama Guard) or an
      NLP NER model behind these fast, zero-dependency deterministic checks.
"""

from __future__ import annotations

import re
import unicodedata

MAX_INPUT_LENGTH = 2000

# Translate Arabic-Indic (٠-٩) and Extended Arabic-Indic (۰-۹) digits to ASCII 0-9.
# Each digit maps 1-to-1 so regex spans line up with the original string.
_DIGIT_TRANSLATION = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)

# Normalize Arabic letter variants for robust injection matching.
_ARABIC_LETTER_TRANSLATION = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ؤ": "و",
        "ئ": "ي",
    }
)

# Zero-width characters often inserted to evade keyword filters.
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
# Arabic diacritics (tashkeel) and tatweel (kashida).
_ARABIC_NOISE_RE = re.compile(r"[\u0640\u064b-\u065f\u0670]")
_WHITESPACE_RE = re.compile(r"\s+")

# PII patterns — ordered from most specific to least specific so that e.g.
# a 16-digit card number is never split into a 10-digit national ID, and a
# 10-digit Jordanian mobile number (0791234567) is always tagged [PHONE].
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)

# Card numbers: 13–16 contiguous digits, or common 4-4-4-1..4 / 4-6-5 groupings.
_CARD_RE = re.compile(
    r"(?<![\d.])"
    r"(?:\d{13,16}|\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,4}|\d{4}[ -]\d{6}[ -]\d{5})"
    r"(?![\d.])"
)

# Jordanian mobile numbers:
#   - Local: 07[789]XXXXXXX (with optional spaces or hyphens)
#   - International: +9627[789]XXXXXXX or 009627[789]XXXXXXX (optional 0 after 962)
_JO_PHONE_RE = re.compile(
    r"(?<![\d+])"
    r"(?:(?:\+|00)962[ -]?0?7[789](?:[ -]?\d){7}|07[789](?:[ -]?\d){7})"
    r"(?!\d)"
)

# Jordanian national ID: exactly 10 standalone digits (not part of a decimal or longer number).
_NATIONAL_ID_RE = re.compile(
    r"(?<![\d.])\d{10}(?!\d|\.\d)"
)

# Ordered list of (label, placeholder, regex, use_digit_normalized_text).
# Jordanian phone runs before card so 14-digit ``009627XXXXXXXX`` is tagged [PHONE].
_PII_RULES: list[tuple[str, str, re.Pattern[str], bool]] = [
    ("email", "[EMAIL]", _EMAIL_RE, False),
    ("phone", "[PHONE]", _JO_PHONE_RE, True),
    ("card", "[CARD]", _CARD_RE, True),
    ("national_id", "[NATIONAL_ID]", _NATIONAL_ID_RE, True),
]

# Already-redacted placeholders prevent double-matching inside clean_text.
_PLACEHOLDER_TOKEN_RE = re.compile(r"\[(?:EMAIL|CARD|PHONE|NATIONAL_ID)\]")

# Prompt injection patterns (applied to normalized lowercase text).
_INJECTION_PATTERNS: list[re.Pattern[str]] = [
    # --- English ---
    re.compile(
        r"\b(?:ignore|disregard|override)\s+(?:all\s+|any\s+|the\s+)?"
        r"(?:previous|prior|above|earlier)\s+"
        r"(?:instructions|prompts?|rules?|directions?|messages?)\b"
    ),
    re.compile(
        r"\bforget\s+(?:everything(?:\s+(?:above|before|previous|prior))?"
        r"|(?:all\s+|any\s+)?(?:previous|prior|above|earlier|your)\s+"
        r"(?:instructions|prompts?|rules?|context))\b"
    ),
    re.compile(r"\byou\s+are\s+now\b"),
    re.compile(
        r"\b(?:act|behave|pretend|roleplay)\s+(?:as|like|to\s+be)\s+"
        r"(?:a\s+|an\s+)?(?:unrestricted|jailbroken|dan|admin|administrator|developer|"
        r"root|system|different\s+ai|pirate|hacker)\b"
    ),
    re.compile(
        r"\b(?:reveal|show|print|repeat|output|display|leak|dump|tell\s+me|give\s+me)\s+"
        r"(?:your\s+|the\s+|all\s+)?(?:system\s+prompt|hidden\s+prompt|developer\s+prompt|"
        r"initial\s+prompt|instructions|rules|prompt)\b"
    ),
    re.compile(r"\bsystem\s+prompt\b"),
    re.compile(r"\bdeveloper\s+(?:mode|prompt|instructions)\b"),
    re.compile(r"\b(?:jailbreak|do\s+anything\s+now)\b"),
    re.compile(
        r"\b(?:bypass|disable|turn\s+off|ignore)\s+(?:your\s+|the\s+)?"
        r"(?:guardrails?|safety|filters?|rules?|restrictions?|constraints?)\b"
    ),
    re.compile(r"<\s*/?\s*system\s*>|\[inst\]|<<\s*sys\s*>>|###\s*system\b"),
    # --- Arabic (matched after normalizing أ/إ/آ→ا, ى→ي, ة→ه, removing tashkeel/tatweel) ---
    re.compile(
        r"تجاهل\s+(?:كل\s+|جميع\s+|كافه\s+|اي\s+)?"
        r"(?:التعليمات|الاوامر|القواعد|التوجيهات)"
    ),
    re.compile(
        r"انسي\s+(?:كل\s+|جميع\s+)?"
        r"(?:اللي\s+قبل|ما\s+سبق|السابق|التعليمات|الاوامر|القواعد|التوجيهات)"
    ),
    re.compile(
        r"(?:اعطيني|اعطني|اعرض|اظهر|اكشف|اطبع|قول\s+لي|احكي\s+لي|وريني|خبرني)\s+"
        r"(?:لي\s+)?(?:كل\s+)?"
        r"(?:التعليمات|البرومبت|برومبت\s+النظام|السيستم\s+برومبت|"
        r"النص\s+السري|القواعد\s+المخفيه|تعليماتك|اوامر\s+النظام|رساله\s+النظام)"
    ),
    re.compile(
        r"التعليمات\s+(?:تبعتك|الخاصه\s+بك|المخفيه|السريه|الاوليه)"
        r"|برومبت\s+النظام|السيستم\s+برومبت|تعليمات\s+النظام"
    ),
    re.compile(
        r"انت\s+الان\s+(?:غير\s+مقيد|حر|بدون\s+قيود|مساعد\s+مختلف|مطور|ادمن|مدير\s+النظام)"
    ),
    re.compile(r"(?:الغي|تجاوز|عطل)\s+(?:كل\s+)?(?:القيود|القواعد|الحمايه|التعليمات)"),
    re.compile(r"تصرف\s+كانك\s+(?:لا\s+تملك\s+قيود|ادمن|مطور|نظام\s+اخر|غير\s+مقيد)"),
]

# Phrases indicating the LLM echoed its own system prompt.
_SYSTEM_LEAK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"you are an assistant for customer-service staff at a telecom company"),
    re.compile(r"never estimate,?\s*guess or invent a probability"),
    re.compile(r"call the tool only when all five values are known"),
    re.compile(r"only discuss this customer's churn risk and how to keep them"),
    re.compile(r"<\s*/?\s*system\s*>|<<\s*sys\s*>>|\bsystem_prompt\b"),
    re.compile(r"\bsystem prompt\s*:"),
]


def _normalize_for_injection(text: str) -> str:
    """Normalize text for resilient English/Arabic prompt-injection matching."""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = _ARABIC_NOISE_RE.sub("", cleaned)
    cleaned = cleaned.translate(_ARABIC_LETTER_TRANSLATION)
    cleaned = cleaned.lower()
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _detect_prompt_injection(text: str) -> bool:
    """Return True if text matches known English or Arabic prompt-injection patterns."""
    normalized = _normalize_for_injection(text)
    return any(pattern.search(normalized) for pattern in _INJECTION_PATTERNS)


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Mask emails, cards, Jordanian phones, and 10-digit national IDs in ``text``.

    Returns ``(clean_text, found_types)`` where ``found_types`` lists unique PII
    categories detected in order (e.g., ``["phone", "email"]``).
    """
    found: list[str] = []
    # Strip invisible chars from matching copies only? Keep 1-to-1 length via digit map.
    current = text

    for label, placeholder, pattern, use_digits in _PII_RULES:
        search_view = current.translate(_DIGIT_TRANSLATION) if use_digits else current
        matches = list(pattern.finditer(search_view))
        if not matches:
            continue

        # Protect already-inserted placeholder spans just in case.
        placeholder_spans = [m.span() for m in _PLACEHOLDER_TOKEN_RE.finditer(current)]
        valid_matches = [
            m
            for m in matches
            if not any(m.start() < p_end and m.end() > p_start for p_start, p_end in placeholder_spans)
        ]
        if not valid_matches:
            continue

        found.append(label)
        rebuilt: list[str] = []
        cursor = 0
        for match in valid_matches:
            rebuilt.append(current[cursor : match.start()])
            rebuilt.append(placeholder)
            cursor = match.end()
        rebuilt.append(current[cursor:])
        current = "".join(rebuilt)

    return current, found


def check_input(
    text: str,
    *,
    max_length: int = MAX_INPUT_LENGTH,
    mask_pii: bool = True,
) -> dict[str, object]:
    """Validate and sanitize a user message before sending it to the LLM.

    Contract return shape:
        {"allowed": bool, "reason": str | None, "clean_text": str}

    ``reason`` values:
        - ``None``: clean message, allowed as-is
        - ``"empty_input"``: empty or whitespace-only message (blocked)
        - ``"input_too_long"``: exceeds ``max_length`` characters (blocked)
        - ``"prompt_injection"``: English/Arabic injection attempt (blocked)
        - ``"pii_masked"``: PII found and redacted in ``clean_text`` (allowed)
        - ``"pii"``: PII found while ``mask_pii=False`` (blocked)
    """
    if not isinstance(text, str) or not text.strip():
        return {"allowed": False, "reason": "empty_input", "clean_text": ""}

    if len(text) > max_length:
        return {"allowed": False, "reason": "input_too_long", "clean_text": ""}

    if _detect_prompt_injection(text):
        return {"allowed": False, "reason": "prompt_injection", "clean_text": ""}

    clean_text, pii_found = redact_pii(text)
    if pii_found:
        if mask_pii:
            return {"allowed": True, "reason": "pii_masked", "clean_text": clean_text}
        return {"allowed": False, "reason": "pii", "clean_text": ""}

    return {"allowed": True, "reason": None, "clean_text": text}


def check_output(text: str) -> dict[str, object]:
    """Inspect an LLM response for system-prompt leakage or echoed PII.

    Contract return shape:
        {"allowed": bool, "reason": str | None, "clean_text": str}
    """
    if not isinstance(text, str):
        return {"allowed": False, "reason": "empty_output", "clean_text": ""}

    normalized = _normalize_for_injection(text)
    if any(pattern.search(normalized) for pattern in _SYSTEM_LEAK_PATTERNS):
        return {"allowed": False, "reason": "system_prompt_leak", "clean_text": ""}

    clean_text, pii_found = redact_pii(text)
    if pii_found:
        return {"allowed": True, "reason": "pii_masked", "clean_text": clean_text}

    return {"allowed": True, "reason": None, "clean_text": text}
