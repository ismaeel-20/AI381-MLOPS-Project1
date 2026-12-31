"""Read the customer's values from the staff member's message with fixed rules (Arabic and English).

Small CPU models copy these values wrongly without any error ("5 شهور" became 60 months), which gives a
real-looking probability for the wrong customer. So the numbers sent to churn-api come from here, never
from the LLM. A value that is absent or ambiguous is left out, and the agent asks for it.
"""

import re

_CHARS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫أإآىة", "0123456789." + "ا" * 3 + "يه")
_DIACRITICS = re.compile(r"[\u064b-\u065f\u0670\u0640]")

_WORDS = {
    "واحد": 1, "وحده": 1, "واحده": 1, "ثلاث": 3, "تلات": 3, "ثلاثه": 3, "تلاته": 3, "اربع": 4, "اربعه": 4,
    "خمس": 5, "خمسه": 5, "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثماني": 8, "تمن": 8, "ثمانيه": 8,
    "تسع": 9, "تسعه": 9, "عشر": 10, "عشره": 10,
    "صفر": 0, "zero": 0,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12,
}
_N = r"(?<![\w.\-])(\d+(?:\.\d+)?|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
_MONTH_AR = r"(?:شهور|اشهر|شهرا|شهر)\b"
_YEAR_AR = r"(?:سنين|سنوات|سنه|اعوام|عام)\b"
# A time window ("called 3 times in the last 2 months") is not the customer's tenure.
_WINDOW = re.compile(r"(?:خلال|اخر|كل|بكل|قبل|last|past|every|within|next|previous)\s+(?:the\s+)?$")

_CONTRACTS = [
    ("month-to-month", (r"عقد\w{0,3}\s+(?:شهري|شهر بشهر)\b|month[- ]to[- ]month(?: contract)?"
                       r"|monthly (?:contract|plan)|contract(?: is|:)? monthly")),
    ("one-year", (r"عقد\w{0,3}\s+(?:لمده\s+)?(?:سنه(?: وحده| واحده)?|سنوي)\b(?! ونص)"
                 r"|(?:one|1|a)[- ]year contract|(?:annual|yearly) contract|contract(?: is|:)? (?:one|1)[- ]year")),
    ("two-year", (r"عقد\w{0,3}\s+(?:لمده\s+)?(?:سنتين|سنتان)\b"
                 r"|(?:two|2)[- ]years? contract|contract(?: is|:)? (?:two|2)[- ]years?")),
]
_NOT = r"(?<!مش )(?<!مو )(?<!ليس )(?<!not )(?<!not on )"
_INTERNET = [
    ("none", (r"(?:بدون|بلا|من غير|ما عنده|ما عندها|ما في)\s+(?:اي\s+)?(?:انترنت|نت)\b"
             r"|\b(?:no|without) internet\b")),
    ("fiber", _NOT + r"(?:فايبر|الياف|\bfib(?:er|re)\b)"),
    ("dsl", _NOT + r"\b[av]?dsl\b"),
]
_CALL_VERB = r"(?:اتصل|تتصل|يتصل|حكي|حكت|تواصل|كلم)\w*"


def normalize(text: str) -> str:
    text = _DIACRITICS.sub("", text).translate(_CHARS).lower()
    return " ".join(text.split())


def _num(token: str) -> float:
    return float(_WORDS[token]) if token in _WORDS else float(token)


def _only(values: set):
    """The value if the message gives exactly one; None when it is absent or contradictory."""
    return next(iter(values)) if len(values) == 1 else None


def _tenure(text: str) -> int | None:
    found = set()

    def add(match: re.Match, months: float) -> None:
        if not _WINDOW.search(text[: match.start()]) and months == int(months):
            found.add(int(months))

    # Years, optionally followed by "and a half" or some months. Matched text is blanked before months are read.
    extra = rf"(?P<half>\s*ونص|\s*ونصف| and a half)?(?:\s*(?:و|and )\s*(?P<m>\d+)\s*(?:{_MONTH_AR}|months?\b)|(?P<two>\s*وشهرين))?"

    def years(match: re.Match, count: float) -> str:
        add(match, count * 12 + (6 if match["half"] else 0) + int(match["m"] or 0) + (2 if match["two"] else 0))
        return " " * len(match.group())

    text = re.sub(_N + r"\s+and a half years?\b", lambda m: (add(m, _num(m[1]) * 12 + 6), " " * len(m[0]))[1], text)
    text = re.sub(_N + rf"\s*(?:{_YEAR_AR}|years?\b){extra}", lambda m: years(m, _num(m[1])), text)
    text = re.sub(rf"\b(?:سنتين|سنتان|عامين){extra}", lambda m: years(m, 2), text)
    cue = r"(?:صار\w*|من|منذ|معنا|اله|الها)\s+(?:معنا\s+)?"
    text = re.sub(cue + rf"(?:سنه|عام)(?: وحده| واحده| واحد)?\b{extra}", lambda m: years(m, 1), text)
    text = re.sub(rf"\b(?:for|been)\s+(?:a|one) year\b{extra}", lambda m: years(m, 1), text)

    for m in re.finditer(_N + rf"\s*(?:{_MONTH_AR}|months?\b)", text):
        add(m, _num(m[1]))
    for m in re.finditer(r"\bشهرين\b", text):
        add(m, 2)
    for m in re.finditer(cue + r"شهر\b|\bشهر واحد\b", text):
        add(m, 1)
    return _only(found)


def _charges(text: str) -> float | None:
    unit = rf"(?!\d|\.\d|\s*(?:{_MONTH_AR}|{_YEAR_AR}|مر|months?\b|years?\b|times\b|calls?\b|support\b))"
    number = r"(?<![\d.\-])(\d+(?:\.\d+)?)" + unit
    patterns = [
        r"(?:[بيت]\w?دفع|دفع|فاتور\w*|اشتراك\w*|قسط\w*)[^\d،,.]{0,20}" + number,
        r"\b(?:pay(?:s|ing)?|bill(?:ed)?|charges?|charged)\b[^\d,.]{0,20}" + number,
        r"\$\s*" + number,
        r"(?<![\d.\-])(\d+(?:\.\d+)?)\s*(?:دينار|ليره|jd|jod|\$|dollars?|بالشهر|شهريا|(?:a|per|/)\s*month)",
    ]
    return _only({float(m[1]) for p in patterns for m in re.finditer(p, text)})


def _calls(text: str) -> int | None:
    found = set()
    if re.search(rf"\bو?(?:ما|لم)\s+{_CALL_VERB}|\b(?:never|hasn't|has not|didn't|did not)\s+(?:\w+\s+)?call"
                 r"|\bno (?:support )?calls?\b", text):
        found.add(0)  # "ما اتصل إلا مرتين" also finds 2, so it stays unclear
    after_verb = rf"{_CALL_VERB}[^\d،,.]{{0,25}}?"
    for m in re.finditer(after_verb + _N + r"\s*(?:مرات|مره)\b", text):
        found.add(_num(m[1]))
    for m in re.finditer(_N + r"\s*(?:اتصالات|اتصال|مكالمات|مكالمه)\b|" + _N + r"\s+(?:support\s+)?calls?\b", text):
        found.add(_num(m[1] or m[2]))
    for m in re.finditer(r"\bcall(?:s|ed)\b[^\d,.]{0,25}?" + _N + r"\s+times?\b", text):
        found.add(_num(m[1]))
    if re.search(after_verb + r"\bمرتين\b|\bcalled\b[^,.]{0,20}\btwice\b", text):
        found.add(2)
    if not found and re.search(after_verb + r"\bمره\b|\bcalled\b[^,.]{0,20}\bonce\b", text):
        found.add(1)
    value = _only(found)
    return int(value) if value is not None and value == int(value) else None


def extract_facts(message: str) -> dict:
    """Only the predict_churn arguments that the message states clearly."""
    text = normalize(message)
    contracts = {name for name, pattern in _CONTRACTS if re.search(pattern, text)}
    internet = {name for name, pattern in _INTERNET if re.search(pattern, text)}
    # Remove the contract phrase so "عقد سنتين" is not read as two years of tenure.
    rest = re.sub("|".join(pattern for _, pattern in _CONTRACTS), " ; ", text)
    facts = {
        "tenure_months": _tenure(rest),
        "monthly_charges": _charges(rest),
        "support_calls": _calls(rest),
        "contract": _only(contracts),
        "internet_service": _only(internet),
    }
    return {name: value for name, value in facts.items() if value is not None}
