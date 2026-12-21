"""Parse polarity before retrieval. The same constraints guard every AU ranking route."""
import re
import time
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from .retrieval import rrf

CLAIMS = ("gluten free", "dairy free", "lactose free", "sugar free", "no added sugar")
UNITS = {"g": ("g", 1), "gm": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "kg": ("g", 1000),
         "kilo": ("g", 1000), "kilos": ("g", 1000), "kilogram": ("g", 1000), "kilograms": ("g", 1000),
         "ml": ("ml", 1), "l": ("ml", 1000),
         "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000), "liters": ("ml", 1000),
         "pack": ("each", 1), "pk": ("each", 1), "each": ("each", 1), "count": ("each", 1)}
_SIZE = re.compile(r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*("
                   + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b")
_MULTI = re.compile(r"\d\s*[- ]?[x×]\s*\d|\d\s*(?:ml|l|kg|g|litres?|packs?)\s*[x×]\s*\d|\bmulti[- ]?pack\b")
_NUMBERS = {"half": "0.5", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
            "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10", "dozen": "12"}
_SPOKEN = re.compile(r"\b(" + "|".join(_NUMBERS) + r")(?: a)?[ -]+(?=(?:" + "|".join(UNITS) + r"|x)\b)")
_NEG = (r"apart\s+from|dont(?:\s+(?:need|want|include))?|anything\s+but|(?:anything\s+)?other\s+than|skip|"
        r"leave\s+out|except(?:\s+for)?|without|excluding|exclude|minus|avoid|not|no")
_LABEL = r"(?:dairy|gluten|lactose|sugar)"
_BOUNDARY = re.compile(rf"\b(?:{_NEG}|but|with|instead|please)\b|[,;.!?](?!\d)")
_NEGATIVE = re.compile(rf"(?:{_NEG})$")
_FILLER = set("a an the that those these my me this any some something by of please and or with brand own version "
              "one ones jar bottle box tin bag carton tub pack big small large get want need looking find buy can i would "
              "like could you made in on to up based it is filling flavour flavoured variety thanks anything "
              "do just little already tube labelled labeled chuck grab stuff use from aisle middle "
              "have has where wheres which what whats does its could some give show tell bring add into section "
              "either whichever kind sort type size range will fine only usual single matching after another about option come".split())
_GENERIC = set("original classic natural standard regular white light plain cheese chocolate care clean daily "
               "fresh smooth creamy premium organic".split())
_ALIASES = {"coated": "coat", "coating": "coat", "choc": "chocolate", "brekkie": "breakfast",
            "brekky": "breakfast", "bikkie": "biscuit", "bickie": "biscuit", "bikkies": "biscuit",
            "bickies": "biscuit", "less": "reduced", "lower": "reduced", "cuppa": "tea",
            "dunking": "dunk", "froth": "foam", "froths": "foam",
            "foams": "foam", "black": "dark", "choccy": "chocolate", "hommus": "hummus",
            "houmous": "hummus", "washing": "wash", "dishes": "dish", "squeezy": "squeeze",
            "freezer": "frozen", "pieces": "chunk", "piece": "chunk", "snags": "sausage",
            "snag": "sausage", "barbie": "barbecue", "grated": "shredded", "mozz": "mozzarella",
            "sandwiched": "sandwich", "sandwiching": "sandwich", "untangle": "detangle",
            "aussie": "australian", "bits": "chunk", "cut": "chopped"}


def fold(text: str) -> str:
    return re.sub(r"['’‘`]", "", unicodedata.normalize("NFKC", text).casefold())


def tokens(text: str) -> list[str]:
    return re.findall(r"[0-9a-z]+", fold(text))


def squash(text: str) -> str:
    return "".join(tokens(text))


def stem(word: str) -> str:
    return word[:-1] if len(word) > 2 and word.endswith("s") and not word.endswith("ss") else word


def normal(word: str) -> str:
    return _ALIASES.get(word, stem(word))


def parse_pack(text: str, whole: bool = False) -> tuple[int, str] | None:
    text = fold(text).strip()
    if _MULTI.search(text):
        return None
    match = (_SIZE.fullmatch if whole else _SIZE.search)(text)
    if not match or len(match[1]) > 20:
        return None
    unit, factor = UNITS[match[2]]
    amount = Decimal(match[1].replace(",", "")) * factor
    return (int(amount), unit) if 0 < amount <= 2147483647 and amount == amount.to_integral_value() else None


def grams(words):
    for i in range(len(words)):
        for j in range(i + 1, min(len(words), i + 8) + 1):
            term = "".join(words[i:j])
            yield term
            yield stem(term)


def _clauses(text):
    # Protect required absence claims from ordinary negation. "Not gluten free" stays negative.
    text = re.sub(rf"\b(?:no|without|non|free from)[ -]+({_LABEL})\b(?![ -]*free)", r"\1 free", text)
    text = re.sub(r"\bno[ -]+added[ -]+sugar\b", "noaddedsugar", text)
    text = re.sub(rf"\b({_LABEL})[ -]*free\b", r"\1 free", text)
    text = re.sub(r"\bleave\s+([^,;!?]+?)\s+(?:out|off)(?: the list)?\b", r"exclude \1", text)
    neg, start = False, 0
    for m in _BOUNDARY.finditer(text):
        if value := text[start:m.start()].strip():
            yield neg, value.replace("noaddedsugar", "no added sugar")
        # A comma inside a coordinated exclusion list does not restore positive polarity.
        tail = text[m.end():].lstrip()
        continuation = (neg and m[0] == "," and not re.match(
            r"(?:just|only|instead|i |can |give |make |want |get |prefer |please|any |the |with |\d)", tail)
            and re.search(r"\b(?:or|nor|and)\b", re.split(r"[;.!?]", tail, 1)[0]))
        neg, start = bool(continuation or _NEGATIVE.fullmatch(m[0])), m.end()
    if value := text[start:].strip():
        yield neg, value.replace("noaddedsugar", "no added sugar")


def _material(text):
    # Preserve modifiers after "with" even when the preceding clause described an intended use.
    text = re.sub(r"\bthat (?:comes?|goes?) in\b", " ", text)
    text = re.sub(r"\bcut (?:up )?into\b", "", text)
    text = re.sub(r"\bhome[ -]brand\b", "own brand", text)
    # The shopper will do the preparation. It is a use, not a form of the product.
    text = re.sub(r"\b(?:i can|i want to|to) (\w+) myself\b", r"for \1", text)
    text = re.sub(r"\b(?:people|we|aussies) (?:put|use|spread|serve|pour) (?:on|in|over)\b", "for", text)
    # Store location and "plain vanilla" describe a section and a flavour, respectively.
    text = re.sub(r"\bfrom (?:the )?(?:frozen )?(?:fruit|veg|dairy|bakery|freezer) (?:section|aisle)\b", "", text)
    text = re.sub(r"\bplain (?=vanilla\b)", "", text)
    text = re.sub(r"\bper[ -]?cent\b", "%", text)
    # Shape metaphors in descriptive clauses are soft clues, never standalone synonyms.
    if re.search(r"\b(?:little|small|big) (?:\w+ )?(?:bricks|blocks|discs|squares)\b", text):
        text = re.sub(r"\b(?:bricks|blocks|discs|squares)\b", "", text)
    text = re.sub(r"\bafter (\w+) to (\w+)(?: your| my)? (\w+)", r"\2 \3 for after \1", text)
    text = re.sub(r"\b(?:something )?to wash (?:my |your )?hair\b", "hair wash for", text)
    text = re.sub(r"\bcondition(?:ing)? hair\b", "hair conditioner", text)
    text = re.sub(r"\byou (?:pour|put|spread|serve|add)\b", "for ", text)
    core, _, use = text.replace(" to ", " for ", 1).partition(" for ")
    if core.startswith("for "):
        use, core = core[4:], ""
    clue = bool(re.search(r"\b(?:two|2|thick(?:er)?)\s+(?:layers?|coats?|coating)\b", core))
    core = re.sub(r"\b(?:two|2|thick(?:er)?)\s+(?:layers?|coats?|coating)\b", "double coat", core)
    core = re.sub(r"\b(?:washing[- ]up|washing) liquid\b(?=.*\bdishes\b)", "dishwashing liquid", core)
    core = re.sub(r"\brinse[ -]out cream\b", "creamy rinse out", core)
    core = re.sub(r"\b(?:multi[- ]grain)\b", "multigrain", core)
    core = re.sub(r"\b(?:layer of|layered)\b", "", core)
    words = {normal(w) for w in tokens(core) if w not in _FILLER and stem(w) not in _FILLER}
    return words, use, clue, core


def parse_query(query: str) -> dict:
    folded = _SPOKEN.sub(lambda match: _NUMBERS[match[1]] + " ", fold(query))
    folded = re.sub(r"\b(?:a|the) (kilo|kilogram|litre)\b", r"1 \1", folded)
    folded = re.sub(r"\btwin[- ]pack\b", "2 pack", folded)
    folded = re.sub(r"\b(?:gf|df|lf)\b", lambda m: {"gf": "gluten free", "df": "dairy free",
                                                "lf": "lactose free"}[m[0]], folded)
    folded = re.sub(r"\bwith in (?:the )?(?:bath|shower|kitchen)\b", "", folded)
    folded = re.sub(r"\b(?:you (?:have|eat|drink)|to go) with\b", "for", folded)
    # A leading minus is an exclusion. Preserve hyphens inside a name ("Weet-Bix").
    folded = re.sub(r"(?<!\S)-(?=[a-z])", "exclude ", folded)
    positive, negative, sizes, denied_sizes = [], [], [], []
    uses, spans, cores = [], [], []
    required, exclusions, choices = set(), [], []
    descriptive = False
    for neg, span in _clauses(folded):
        # "not multigrain in a 575 g pack" excludes a variant, while "not the
        # 575 g pack" excludes a size. Split only after a material modifier.
        # Leave coordinated size exclusions ("not 200g or 175g") together.
        match = _SIZE.search(span) if neg else None
        if match:
            prefix = span[:match.start()].strip()
            modifier = re.sub(r"\s+(?:in\s+)?(?:a|an|the)?\s*$", "", prefix)
            if _material(modifier)[0] and not re.search(r"\b(?:and|or|nor)$", prefix):
                pack = parse_pack(match[0], whole=True)
                sizes.append(pack)
                spans.append({"text": match[0], "excluded": False})
                span = (modifier + " " + span[match.end():]).strip()
        spans.append({"text": span, "excluded": neg})
        for match in _SIZE.finditer(span):
            (denied_sizes if neg else sizes).append(parse_pack(match[0], whole=True))
        text = _SIZE.sub(" ", span).strip()
        if not text:
            continue
        (negative if neg else positive).append(text)
        if neg:
            for part in re.split(r"\b(?:and|or|nor)\b", text):
                words, _, _, _ = _material(part)
                if words:
                    exclusions.append(words)
        else:
            words, use, clue, core = _material(text)
            cores.append(core)
            required |= words
            for a, b in re.findall(r"\b(\w+) or (\w+)\b", core):
                group = {normal(a), normal(b)}
                if group <= words and len(group) == 2:
                    choices.append(group)
                    required -= group
            descriptive |= clue
            if use:
                uses.append(use)
    text = " ".join(positive)
    words = tokens(text)
    claims = [c for c in CLAIMS if any(re.search(r"\b" + c + r"\b", part) for part in positive)]
    for claim in claims:
        required -= set(claim.split())
    invalid = ("unsupported multipack" if _MULTI.search(folded) else
               "multiple pack sizes" if len(set(sizes)) > 1 else
               "invalid pack size" if None in sizes + denied_sizes else None)
    return dict(grams=set(grams(tokens(" ".join(cores)))), size=sizes[0] if sizes else None, claims=claims, words=words,
                whole="".join(words), text=text, excluded=negative, exclusions=exclusions, required=required,
                uses=uses, spans=spans, choices=choices, descriptive=descriptive, invalid=invalid, denied_sizes=denied_sizes)


def concept_terms(concepts):
    terms = {}
    for c in concepts:
        for t in {squash(t) for t in (c["name"], *c["aliases"])}:
            terms[t] = c["id"] if terms.get(t, c["id"]) == c["id"] else None
    return terms


def _words(texts):
    return {normal(w) for text in texts if text for w in tokens(text)}


def _names(texts):
    return {stem(squash(t)) for t in texts if t}


@dataclass
class Profile:
    identity: set[str]
    brand: str
    own: set[str]
    types: set[str]
    descriptive: set[str]
    variant: set[str]
    context: set[str]


def identity_terms(p, generic):
    """Avoid promoting ordinary line names just because this snapshot has one seller."""
    names = [p["name"], *p["aliases"], *(s["title"] for s in p["listings"])]
    line = p.get("line")
    if line:
        names.append(f"{p['brand']} {line}")
        if _words([line]).difference(generic, _GENERIC):
            names.append(line)
    else:
        names.append(p["brand"])
    return {squash(n) for n in names if squash(n) not in generic and squash(n) not in _GENERIC}


class Index:
    """One set of searchable words per product, independent of the number of packs."""

    def __init__(self, products, concepts):
        self.products = {p["id"]: p for p in products}
        self.concepts = {c["id"]: c for c in concepts}
        self.terms = concept_terms(concepts)
        self.generic = self.terms.keys() | _words(t for c in concepts for t in [c["name"], *c["aliases"]])
        self.profiles = {}
        for pid, p in self.products.items():
            c = self.concepts[p["concept"]]
            own = [p["name"], p["brand"], p.get("line"), p.get("variant"), *p["aliases"],
                   *(x["title"] for x in p["listings"])]
            types = [c["name"], *c["aliases"]]
            clues = [c.get("description", ""), *c.get("uses", [])]
            variant = [p.get("variant")]
            self.profiles[pid] = Profile(
                identity_terms(p, self.generic), squash(p["brand"]), _words(own) | _names(own),
                _words(types) | _names(types), _words(clues), _words(variant) | _names(variant),
                _words([c.get("category"), c.get("subcategory")]))

    def hits(self, q):
        return _hits(q, {pid: p.identity for pid, p in self.profiles.items()})


def _hits(q, identities):
    return {pid: max(found, key=lambda t: (len(t), t)) for pid, names in identities.items()
            if (found := names & q["grams"])}


def direct_hits(q, products, generic):
    return _hits(q, {p["id"]: identity_terms(p, generic) for p in products})


def resolve(q, index, hits):
    """Resolve positive brand and type spans once, before limiting the candidate pool."""
    brand_terms = {p.brand for p in index.profiles.values()}
    brands = brand_terms & q["grams"]
    if not brands and "matching" in q["words"]:
        brands = brand_terms & set(grams(tokens(" ".join(q["uses"]))))
    named = index.terms.get(q["whole"])
    types = {t: index.terms[t] for t in q["grams"] & index.terms.keys() if index.terms[t]}
    # Longer phrases dominate their component alias ("full cream milk" vs "cream").
    matched = max(types, key=lambda t: (len(t), t), default=None)
    typed = types.get(matched) if matched and (named or matched not in _GENERIC and len(matched) >= 5) else None
    if typed and not named and (q["choices"] or any(
            (matched in profile.types or stem(matched) in profile.types) and index.products[pid]["concept"] != typed
            for pid, profile in index.profiles.items())):
        typed = None
    if typed and q["claims"] and not any(claim.replace(" ", "") in matched for claim in q["claims"]):
        typed = None
    variants = {pid for pid, p in index.profiles.items() if p.variant & q["required"]}
    return dict(brands=brands, named=named, typed=typed, matched=matched, variants=variants,
                use_words=_words(q["uses"]) - _FILLER)


def _unsupported(q, profile, direct):
    # Titles and identity fields substantiate modifiers. Concept text may explain a description,
    # but it cannot grant a label claim or erase an unknown word in a named request.
    missing = q["required"] - profile.own - profile.types
    if not direct or len(q["required"] & profile.descriptive) >= 2:
        missing -= profile.descriptive
    if not profile.variant or "original" in profile.variant:
        missing -= {"regular", "standard"}
    return missing


def fast_reason(q, index, hits, intent):
    if q["invalid"]:
        return q["invalid"]
    if q["descriptive"] or q["choices"]:
        return None
    if intent["named"] and not hits:
        return "named concept"
    if not hits:
        return None
    supported = [index.profiles[pid] for pid in hits if not _unsupported(q, index.profiles[pid], True)]
    if not supported:
        return None
    if q["size"] or q["claims"] or q["exclusions"] or q["denied_sizes"]:
        return "named identity with constraints"
    if any(q["required"] & p.variant for p in supported) or q["whole"] in hits.values():
        return "explicit identity"
    return None


def _reject(q, p, profile, intent, direct):
    if q["invalid"]:
        return q["invalid"]
    if any(not group & (profile.own | profile.types) for group in q["choices"]):
        return "unsupported alternatives"
    if len(intent["brands"]) > 1 and not q["choices"]:
        return "ambiguous brands"
    if intent["brands"] and profile.brand not in intent["brands"]:
        return "brand"
    if missing := [c for c in q["claims"] if c not in p["claims"]]:
        return f"no {', '.join(missing)} claim"
    for excluded in q["exclusions"]:
        if excluded <= profile.own | profile.types | _words(p["claims"]):
            return "excluded " + " ".join(sorted(excluded))
    if intent["typed"] and intent["typed"] != p["concept"]:
        return "product type"
    if missing := _unsupported(q, profile, direct):
        return "variant" if intent["variants"] else "unsupported " + " ".join(sorted(missing))
    if not q["required"] and not q["claims"] and not q["choices"]:
        if not q["uses"] or not _words(q["uses"]) & (profile.descriptive | profile.types | profile.context):
            return "no product type"
    if not direct and not q["claims"] and not q["uses"] and not q["choices"]:
        if q["required"] <= _GENERIC and not q["required"] & profile.types:
            return "generic modifier"
        if not (q["required"] & (profile.own | profile.types)) and len(q["required"]) < 2:
            return "no product type"
    return None


def decide(q, products, concepts, hits, lists, top_n, *, index=None, intent=None, timings=None):
    """Constrain every source, including independent branded matches, before truncation."""
    index = index or Index(products, concepts)
    intent = intent or resolve(q, index, hits)
    named = intent["named"]
    fused = dict(rrf({k: {pid: rank for pid, (rank, _) in v.items()} for k, v in lists.items()}))
    if hits:
        pool = set(hits)
    elif named:
        pool = {pid for pid, p in index.products.items() if p["concept"] == named}
    else:
        pool = {pid for k, ranks in lists.items() if k.startswith("concept") for pid in ranks}
        for pid, profile in index.profiles.items():
            # A name, type or strongly supported descriptive match may fall below the concept cut-off.
            if (intent["typed"] and index.products[pid]["concept"] == intent["typed"]
                    or profile.brand in intent["brands"]
                    or pid in fused and q["required"] & profile.own and not _unsupported(q, profile, False)):
                pool.add(pid)
    if timings is not None:
        start_filter = time.perf_counter()
    rejected, unresolved, kept = {}, {}, []
    for pid in sorted(pool):
        p, profile = index.products[pid], index.profiles[pid]
        reason = _reject(q, p, profile, intent, pid in hits)
        if missing := _unsupported(q, profile, pid in hits):
            unresolved[pid] = sorted(missing)
        packs = [x for x in p["listings"] if (x["quantity"], x["unit"]) not in q["denied_sizes"]
                 and q["size"] in (None, (x["quantity"], x["unit"]))]
        if reason or not packs:
            rejected[pid] = reason or "no listing of that size"
        else:
            kept.append((p, packs))
    # A use is soft evidence. When several product types survive, prefer a supported use
    # over a contradictory type (for example laundry detergent versus hand dishwashing).
    if q["required"] and intent["use_words"] and len({p["concept"] for p, _ in kept}) > 1:
        overlap = {p["concept"]: len(intent["use_words"] & index.profiles[p["id"]].descriptive) for p, _ in kept}
        best_use = max(overlap.values())
        rejected.update({p["id"]: "different intended use" for p, _ in kept if overlap[p["concept"]] < best_use})
        kept = [(p, packs) for p, packs in kept if overlap[p["concept"]] == best_use]
    if timings is not None:
        timings["filter_ms"] = round((time.perf_counter() - start_filter) * 1000, 3)
    kept.sort(key=lambda pair: (-len(hits.get(pair[0]["id"], "")), -fused.get(pair[0]["id"], 0.0),
                                pair[0].get("variant") is not None, pair[0]["name"], pair[0]["id"]))
    if kept:
        best = kept[0][0]
        profile = index.profiles[best["id"]]
        positive = (q["required"] & profile.variant or q["claims"] or
                    (len(hits) == 1 and not best.get("variant") and q["required"] - _words([best["brand"]]))
                    or squash(best["name"]) in q["grams"])
        certain = len(kept) == 1 and hits and positive and not (q["descriptive"] or q["exclusions"] or q["choices"])
        status = "exact" if certain else "candidates"
    else:
        status = ("no_matching_listing" if hits or intent["brands"] else "concept_only" if named and not pool
                  else "no_confirmed_match" if pool or q["invalid"] else "no_match")
    concept = {"id": named, "name": index.concepts[named]["name"]} if named else None
    results = [{"rank": rank, "product_id": p["id"], "concept_id": p["concept"], "name": p["name"], "brand": p["brand"],
                "variant": p.get("variant"),
                "listings": [{"retailer": x["retailer"], "retailer_item_id": x["item_id"], "title": x["title"],
                              "pack": {"quantity": x["quantity"], "unit": x["unit"]}} for x in packs]}
               for rank, (p, packs) in enumerate(kept[:top_n], 1)]
    return ({"status": status, "concept": concept, "results": results},
            {"exact_matches": hits, "named_concept": named, "rejected": rejected, "fused": fused,
             "unresolved": unresolved, "eligible": [p["id"] for p, _ in kept], "counts": {"before": len(pool), "eligible": len(kept), "returned": len(results)}})
