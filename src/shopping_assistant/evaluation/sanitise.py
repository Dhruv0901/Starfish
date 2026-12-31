"""Local redaction for text a shopper agreed to share. Bounded regular expressions, no network and no model.

It lowers the risk and does not remove it: what is left is still treated as sensitive, kept briefly and shown only to
authorised reviewers. When a text looks personal in a way that redaction cannot fix, the whole snapshot is dropped."""

import re
import time
import unicodedata

VERSION = "sanitiser-v1"
BUDGET_SECONDS = 0.05
MOST_REDACTIONS = 6  # a text with more than this is mostly personal details

_STREET = (r"street|st|road|rd|avenue|ave|drive|dr|crescent|cres|court|ct|lane|ln|parade|pde|highway|hwy|terrace|tce|"
           r"boulevard|blvd|close|grove|esplanade")
_PACK = r"g|kg|ml|l|x|packs?|pk|litres?|cans?|tins?|bottles?|boxe?s?"  # "24 cans Dr Pepper" is not a street
_I = re.IGNORECASE
# In this order: a wider pattern later never sees what an earlier one has taken.
_RULES = [(kind, re.compile(pattern, flags)) for kind, pattern, flags in (
    ("email", r"[^\s@,;<>()]{1,64}\s?@\s?[^\s@,;<>()]{1,190}\.[^\W\d_]{2,24}", _I),
    ("link", r"(?:https?://|www\.)\S{1,500}", _I),
    ("secret", r"\b(?:pass(?:word|code|phrase)?|pwd|pin|otp|secret|token|api[ _-]?key|(?:tester|access|login|security|cvv)"
               r"[ _-]?code|cvv)\b\s*(?:is|=|:|-)?\s*(?=\S*[\d_!@#$%^&*])\S{3,200}", _I),
    ("secret", r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA|eyJ)[-_A-Za-z0-9]{12,500}(?:\.[-_A-Za-z0-9]{1,500}){0,2}", 0),
    ("secret", r"\b(?=[A-Za-z_-]{0,40}\d)(?=[\d_-]{0,40}[A-Za-z])[A-Za-z0-9_-]{20,500}", 0),
    ("ip_address", r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])|\b(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}\b", _I),
    ("date", r"\b(?:dob|born(?: on)?|birth(?:day|date)?|date of birth)\b\W{0,3}[\w/. -]{4,20}\d", _I),
    # Cards, phones, Medicare, tax and account numbers: eight or more digits, whatever separates them. Packs never are.
    ("number", r"(?<![\w.])\+?\(?\d(?:[\s().-]{0,2}\d){7,18}(?!\w)", 0),
    ("identifier", r"\b(?:medicare|tfn|abn|passport|licen[cs]e|account|bsb|member(?:ship)?|flybuys|order)\b"
                   r"\s*(?:number|no\.?|num|#|id)?\s*(?:is|:)?\s*(?=[A-Z]{0,3}\d)[A-Z0-9][A-Z0-9 -]{3,24}", _I),
    ("address", rf"\b(?:unit\s+|apt\s+|flat\s+)?\d{{1,5}}[a-z]?(?:\s?/\s?\d{{1,5}})?,?\s+(?!(?:{_PACK})\b)(?:[^\W\d_][\w'’-]{{1,24}}\s+){{1,3}}"
                rf"(?<!rocky )(?:{_STREET})\b\.?(?!\s*(?:pepper|oetker|dalfour|agnes|ives|to)\b)", _I),
    ("address", r"\b(?:p\.?\s?o\.?\s?box|gpo box)\s*\d{1,6}\b", _I),
    ("address", r"\b(?:nsw|vic|qld|tas|act|nt|wa|sa)\s*,?\s*\d{4}\b", _I),
    ("name", r"\b(?:my name is|my name's|i am called|call me|mera naam|deliver to|regards,)\s+[^\W\d_][\w'’-]{0,30}"
             r"(?:\s+[A-Z][\w'’-]{0,30})?", _I),
    ("name", r"मेरा नाम\s+\S{1,40}(?:\s+\S{1,40})?", 0),
)]

# A health disclosure identifies a person even with every name removed, so there is nothing to redact it to.
# A need ("gluten free", "no added sugar", "lactose free") is an ordinary product fact and stays.
_HEALTH = re.compile(
    r"\b(?:diabet\w*|c(?:o)?eliac\w*|cancer|chemo\w*|hiv|aids|epilep\w*|asthma\w*|anaphyla\w*|allerg\w*|intoleran\w*|"
    r"pregnan\w*|breast ?feeding|miscarr\w*|depress(?:ed|ion)|anxiety|bipolar|adhd|autis\w*|dementia|alzheimer\w*|"
    r"kidney (?:disease|failure)|dialysis|crohn\w*|colitis|ibs|gout|cholesterol|blood pressure|hypertension|"
    r"heart (?:disease|attack|condition)|stroke|medication|medicine|prescri\w*|diagnos\w*|disabilit\w*|eating disorder|"
    r"anorexi\w*|bulimi\w*|bimari|beemari|garbhvati|sugar patient)\b"
    r"|मधुमेह|डायबिटीज|बीमारी|एलर्जी|गर्भवती|कैंसर|दवा|糖尿病|过敏|過敏|怀孕|diab[eé]tic|embarazad|al[eé]rgic", _I)
_PERSON = re.compile(r"\b(?:i|i'm|my|me|we|our|he|she|his|her|son|daughter|child|kid|husband|wife|mum|dad|mother|father|"
                     r"partner|shopper|patient|someone|person|you|your)\b", _I)


class Suppressed(Exception):
    """The snapshot must not be kept. The reason is not recorded in detail, because it would itself be a disclosure."""


def _plain(text: str) -> tuple[str, list[int] | None]:
    """What the rules read: digits of any script and full-width letters as ASCII, invisible characters gone.
    The list maps each character back to the original. None means they are the same."""
    if text.isascii():
        return text, None
    out, where = [], []
    for i, c in enumerate(text):
        if unicodedata.category(c) == "Cf":  # zero-width and direction marks can split a number in two
            continue
        digit = unicodedata.decimal(c, None)
        plain = str(digit) if digit is not None else unicodedata.normalize("NFKC", c)
        out.append(plain if len(plain) == 1 else c)
        where.append(i)
    return "".join(out), where


def redact(text: str, counts: dict) -> str:
    """The text with each likely personal detail replaced by [kind]. Everything else keeps its own wording."""
    if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in text):
        raise Suppressed  # hidden control characters: not something typed on a phone
    plain, where = _plain(text)
    spans = []
    for kind, rule in _RULES:
        for m in rule.finditer(plain):
            if all(m.end() <= a or m.start() >= b for a, b, _ in spans):
                spans.append((m.start(), m.end(), kind))
    for start, end, kind in sorted(spans, reverse=True):
        counts[kind] = counts.get(kind, 0) + 1
        a, b = (start, end) if where is None else (where[start], where[end - 1] + 1)
        text = f"{text[:a]}[{kind}]{text[b:]}"
    return text


def sanitise(request: dict, data: dict) -> dict:
    """The text fields of a snapshot, all redacted. Raises Suppressed, or TimeoutError when it takes too long."""
    deadline = time.perf_counter() + BUDGET_SECONDS
    counts: dict[str, int] = {}

    def clean(text):
        if time.perf_counter() > deadline:
            raise TimeoutError
        return redact(text, counts)

    if _HEALTH.search(_plain(request["prompt"])[0]):
        raise Suppressed
    answer = [data["interpreted_description"], *data["assumptions"], data["shortfall_reason"] or "",
              *(p[k] for p in data["products"] for k in ("name", "description", "reason"))]
    for text in answer:  # product copy may name a condition. A sentence about a person may not
        plain = _plain(text)[0]
        if _HEALTH.search(plain) and _PERSON.search(plain):
            raise Suppressed
    out = {
        "prompt": clean(request["prompt"]), "top_n": request["top_n"],
        "interpreted_description": clean(data["interpreted_description"]),
        "assumptions": [clean(a) for a in data["assumptions"]],
        "products": [{"rank": p["rank"], **{k: clean(p[k]) for k in ("name", "description", "reason")}}
                     for p in data["products"]],
        "shortfall_reason": clean(data["shortfall_reason"]) if data["shortfall_reason"] else None,
        "sanitiser_version": VERSION}
    if sum(counts.values()) > MOST_REDACTIONS:
        raise Suppressed
    return out | {"redactions": counts}
