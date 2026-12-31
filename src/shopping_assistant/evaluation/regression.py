"""A regression case: a made-up request, what a good answer must do, and two controlled answers that prove the check works.

The review site writes and exports these files. Scripts/eval_bench.py runs them offline. No shopper text belongs here."""

import re
import uuid

from ..retrieval_au_query import fold
from .sanitise import Suppressed, redact

VERSION = "regression-v1"
_NEGATED = r"(?:no|not|without|free from|free of|contains no)\s+(?:added\s+)?"


def _lines(value, most, limit, least=0):
    if not isinstance(value, list) or not least <= len(value) <= most:
        raise ValueError(f"needs {least} to {most} entries")
    return [_text(v, limit) for v in value]


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"needs text of 1 to {limit} characters")
    return value.strip()


def _whole(value, lowest, highest):
    if type(value) is not int or not lowest <= value <= highest:
        raise ValueError(f"needs a whole number from {lowest} to {highest}")
    return value


def _products(value, top_n):
    if not isinstance(value, list) or len(value) > top_n:
        raise ValueError(f"needs at most {top_n} products")
    return [{"name": _text(p.get("name"), 120), "description": _text(p.get("description"), 240)} for p in value]


def clean(raw: dict) -> dict:
    """The fixture rebuilt from known fields. Raises ValueError, naming the field, for anything else."""
    field = "fixture"
    try:
        if set(raw) != {"version", "id", "title", "input", "expect", "answers"} or raw["version"] != VERSION:
            raise ValueError(f"must be {VERSION} with exactly its own fields")
        field = "top_n"
        top_n = _whole(raw["input"]["top_n"], 1, 10)
        out = {"version": VERSION, "id": str(uuid.UUID(raw["id"]))}
        field = "title"
        out["title"] = _text(raw["title"], 120)
        field = "prompt"
        out["input"] = {"prompt": _text(raw["input"]["prompt"], 2000), "top_n": top_n}
        expect = raw["expect"]
        field = "acceptable"
        acceptable = _lines(expect["acceptable"], 10, 120)
        field = "prohibited"
        prohibited = _lines(expect["prohibited"], 10, 60)
        field = "max_rank"
        out["expect"] = {"acceptable": acceptable, "prohibited": prohibited,
                         "max_rank": _whole(expect["max_rank"], 1, top_n), "allow_empty": bool(expect["allow_empty"])}
        if not acceptable and not prohibited:
            field = "expect"
            raise ValueError("needs an acceptable product or a prohibited attribute")
        out["answers"] = {}
        for field in ("known_bad", "corrected"):
            out["answers"][field] = _products(raw["answers"][field], top_n)
    except (KeyError, TypeError, AttributeError):
        raise ValueError(f"{field}: missing or of the wrong kind") from None
    except ValueError as exc:
        raise ValueError(f"{field}: {exc}") from None
    if not failures(out, out["answers"]["known_bad"]):
        raise ValueError("known_bad: this answer passes, so the case would not catch the mistake")
    if wrong := failures(out, out["answers"]["corrected"]):
        raise ValueError(f"corrected: this answer still fails ({'; '.join(wrong)})")
    return out


def personal(fixture: dict) -> bool:
    """Whether the redactor finds anything personal in it. A made-up example has no reason to."""
    texts = [fixture["title"], fixture["input"]["prompt"], *fixture["expect"]["acceptable"], *fixture["expect"]["prohibited"],
             *(p[k] for ps in fixture["answers"].values() for p in ps for k in ("name", "description"))]
    try:
        counts = {}
        for text in texts:
            redact(text, counts)
        return bool(counts)
    except Suppressed:
        return True


def _has(text: str, words: str) -> bool:
    return all(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in fold(words).split())


def _mentions(text: str, words: str) -> bool:
    """An attribute the text claims. "No caramel" and "caramel-free" do not claim caramel."""
    phrase = r"\s+".join(re.escape(w) for w in fold(words).split())
    text = re.sub(rf"\b{_NEGATED}{phrase}\b|\b{phrase}[ -]free\b", " ", text)
    return bool(re.search(rf"(?<!\w){phrase}(?!\w)", text))


def failures(fixture: dict, products: list[dict]) -> list[str]:
    """Why these ranked products are not a good answer. An empty list is a pass."""
    expect, texts = fixture["expect"], [fold(f"{p['name']}. {p['description']}") for p in products]
    if not texts:
        return [] if expect["allow_empty"] else ["nothing was returned"]
    found = [f"rank {rank} has a prohibited attribute: {bad}" for rank, text in enumerate(texts, 1)
             for bad in expect["prohibited"] if _mentions(text, bad)]
    if expect["acceptable"]:
        best = next((rank for rank, text in enumerate(texts, 1) if any(_has(text, ok) for ok in expect["acceptable"])), None)
        if best is None:
            found.append("no acceptable product was returned")
        elif best > expect["max_rank"]:
            found.append(f"the first acceptable product is at rank {best}, not in the first {expect['max_rank']}")
    return found
