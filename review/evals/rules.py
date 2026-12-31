"""Suspicions that put a shared search in the targeted lane. Each is a reason to look, never a verdict.

They reuse the product's own query parser, so a rule here cannot read a request differently from the live constraints."""

import re
import unicodedata

from shopping_assistant.retrieval_au_query import fold, normal, parse_query, tokens
from shopping_assistant.routing import _sizes

POLICY = "targeted-v1"
RULES = {  # code: (what the dashboard says, severity)
    "exclusion": ("A returned product may contain something ruled out", "major"),
    "pack": ("The first product may be another pack size", "major"),
    "zero_result": ("Nothing was returned", "major"),
    "duplicates": ("The same product may be listed more than once", "routine"),
    "shortfall": ("Less than half the requested number was returned", "routine"),
    "degraded": ("The catalogue lookup was degraded", "routine"),
    "manual": ("Flagged by a person", "major"),
}
SEVERITY = {"routine": 0, "major": 1, "urgent": 2}
_SCRIPTS = (("DEVANAGARI", "hi"), ("CJK", "zh"), ("HIRAGANA", "ja"), ("KATAKANA", "ja"), ("HANGUL", "ko"), ("ARABIC", "ar"),
            ("GURMUKHI", "pa"), ("TAMIL", "ta"), ("THAI", "th"), ("CYRILLIC", "ru"), ("GREEK", "el"))
LANGUAGES = [("hi", "Hindi or Hinglish"), ("zh", "Chinese"), ("ja", "Japanese"), ("ko", "Korean"), ("ar", "Arabic"),
             ("pa", "Punjabi"), ("ta", "Tamil"), ("th", "Thai"), ("ru", "Russian"), ("el", "Greek"), ("other", "Another language")]


def language_of(text: str) -> str:
    """From the script alone, so Hinglish and other Latin-script text stays unknown. A reviewer can correct it."""
    for c in text:
        if ord(c) > 0x36F and c.isalpha():
            name = unicodedata.name(c, "")
            return next((code for script, code in _SCRIPTS if name.startswith(script)), "other")
    return ""


def suspicions(event, body: dict) -> list[str]:
    products, found = body["products"], []
    q = parse_query(body["prompt"])
    if not products:
        found.append("zero_result")
    elif len(products) * 2 < body["top_n"]:
        found.append("shortfall")
    banned = [words for words in q["exclusions"] if "free" not in words]
    if any(words <= {normal(w) for w in tokens(fold(f"{p['name']} {p['description']}"))} for p in products for words in banned):
        found.append("exclusion")
    wanted = _sizes(" ; ".join(s["text"] for s in q["spans"] if not s["excluded"]))
    if products and wanted:
        stated = _sizes(fold(f"{products[0]['name']}. {products[0]['description']}"))
        shared = {unit for _, unit in wanted} & {unit for _, unit in stated}
        if any(not {s for s in wanted if s[1] == unit} & stated for unit in shared):
            found.append("pack")
    names = [" ".join(re.sub(r"\d+(?:\.\d+)?\s?(?:kg|g|ml|l|pack|pk)?\b", " ", fold(p["name"])).split()) for p in products]
    if len(set(names)) < len(names):
        found.append("duplicates")
    if event.retrieval_degraded and event.retrieval_mode in ("shadow", "serve"):
        found.append("degraded")
    return found


def worst(reasons) -> str:
    return max((RULES[r][1] for r in reasons), key=SEVERITY.get, default="routine")
