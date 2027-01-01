"""Local redaction for text a shopper agreed to share. Bounded regular expressions, no network and no model.

It lowers the risk and does not remove it: what is left is still treated as sensitive, kept briefly and shown only to
authorised reviewers. When a text looks personal in a way that redaction cannot fix, the whole snapshot is dropped."""

import re
import time
import unicodedata

VERSION = "sanitiser-v3"  # v2 could keep the second line of a quoted credential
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
    ("secret", r"\b(?:pass|pin|secret|token)\b\s*(?:is|=|:|-)?\s*(?!\d{1,4}(?:\.\d{1,3})?\s?(?:g|kg|ml|l|cm|mm)\b)"
               r"(?=\S*[\d_!@#$%^&*])\S{3,200}", _I),  # clearer labels are read by _credentials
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

# What introduces a credential. "Pass", "pin", "secret" and "token" are also ordinary words, so they need more than a name.
_J = r"[\s_\u2010-]{0,2}"
_LABEL = re.compile(
    rf"(?<![^\W_])(?:(?P<clear>pass{_J}(?:word|phrase|code)s?|passwd|pwd|otp|cvv|api{_J}(?:key|token|secret)s?|"
    rf"(?:tester|access|login|security|verification){_J}(?:code|key|token)s?|(?:auth|bearer|refresh|session){_J}(?:token|key)s?|"
    rf"(?:secret|private){_J}keys?|client{_J}secret)|(?P<mine>(?:my|our|mera|meri)\s+)?"
    r"(?<!rolling )(?<!safety )(?<!bobby )(?P<word>pass|pin|secret|token))(?![^\W_])"
    r"(?![\s-]?(?:protected|(?:note|log)?books?|journals?|diary|diaries|organi[sz]ers?|keepers?)\b)", _I)
_MEANS = re.compile(  # "for the shop is", "is", ":", " = ", "->" or nothing
    r"(?:\s+(?:for|to|on|at|of)(?:\s+[^\s:=]{1,30}){1,4}?(?=\s*[:=]|\s+(?:is|was)\b))?(?:[\"'”’](?=\s*[:=]))?"
    r"\s*(?:[’']s\b|(?:is|was|are|equals)\b)?\s*[:=~>\u2010-\u2015-]{0,3}\s*", _I)
# A leading quote commits us to a complete, single-line quoted value. Otherwise
# the bare-word rule could accept just the first line and leave the rest visible.
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’", "`": "`"}
_QUOTED_VALUE = re.compile(
    "(?:" + "|".join(rf"{left}[^{right}\r\n\u2028\u2029]{{1,200}}{right}" for left, right in _QUOTES.items())
    + r")(?=$|[\s.,;:!?)\]}])")
_BARE = r"[^\s\"'`´′″‘’‚‛“”„‟«»‹›「」『』〝〞〟]{1,200}"  # a quote mark of any other kind, or behind a bracket, may also open a longer value
_BARE_VALUE = re.compile(rf"{_BARE}(?=[^\S\n]*(?:\n|$))|{_BARE}[.;](?=\s+[^\sa-z])")
_ALREADY_SAID = re.compile(r"(?:\b(?:is|as)|=)\s+(?:[^\W\d_]{1,20}\s+){0,2}$", _I)  # "sunflower is my password"


class Suppressed(Exception):
    """The snapshot must not be kept. The reason is not recorded in detail, because it would itself be a disclosure."""


def _credentials(plain: str) -> list[tuple[int, int, str]]:
    """(start, end, value) of each declared credential. Raises Suppressed when it is unclear where one begins or ends."""
    found, at = [], 0
    while label := _LABEL.search(plain, at):
        means = _MEANS.match(plain, label.end())
        at, said = label.end(), means[0].strip()
        if label["word"] and not (said if label["mine"] else set(":=") & set(said)):
            continue
        start = means.end()
        pattern = _QUOTED_VALUE if plain[start:start + 1] in _QUOTES else _BARE_VALUE
        value = pattern.match(plain, start)
        if (not value or not (said or re.search(r"[\d_!@#$%^&*]", value[0]))
                or _ALREADY_SAID.search(plain[max(0, label.start() - 60):label.start()])):
            raise Suppressed
        found.append((max(label.start("clear"), label.start("word")), value.end(), value[0]))
        at = value.end()
    return found


def _flat(text: str) -> str:
    return re.sub(r"[\W_]+", "", _plain(text)[0].casefold())


def _repeats(text: str, secrets: list[str]) -> bool:
    """Whether a removed value, or a longer word of it, is still there without its label. Spacing and case do not matter."""
    flat = _flat(text)
    return any(part in flat for s in secrets for part in map(_flat, [s, *re.findall(r"\w{4,}", s)]) if part)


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


def redact(text: str, counts: dict, secrets: list | None = None) -> str:
    """The text with each likely personal detail replaced by [kind]. Everything else keeps its own wording.
    `secrets` collects the credentials it removed, so that the caller can look for them elsewhere in the same search."""
    if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in text):
        raise Suppressed  # hidden control characters: not something typed on a phone
    plain, where = _plain(text)
    declared = _credentials(plain)
    spans, removed = [(a, b, "secret") for a, b, _ in declared], [value for _, _, value in declared]
    for kind, rule in _RULES:
        for m in rule.finditer(plain):
            if all(m.end() <= a or m.start() >= b for a, b, _ in spans):
                spans.append((m.start(), m.end(), kind))
                if kind == "secret":
                    removed.append(m[0].split()[-1])
    for start, end, kind in sorted(spans, reverse=True):
        counts[kind] = counts.get(kind, 0) + 1
        a, b = (start, end) if where is None else (where[start], where[end - 1] + 1)
        text = f"{text[:a]}[{kind}]{text[b:]}"
    if removed and _repeats(text, removed):
        raise Suppressed
    if secrets is not None:
        secrets += removed
    return text


def sanitise(request: dict, data: dict) -> dict:
    """The text fields of a snapshot, all redacted. Raises Suppressed, or TimeoutError when it takes too long."""
    deadline = time.perf_counter() + BUDGET_SECONDS
    counts: dict[str, int] = {}
    secrets, kept = [], []  # of this search alone

    def clean(text):
        if time.perf_counter() > deadline:
            raise TimeoutError
        kept.append(redact(text, counts, secrets))
        return kept[-1]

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
    if sum(counts.values()) > MOST_REDACTIONS or (secrets and _repeats(" ".join(kept), secrets)):
        raise Suppressed
    return out | {"redactions": counts}
