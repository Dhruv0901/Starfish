"""Step 3.3: may the catalogue answer this whole request, how is that answer worded, and which of the shopper's
constraints still apply when Claude answers instead.

Pure functions over what retrieval_au.search_au returns. No database, model or provider, and nothing is logged here.
"""

import re
from dataclasses import dataclass

from .retrieval_au_query import (_GENERIC, _NEG, _NUMBERS, _SIZE, _SPOKEN, _words, fold, grams, normal, parse_pack,
                                 parse_query, squash, stem, tokens)
from .validation import check_output


POLICY = "step-3.3"  # part of every search cache key. Change it with any rule below that can change an answer


@dataclass(frozen=True)
class Decision:
    """`reason` is a fixed code that is safe to log. `product_ids` stay internal."""
    serve: bool
    reason: str
    product_ids: tuple[str, ...] = ()


# --- does the listing evidence cover the whole request? -------------------------------------------------------------

# The parser ignores many more words than these, which is right for ranking and wrong for confidence: "something
# like", "bottle" and "another" change a request. Every other word must be explained by the listings themselves.
_POLITE = {normal(w) for w in "a an the some one of in pack please i want need get buy me".split()}
_ASKS_VARIANTS = {"flavour", "flavor", "variety", "varietie", "variant", "kind", "type", "option", "range"}
_NEGATORS = {normal(w) for w in re.findall(r"[a-z]{2,}", re.sub(r"\\s|\(\?:", " ", _NEG))}
_REWRITTEN = {"gf", "df", "lf", "twin"}  # the parser spells these out, so they never reach a span
# Symbols and other scripts vanish in tokenising ("&", "+", "$4", "不要"), and "-caramel" means without caramel.
_UNREADABLE = re.compile(r"[^a-z0-9 \t.,!?'\"()%-]|(?:^|\s)-(?=[a-z])")


def _family(p) -> tuple[str, str]:
    return squash(p["brand"]), squash(p.get("line") or "")


def _own_line(p: dict, index) -> bool:
    """"Tim Tam" names a product line. "Oat milk" is only a type, so "Oatly oat milk" is a brand and a type."""
    return bool(p.get("line") and _words([p["line"]]).difference(index.generic, _GENERIC))


def named_terms(signals: dict) -> set[str]:
    """The product lines, or else brands, that the catalogue recognised in the request."""
    index = signals["index"]
    return {squash(p["line"] if _own_line(p, index) else p["brand"]) for p in map(index.products.get, signals["hits"])}


def _accounted(query: str, q: dict, products: list[dict], index, siblings: list[dict], asks_variants: bool) -> bool:
    """True when every word is explained by every eligible product's own listing text, by an excluded sibling
    variant, by the pack, or by plain politeness. Order-independent, so it holds for paraphrases."""
    text = fold(query)
    unread = text
    for p in products:
        unread = unread.replace(fold(p["name"]), " ")  # a stored name may itself contain "&"
    if _UNREADABLE.search(unread):
        return False
    known = set.intersection(*(index.profiles[p["id"]].own for p in products))
    polite = _POLITE | (_ASKS_VARIANTS | {"what", "which"} if asks_variants else set())
    positive, seen = [], set()
    for span in q["spans"]:
        words = {normal(w) for w in tokens(_SIZE.sub(" ", span["text"]))}
        seen |= words
        if span["excluded"]:
            if words - polite - {"and", "or", "nor"} - {w for s in siblings for w in index.profiles[s["id"]].own}:
                return False
        elif words - polite:
            positive.append(words - polite)
    # Two separate positive clauses are a list or an unclear exclusion ("without caramel, double coat").
    if len(positive) != 1 or positive[0] - known:
        return False
    spoken = _SPOKEN.sub(lambda m: _NUMBERS[m[1]] + " ", text)
    lost = {normal(w) for w in tokens(_SIZE.sub(" ", spoken))} - seen - polite - _REWRITTEN
    if any(s["excluded"] for s in q["spans"]) or q["claims"]:
        lost -= _NEGATORS
    return not lost


def _identity_named(p: dict, q: dict) -> bool:
    """The request names what sets this product apart. "Minor Figures oat milk" must not become the Barista one."""
    label = p.get("variant") or p["name"]
    needed = {normal(w) for w in tokens(label) if not w.isdigit()} - _words([p["brand"]])
    return needed <= {normal(w) for w in q["words"]} or stem(squash(label)) in q["grams"]


def _excluded_siblings(q: dict, index, family, eligible: set[str]) -> list[dict] | None:
    """The stored variants of this line that the exclusions name, or None if any exclusion names none of them:
    a listing cannot show that a product has no nuts."""
    line = [p for pid, p in index.products.items() if pid not in eligible and _family(p) == family]
    named = []
    for words in q["exclusions"]:
        found = [p for p in line if words <= index.profiles[p["id"]].own and words & index.profiles[p["id"]].variant]
        if not found:
            return None
        named += [p for p in found if p not in named]
    packs = {(s["quantity"], s["unit"]) for p in index.products.values() if _family(p) == family for s in p["listings"]}
    return named if set(q["denied_sizes"]) <= packs else None


def decide_route(out: dict, signals: dict) -> Decision:
    """Evidence is judged on everything eligible before top_n, never on what is left after truncation."""
    def claude(reason):
        return Decision(False, reason)

    if out.get("degraded"):
        return claude("keyword_fallback")
    if out["status"] not in ("exact", "candidates"):
        return claude(out["status"])
    q, index, eligible = signals["q"], signals["index"], signals["eligible"]
    shown = [(r["product_id"], [(s["pack"]["quantity"], s["pack"]["unit"]) for s in r["listings"]]) for r in out["results"]]
    if (not shown or [pid for pid, _ in shown] != eligible[:len(shown)] or not all(packs for _, packs in shown)
            or (out["status"] == "exact" and len(eligible) != 1)
            or (q["size"] and any(set(packs) != {q["size"]} for _, packs in shown))):
        return claude("malformed_result")
    if q["uses"]:
        return claude("use_clause")
    if q["choices"]:
        return claude("alternatives")
    if q["descriptive"] or not set(eligible) <= signals["hits"].keys():
        return claude("descriptive_match")

    products = [index.products[pid] for pid in eligible]
    families = {_family(p) for p in products}
    siblings = _excluded_siblings(q, index, _family(products[0]), set(eligible)) if len(families) == 1 else None
    asks_variants = bool(_ASKS_VARIANTS & {normal(w) for w in tokens(out["query"])})
    if siblings is None:
        return claude("unsupported_exclusion" if len(families) == 1 else "mixed_families")
    if not _accounted(out["query"], q, products, index, siblings, asks_variants):
        return claude("unaccounted_terms")

    ids = tuple(eligible)
    if out["status"] == "exact":
        return Decision(True, "exact_identity", ids) if _identity_named(products[0], q) else claude("identity_incomplete")
    if not _own_line(products[0], index):
        return claude("bare_brand")
    if q["size"]:
        return Decision(True, "line_pack", ids)
    if q["exclusions"] or q["denied_sizes"]:
        return Decision(True, "line_exclusion", ids)
    return Decision(True, "line_variants", ids) if asks_variants else claude("bare_line")


# --- wording a catalogue answer -------------------------------------------------------------------------------------

def _pack(quantity: int, unit: str) -> str:
    if unit == "each":
        return str(quantity)
    small, large = {"g": ("g", "kg"), "ml": ("mL", "L")}[unit]
    return f"{quantity / 1000:.10g} {large}" if quantity >= 1000 else f"{quantity} {small}"


def _packs(listings) -> str:
    packs = [s["pack"] for s in listings]
    # Give each count its own unit, so "2 pack or 3 pack" stays unambiguous.
    if any(p["unit"] == "each" for p in packs):
        return " or ".join(dict.fromkeys(_pack(p["quantity"], p["unit"]) + " pack" for p in packs))
    return " or ".join(dict.fromkeys(_pack(p["quantity"], p["unit"]) for p in packs)) + " pack"


def _kind(p: dict, title: str, concept: dict) -> str:
    """What it is, in the retailer's own words where the title has more than the name, else the concept's name."""
    extra = [w for w in title.split() if not set(tokens(w)) <= set(tokens(p["name"]))]
    kind = " ".join(extra).lower() if extra else concept["name"][0].lower() + concept["name"][1:]
    variant = p.get("variant")
    text = f"{variant} {kind}" if variant and not set(tokens(variant)) & set(tokens(kind)) else kind
    return text[0].upper() + text[1:]


def build_answer(out: dict, signals: dict, decision: Decision) -> dict:
    """The same shape Claude returns, from stored names and matching packs only. Never echoes the prompt."""
    q, index = signals["q"], signals["index"]
    exact = decision.reason == "exact_identity"
    size = f", {_pack(*q['size'])} pack" if q["size"] else ""
    first = index.products[decision.product_ids[0]]
    if exact:
        what = "variant" if first.get("variant") else "product"
        summary = f"{first['name']}{size}."
        reason = f"The {what} and pack size match your request." if size else f"The {what} matches your request."
        short = f"Only one catalogue product matched {f'both the {what} and pack size' if size else 'your request'}."
    else:
        left_out = [p["variant"] for p in _excluded_siblings(q, index, _family(first), set(decision.product_ids))]
        other = f" other than {' or '.join(left_out)}" if left_out else ""
        summary = f"{first['line']} options{other}{size}."
        reason = f"A {first['line']} option{other}{' in the pack size you asked for' if size else ''}."
        n = len(decision.product_ids)
        short = "Only one catalogue product fits your request." if n == 1 else f"Only {n} catalogue products fit your request."
    products = []
    for r in out["results"]:
        p = index.products[r["product_id"]]
        kind = _kind(p, r["listings"][0]["title"], index.concepts[p["concept"]])
        products.append({"name": p["name"], "description": f"{kind}, {_packs(r['listings'])}.", "reason": reason})
    answer = {"interpreted_description": summary, "assumptions": [], "products": products,
              "shortfall_reason": short if len(products) < out["top_n"] else None}
    return check_output(answer, out["top_n"])


# --- keeping the shopper's constraints when Claude answers ----------------------------------------------------------

# Positive flavour clues. A missing word alone cannot disqualify an unrelated product.
_FLAVOURS = set("caramel raspberry strawberry blueberry blackberry vanilla chocolate mint lemon lime orange mango "
                "passionfruit peach apricot apple pear cherry pineapple banana coconut hazelnut cinnamon peppermint "
                "spearmint organic".split())
_NUTS = "almond cashew hazelnut macadamia peanut pecan pistachio walnut".split()
_ALLERGENS = {"nut", "egg", "soy", "wheat", "gluten", "dairy", "lactose", "sesame", "fish", "shellfish", *_NUTS}
_ALLERGY = re.compile(r"\b(?:allerg(?:y|ies|ic)|intoleran(?:t|ce))\b")
_ALLERGEN_GROUPS = ({"milk", "dairy"}, {"soy", "soya"}, {"peanut", "groundnut"})
_COUNT = re.compile(r"\b(\d+)\s*[x×]\s*(?=\d)|\b(?:pack of |set of )(\d+)\b|\b(\d+)[ -]?(?:pack|pk)\b"
                    r"|\d\s*(?:ml|l|kg|g|litres?)\s*[x×]\s*(\d+)\b")
# Mutually exclusive descriptions within a type. Do not require a suggestion to
# occur in the catalogue. Only act on a positive conflict in what the item says.
_VARIETIES = (("rice", {"basmati", "jasmine", "arborio"}),
              ("chocolate", {"dark", "white", "milk"}))
_PAPER_USES = ({"printer", "printing", "copy", "copier"}, {"towel", "kitchen", "toilet", "baking"})
_DIET = re.compile(r"\b(?:vegans?|vegetarians?|halal|kosher|coeliacs?|celiacs?|keto|diabetics?|allerg\w*|intoleran\w*|"
                   rf"(?:{'|'.join(sorted(_ALLERGENS))}|nuts|sugar|fat)[ -]free|free (?:from|of))\b")
_ASSERTS = re.compile(r"\b(?:vegans?|vegetarians?|plant[ -]based|halal|kosher|coeliacs?|celiacs?|keto|diabetics?|"
                      r"allerg\w*|intoleran\w*|suitable|safe|friendly|free(?![ -]range))\b")
_ABSENT = re.compile(r"\b(?:(?:no|without)[ -](?:added )?(?:dairy|gluten|lactose|sugar)|(?:free from|free of|zero|non)[ -][a-z]+|"
                     r"[a-z]+[ -](?:free(?![ -]range)|alternatives?))\b")
CHECK_LABEL = "Check the label: dietary suitability isn't confirmed."


def _sizes(text: str) -> set[tuple[int, str]]:
    return {parse_pack(m[0], whole=True) for m in _SIZE.finditer(fold(text))} - {None}


def _mentions(text: str) -> set[str]:
    """Words a suggestion says about itself. "No caramel", "caramel-free" and "non-dairy" do not count."""
    return {normal(w) for s in parse_query(_ABSENT.sub(" ", fold(text)))["spans"] if not s["excluded"]
            for w in tokens(s["text"])}


def _without_claims(text: str, instead: str) -> str:
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if not _ASSERTS.search(fold(s))) or instead


def _pack_counts(text: str) -> set[int]:
    counts = {int(m[m.lastindex]) for m in _COUNT.finditer(text)}
    if re.search(r"\bsingle\b(?![ -](?:origin|serve|serving|use)\b)", text):
        counts.add(1)
    return counts


def _allergy_exclusions(prompt: str) -> set[str]:
    """Scope 'peanut allergy' or 'allergic to peanuts' to its own ingredient list."""
    known = _ALLERGENS.union(*_ALLERGEN_GROUPS)
    excluded = set()
    for match in _ALLERGY.finditer(prompt):
        before = list(reversed(tokens(prompt[:match.start()])))
        after = tokens(prompt[match.end():])
        # Don't treat the requested almond milk as an allergen in
        # "almond milk for someone with a peanut allergy".
        words = after[1:] if after and after[0] in {"to", "of"} else before
        for word in words:
            if normal(word) in known:
                excluded.add(normal(word))
            elif word not in {"and", "or", "tree"}:
                break
    if "nut" in excluded:
        excluded.update(_NUTS)
    for group in _ALLERGEN_GROUPS:
        if group & excluded:
            excluded |= group
    return excluded


def shareable(prompt: str, signals: dict) -> bool:
    """May a catalogue answer to this request be reused for another tester? decide_route has already shown that public
    listing text explains every word. A name lookup is required, and a dietary or allergy need is left out."""
    q, text = signals["q"], fold(prompt)
    return signals["route"] == "direct" and not (
        q["claims"] or _DIET.search(text) or _ALLERGY.search(text)
        or {w for words in q["exclusions"] for w in words} & _ALLERGENS)


def _type_conflict(asked, says):
    if "paper" in asked and asked & _PAPER_USES[0] and not asked & _PAPER_USES[1]:
        if says & _PAPER_USES[1] and not says & _PAPER_USES[0]:
            return True
    for kind, variants in _VARIETIES:
        wanted = asked & variants
        # A shopper may name a biscuit line and "dark" without saying "chocolate".
        if kind in says and (kind in asked or kind == "chocolate" and wanted & {"dark", "white"}):
            if wanted and says & variants and not wanted & says:
                return True
    return False


def keep_constraints(output: dict, prompt: str, top_n: int, named: set[str] = frozenset()) -> tuple[dict, int]:
    """Drop suggestions that contradict what the shopper typed; return the answer and how many were dropped.

    `named` is named_terms() when the catalogue was reachable. That the catalogue lacks a suggestion is never held
    against it. Survivors keep their order."""
    q = parse_query(prompt)
    wanted = " ; ".join(s["text"] for s in q["spans"] if not s["excluded"])
    excluded = {w for words in q["exclusions"] if "free" not in words for w in words}  # not "the gluten-free one"
    sizes, asked = _sizes(wanted), q["required"]
    counts = _pack_counts(wanted)
    allergy = _allergy_exclusions(fold(prompt))
    flavours = asked & _FLAVOURS
    flavours = flavours - {"chocolate"} or flavours  # in "chocolate mint biscuits", mint is the flavour
    either = set().union(*q["choices"])
    flavours |= either if either <= _FLAVOURS else set()  # "zesty or raspberry": zesty cannot be checked
    subject = asked - _FLAVOURS
    diet = bool(q["claims"] or _DIET.search(wanted) or allergy or excluded & _ALLERGENS)
    banned = [words | (set(_NUTS) if "nut" in words else set()) for words in q["exclusions"]]
    absent = {claim.split()[0] for claim in q["claims"] if claim.endswith(" free")}

    def conflicts(p) -> bool:
        text = f"{p['name']}. {p['description']}"
        says, stated = _mentions(text), _sizes(text)
        if (allergy and allergy & (says | _mentions(p["reason"]))) or _type_conflict(asked, says):
            return True
        if "no added sugar" in q["claims"] and {"added", "sugar"} <= says:
            return True
        if counts and (given := _pack_counts(fold(text))) and counts.isdisjoint(given):
            return True
        if any("nut" in words and words & says or words <= says for words in banned) or absent & says:
            return True
        # "Not the gluten-free one": the label itself is what the shopper ruled out.
        if any("free" in words and words <= {normal(w) for w in tokens(p["name"])} for words in q["exclusions"]):
            return True
        if stated and stated <= set(q["denied_sizes"]):
            return True
        for unit in {u for _, u in sizes} & {u for _, u in stated}:
            if not {s for s in sizes if s[1] == unit} & stated:
                return True
        # Same kind of thing, but not the flavour that was named. "Peppermint" is still mint.
        if (flavours and subject and (subject <= says | set(grams(tokens(p["name"])))
                                      or any(t in squash(p["name"]) for t in named))
                and not any(f in w or w in f for f in flavours for w in says if f in w or w in _FLAVOURS)):
            return True
        # The product they named, for a need its listing does not support, is a guess whatever Claude says of it.
        # A separately labelled variant ("Gluten Free Weet-Bix") is not that product.
        return diet and any(t in squash(p["name"]) for t in named) and not _ASSERTS.search(fold(p["name"]))

    kept = [p for p in output["products"] if not conflicts(p)]
    removed = len(output["products"]) - len(kept)
    if not removed and not diet:
        return output, 0
    output = {**output, "products": kept}
    if diet:
        output["products"] = [
            {**p, "description": f"{_without_claims(p['description'], 'A suggested product.')[:180].rstrip()} {CHECK_LABEL}",
             "reason": _without_claims(p["reason"], "It may fit your description.")} for p in kept]
        output["assumptions"] = [a for a in output["assumptions"] if not _ASSERTS.search(fold(a))]
        output["interpreted_description"] = _without_claims(
            output["interpreted_description"], "Products matching your dietary request, subject to label checks.")
        if output["shortfall_reason"]:
            output["shortfall_reason"] = _without_claims(output["shortfall_reason"], CHECK_LABEL)
    if removed:
        output["shortfall_reason"] = ("Suggestions that conflicted with your request were left out." if kept else
                                      "No suggestion could be confirmed against everything you asked for.")
    return check_output(output, top_n), removed
