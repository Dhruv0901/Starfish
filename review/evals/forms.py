"""Reads what a person typed or chose. Each function returns plain values or raises queue.Conflict with a clear message."""

import uuid

from shopping_assistant.evaluation import regression
from shopping_assistant.evaluation.sanitise import _HEALTH, Suppressed, redact

from . import rubric
from .queue import Conflict

SINGLE = {"intent": rubric.INTENT, "interpretation": rubric.INTERPRETATION, "overall": rubric.OVERALL, "severity": rubric.SEVERITY}
PER_RANK = {"relevance": rubric.RELEVANCE, "hard": rubric.HARD, "evidence": rubric.EVIDENCE}
TITLES = {"intent": "What the shopper asked for", "interpretation": "Interpretation", "overall": "Overall", "severity": "Severity",
          "relevance": "Relevance", "hard": "Stated requirements", "evidence": "Evidence", "list_quality": "List quality",
          "reasons": "Observed defects"}


def whole(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def key_of(post) -> uuid.UUID:
    try:
        return uuid.UUID(post.get("key", ""))
    except ValueError:
        raise Conflict("invalid", "This form is incomplete. Reload the page.") from None


def read_vote(post, ranks) -> dict:
    missing = []

    def one(name, choices, title, optional=False):
        value = post.get(name, "")
        if value not in rubric.values(choices):
            if value or not optional:
                missing.append(title)
        return value

    def many(name, choices):
        return [v for v, _ in choices if v in post.getlist(name)]

    vote = {name: one(name, choices, TITLES[name]) for name, choices in SINGLE.items()}
    vote["labels"] = [
        {"rank": rank, **{k: one(f"{k}_{rank}", choices, f"{TITLES[k]} of product {rank}") for k, choices in PER_RANK.items()},
         "clue": one(f"clue_{rank}", rubric.CLUE, f"Conflicting clue of product {rank}", optional=True)} for rank in ranks]
    vote |= {"list_quality": many("list_quality", rubric.LIST_QUALITY), "reasons": many("reasons", rubric.REASONS),
             "cause": one("cause", rubric.CAUSE, "Possible cause", optional=True), "escalate": post.get("escalate") == "1",
             "best_rank": whole(post.get("best_rank"))}
    if missing:
        raise Conflict("invalid", "Still to choose: " + ", ".join(missing) + ".")
    vote["note"] = note_of(post.get("note", ""))
    if errors := rubric.problems(vote):
        raise Conflict("invalid", " ".join(errors))
    return vote


def note_of(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > 400:
        raise Conflict("invalid", "Keep the note under 400 characters.")
    try:
        if _HEALTH.search(text):
            raise Suppressed
        return redact(text, {})[:500]
    except Suppressed:
        raise Conflict("invalid", "The note seems to hold personal details or a password. Describe the defect without them.") from None


def choices_for(post, products) -> dict:
    """The rubric laid out for the template, with whatever was already chosen still chosen. Nothing is preselected."""
    def options(name, choices):
        chosen = set(post.getlist(name)) if post else set()
        return [{"value": v, "label": label, "checked": v in chosen} for v, label in choices]

    return {
        **{name: {"title": TITLES[name], "name": name, "options": options(name, choices)} for name, choices in SINGLE.items()},
        "list_quality": {"title": TITLES["list_quality"], "name": "list_quality", "options": options("list_quality", rubric.LIST_QUALITY)},
        "reasons": {"title": TITLES["reasons"], "name": "reasons", "options": options("reasons", rubric.REASONS)},
        "cause": options("cause", rubric.CAUSE), "escalate": bool(post and post.get("escalate")), "note": post.get("note", "") if post else "",
        "best": post.get("best_rank", "") if post else "",
        "products": [{**p, "best": bool(post and post.get("best_rank") == str(p["rank"])),
                      "clue": options(f"clue_{p['rank']}", rubric.CLUE),
                      "groups": [{"title": TITLES[k], "name": f"{k}_{p['rank']}", "options": options(f"{k}_{p['rank']}", c)}
                                 for k, c in PER_RANK.items()]} for p in products]}


REGRESSION_FIELDS = ("title", "prompt", "top_n", "acceptable", "prohibited", "max_rank", "known_bad", "corrected")


def read_regression(post, key, source_body=None) -> dict:
    def lines(name):
        return [line.strip() for line in post.get(name, "").splitlines() if line.strip()]

    def products(name):
        return [dict(zip(("name", "description"), (part.strip() for part in line.partition("|")[::2]))) for line in lines(name)]

    raw = {"version": regression.VERSION, "id": str(key), "title": post.get("title", ""),
           "input": {"prompt": post.get("prompt", ""), "top_n": whole(post.get("top_n"))},
           "expect": {"acceptable": lines("acceptable"), "prohibited": lines("prohibited"), "max_rank": whole(post.get("max_rank")),
                      "allow_empty": post.get("allow_empty") == "1"},
           "answers": {"known_bad": products("known_bad"), "corrected": products("corrected")}}
    try:
        fixture = regression.clean(raw)
    except ValueError as exc:
        raise Conflict("invalid", f"{str(exc)[0].upper()}{str(exc)[1:]}.") from None
    if regression.personal(fixture):
        raise Conflict("invalid", "This seems to hold personal details or a password. A made-up example needs none.")
    if source_body and copied(fixture, source_body):
        raise Conflict("copied", "This repeats the shopper's own words or the full answer. Write a new example of the same mistake.")
    return fixture


def copied(fixture, body) -> bool:
    """Whether the example repeats the source: the same request, or a whole returned description or reason."""
    def flat(text):
        return " ".join("".join(c if c.isalnum() else " " for c in text.casefold()).split())

    source, prompt = flat(body["prompt"]), flat(fixture["input"]["prompt"])
    if prompt == source or (len(source) >= 25 and source in prompt):
        return True
    said = {flat(p[k]) for p in body["products"] for k in ("description", "reason") if len(p[k]) >= 40}
    return any(flat(p["description"]) in said for ps in fixture["answers"].values() for p in ps)
