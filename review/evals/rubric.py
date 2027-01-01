"""grocery-v1: the choices a reviewer has, and the combinations that contradict each other.

Never edit a published version's meaning. Add grocery-v2 instead: old ratings keep the version they were made under."""

RUBRIC = "grocery-v1"

INTENT = [("exact", "Exact item"), ("open", "Open-ended"), ("multiple", "Multiple needs"), ("unclear", "Unclear"),
          ("outside", "Outside scope")]
INTERPRETATION = [("correct", "Correct"), ("partial", "Partial"), ("wrong", "Wrong"), ("unclear", "Unclear")]
RELEVANCE = [("2", "2 Strong"), ("1", "1 Plausible"), ("0", "0 Irrelevant"), ("unknown", "Unknown")]
HARD = [("met", "Met"), ("violated", "Violated"), ("unknown", "Unknown"), ("none", "None stated")]
CLUE = [("brand", "Brand"), ("variant", "Variant"), ("pack", "Pack"), ("exclusion", "Exclusion"), ("dietary", "Dietary need")]
EVIDENCE = [("supported", "Supported"), ("contradicted", "Contradicted"), ("unverified", "Unverified"),
            ("na", "Not applicable")]
LIST_QUALITY = [("appropriate", "Appropriate"), ("missing", "Missing useful matches"), ("filler", "Filler"),
                ("duplicates", "Duplicate variants"), ("order", "Poor order"), ("justified_empty", "Justified empty"),
                ("unjustified_empty", "Unjustified empty")]
OVERALL = [("pass", "Pass"), ("partial", "Partial"), ("fail", "Fail"), ("unjudgeable", "Unjudgeable")]
SEVERITY = [("routine", "Routine"), ("major", "Major"), ("urgent", "Urgent")]
REASONS = [("intent", "Wrong intent"), ("brand", "Wrong brand"), ("variant", "Wrong variant"), ("pack", "Wrong pack"),
           ("negation", "Ignored an exclusion"), ("unsupported_claim", "Unsupported claim"), ("duplicate", "Duplicate"),
           ("missing_item", "Missing item"), ("ranking", "Poor ranking"), ("catalogue_gap", "Catalogue gap"),
           ("fallback", "Inappropriate fallback"), ("language", "Language mismatch"), ("privacy", "Privacy concern"),
           ("other", "Other")]
CAUSE = [("", "Not known"), ("model", "Model answer"), ("routing", "Routing or fallback"), ("catalogue", "Catalogue data"),
         ("cache", "Reused answer"), ("prompt", "Unclear request"), ("other", "Other")]
SKIP = [("language", "Needs a language reviewer"), ("unclear", "I can't judge this fairly"), ("conflict", "Conflict of interest"),
        ("time", "Not enough time")]
CORRECTION = [("misread", "Misread the answer"), ("evidence", "New evidence"), ("rubric", "Rubric applied wrongly"),
              ("adjudication", "Settles a disagreement"), ("other", "Other")]


def values(choices):
    return {v for v, _ in choices}


def problems(vote: dict) -> list[str]:
    """What stops this vote from being accepted. `vote` has the fields of models.Review plus `labels`, one per rank."""
    labels, overall, reasons, listing = vote["labels"], vote["overall"], set(vote["reasons"]), set(vote["list_quality"])
    ranks = {label["rank"]: label for label in labels}
    best = ranks.get(vote["best_rank"])
    violated = [label for label in labels if label["hard"] == "violated"]
    contradicted = [label for label in labels if label["evidence"] == "contradicted"]
    empty = {"justified_empty", "unjustified_empty"} & listing
    checks = (
        (vote["best_rank"] is not None and not best, "The best valid rank is not one of the returned ranks."),
        (best and (best["relevance"] in ("0", "unknown") or best["hard"] == "violated"),
         "The best valid rank is marked irrelevant, unknown or violating. Choose another rank or none."),
        (any(not label["clue"] for label in violated), "Name the clue that each violating product conflicts with."),
        (any(label["clue"] and label["hard"] != "violated" for label in labels), "A conflicting clue goes with Violated."),
        (overall != "pass" and not reasons, "Choose at least one reason for a result that is not a pass."),
        (overall == "pass" and violated, "A pass cannot include a product that violates a stated requirement."),
        (overall == "pass" and "unjustified_empty" in listing, "An unjustified empty answer cannot pass."),
        (overall == "pass" and labels and labels[0]["relevance"] == "0", "A pass needs a relevant first result."),
        (overall == "partial" and violated, "An explicit violation anywhere in the list is a fail."),
        (overall == "partial" and labels and not any(label["relevance"] in ("1", "2") for label in labels),
         "A partial needs at least one usable product. Choose fail or unjudgeable."),
        (labels and empty, "Products were returned, so the list is not empty."),
        (not labels and not empty, "Say whether the empty list was justified."),
        (len(empty) == 2, "An empty list is justified or unjustified, not both."),
        ("appropriate" in listing and len(listing) > 1, "Appropriate cannot be combined with a list defect."),
        (not listing, "Choose a list quality."),
        (contradicted and overall == "pass" and vote["severity"] != "routine", "A pass has routine severity."),
        (vote["severity"] == "urgent" and overall == "pass", "An urgent problem cannot be a pass."),
        ((vote["escalate"] or vote["severity"] == "urgent") and not reasons, "Give a reason for the escalation."),
    )
    return [message for bad, message in checks if bad]


def violated_ranks(vote) -> frozenset[int]:
    return frozenset(label.rank for label in vote.labels.all() if label.hard == "violated")


def contradicted_ranks(vote) -> frozenset[int]:
    return frozenset(label.rank for label in vote.labels.all() if label.evidence == "contradicted")


def disagree(first, second) -> list[str]:
    """Why two independent votes need a lead. An empty list means they agree on what matters."""
    return [code for differs, code in (
        (first.overall != second.overall, "overall"),
        (violated_ranks(first) != violated_ranks(second), "hard_requirements"),
        (contradicted_ranks(first) != contradicted_ranks(second), "evidence")) if differs]
