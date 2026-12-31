"""Step 3.2.1 constraints with a competing, fully populated offline pool."""
import copy
import datetime
import tomllib

import pytest

from shopping_assistant.retrieval import load_catalogue
from shopping_assistant.retrieval_au import (
    LISTINGS_PATH, concept_terms, decide, direct_hits, load_batch, parse_query, validate_batch,
)

<<<<<<< HEAD
=======
from private_inputs import require_inputs

require_inputs()

>>>>>>> 4eb8c2b5a1ad2a29455d48d38e8ff326d9cb4fb3
CONCEPTS = load_catalogue()
RAW = tomllib.loads(LISTINGS_PATH.read_text(encoding="utf-8"))["products"]
STARTER = load_batch()


def fixture(pid, concept, name, line, variant, pack, number, claims=()):
    return dict(id=pid, concept=concept, name=name, brand=name.split()[0], line=line, variant=variant,
                claims=list(claims), listings=[dict(retailer="coles", item_id=str(number), title=name,
                pack=pack, supplied_on=datetime.date(2026, 1, 1), url=f"https://www.coles.com.au/product/test-{number}")])


# Synthetic evidence only. Deliberate collisions across brands, lines and packs.
EXTRA = [
    fixture("white", "paper-towels", "Example White Paper Towel", "Paper Towel", "White", "2 pack", 101),
    fixture("green", "paper-towels", "Mock Recycled Paper Towel", "Paper Towel", "Recycled", "2 pack", 102),
    fixture("regular", "full-cream-milk", "Sample Full Cream Milk", "Full Cream Milk", None, "1L", 103),
    fixture("lf", "lactose-free-milk", "Coles Lactose Free Full Cream Milk", "Full Cream Milk",
            "Lactose Free", "1L", 104, ["lactose free"]),
    fixture("wash", "shampoo", "Sample Daily Care Shampoo", "Shampoo", "Daily Care", "320mL", 105),
    fixture("rinse", "hair-conditioner", "Sample Daily Care Conditioner", "Conditioner", "Daily Care", "320mL", 106),
    fixture("jasmine", "jasmine-rice", "Coles Jasmine Rice", "Jasmine Rice", None, "5kg", 107),
    fixture("basmati", "basmati-rice", "Coles Basmati Rice", "Basmati Rice", None, "5kg", 108),
    fixture("sink", "dishwashing-liquid", "Example Lemon Dishwashing Liquid", "Dishwashing Liquid", "Lemon", "1L", 109),
    fixture("washer", "laundry-liquid", "Mock Laundry Liquid", "Laundry Liquid", None, "1L", 110),
    fixture("dishwasher", "dishwasher-tablets", "Mock Dishwasher Tablets", "Dishwasher Tablets", None, "20 pack", 111),
    fixture("dairy", "tasty-cheese-block", "Mock Cheese Tasty Block", "Cheese", "Tasty Block", "250g", 112),
    fixture("ice", "vanilla-ice-cream", "Invented Original Vanilla Ice Cream", "Original", "Vanilla", "2L", 113),
]
EXPANDED = STARTER + validate_batch(EXTRA)


def choose(query, products=EXPANDED):
    q = parse_query(query)
    hits = direct_hits(q, products, concept_terms(CONCEPTS))
    ranks = {p["id"]: (n, 1 / n) for n, p in enumerate(reversed(products), 1)}
    out, debug = decide(q, products, CONCEPTS, hits, {"concept_semantic": ranks, "branded_keyword": ranks}, 10)
    return out, [row["product_id"] for row in out["results"]], debug


@pytest.mark.parametrize("query", [
    "Tim Tams without caramel", "Tim Tams anything but caramel", "Tim Tams except caramel",
    "Tim Tams, no caramel", "Tim Tam NOT caramel", "Tim Tam minus caramel",
])
def test_exclusions(query):
    out, ids, _ = choose(query)
    assert set(ids) == {"tim-tam-double-coat", "tim-tam-original"}
    assert out["status"] == "candidates"


@pytest.mark.parametrize("query", [
    "Tim Tam Raspberry 175g", "Tim Tam Dark Mint", "Oatly Organic 1L", "Oatly Light 1L", "Oatly Original 1L",
    "Oatly chocolate milk", "Oatly 2 x 1L", "Oatly 2×1L", "Oatly 1L x 2", "Oatly 1L or 2L",
    "Vegemite reduced salt 380g", "Vegemite 40% Salt Reduced 999g", "printer paper", "AA batteries",
    "milk for coffee without dairy", "Coles full cream milk", "Tim Tam Caramel, not caramel",
    "Example chocolate paper towel", "Example paper towel 2L", "Mock cheese raspberry", "Oatly 0.1ml",
])
def test_no_incompatible_substitutes_even_with_high_scoring_neighbours(query):
    out, ids, _ = choose(query)
    assert not ids and out["status"] in ("no_matching_listing", "no_confirmed_match", "no_match")


@pytest.mark.parametrize("query, expected, listing", [
    ("Tim Tam Double Coat, not Original", "tim-tam-double-coat", "7029292"),
    ("Tim Tam caramel 175g", "tim-tam-caramel", "8655375"),
    ("Timtams with two layers of chocolate", "tim-tam-double-coat", "7029292"),
    ("that black spread for toast with less salt", "vegemite-40-salt-reduced", "3741980"),
    ("gluten free Vegemite 235g", "vegemite-gluten-free", "3447643"),
    ("Weet Bix 1,200g", "weet-bix", "9393015"), ("Weet-Bix 1.2 kg", "weet-bix", "9393015"),
    ("Example Paper Towel White 2 pack", "white", "101"), ("lactose free milk for my latte", "lf", "104"),
    ("full cream milk, not lactose free", "regular", "103"), ("Sample Daily Care shampoo 320 mL", "wash", "105"),
    ("Sample Daily Care conditioner 320 mL", "rinse", "106"), ("Coles jasmine rice 5kg", "jasmine", "107"),
    ("washing up liquid for dishes by hand", "sink", "109"), ("Tim Tam Original", "tim-tam-original", "329607"),
])
def test_supported_alternatives_survive(query, expected, listing):
    out, ids, _ = choose(query)
    assert ids == [expected]
    assert [s["retailer_item_id"] for s in out["results"][0]["listings"]] == [listing]
    if query == "Tim Tam caramel 175g":
        assert out["status"] == "exact"


def test_claim_polarity_and_family():
    _, ids, _ = choose("Vegemite, not the gluten-free one")
    assert set(ids) == {"vegemite-spread", "vegemite-40-salt-reduced"}
    assert choose("Vegemite without gluten")[1] == ["vegemite-gluten-free"]
    assert choose("Tim Tams with caramel, not original")[1] == ["tim-tam-caramel"]
    assert choose("Tim Tams without caramel or double coat")[1] == ["tim-tam-original"]


@pytest.mark.parametrize("query", ["original", "cheese", "Tim Tam 175g", "2 pack", "1l", "Coles"])
def test_broad_words_and_sizes_do_not_prove_identity(query):
    assert choose(query)[0]["status"] != "exact"


def test_evidence_attaches_to_each_pack():
    with pytest.raises(ValueError):
        validate_batch([RAW[0] | {"name": "Vegemite Phantom Edition"}])
    p = copy.deepcopy(RAW[2])
    p["listings"].append(RAW[0]["listings"][0])
    with pytest.raises(ValueError):
        validate_batch([p])
    p = copy.deepcopy(EXTRA[0])
    p["name"] = "Example Paper Towel White"
    assert validate_batch([p])
    p["listings"][0]["title"] = "Example Whiteboard Paper Towel"
    with pytest.raises(ValueError):
        validate_batch([p])


@pytest.mark.parametrize("query, expected", [
    ("shampoo, skip Dove", {"wash"}),
    ("Coles rice, jasmine or basmati", {"jasmine", "basmati"}),
    ("leave out jasmine, Coles rice", {"basmati"}),
    ("paper towels, anything other than Example", {"green"}),
    ("Mock laundry liquid one litre", {"washer"}),
    ("rice for my dinner, not basmati", {"jasmine"}),
    ("liquid detergent for washing clothes", {"washer"}),
    ("Weet-Bix not 575g", {"weet-bix"}),
    ("Tim Tam, leave the caramel off the list", {"tim-tam-original", "tim-tam-double-coat"}),
])
def test_spoken_constraints(query, expected):
    assert set(choose(query)[1]) == expected


def test_pack_and_label_negation_are_removed_before_retrieval():
    q = parse_query("biscuits, anything but caramel, not 175g")
    assert q["text"] == "biscuits" and q["denied_sizes"] == [(175, "g")]
    assert "caramel" not in q["grams"]
    assert parse_query("Half a kilo of lentils")["size"] == (500, "g")
    assert not parse_query("spread other than gluten free")["claims"]
    assert parse_query("sauce without gluten")["claims"] == ["gluten free"]


@pytest.mark.parametrize("query", [
    "No original, double coat or caramel Tim Tams",
    "Tim Tams but no original, double coat or caramel",
    "Tim Tams without Double Coat, Original or Caramel",
    "Tim Tam except Original, Caramel and Double Coat",
])
def test_coordinated_exclusion_names_every_variant(query):
    assert choose(query)[1] == []


def test_alternative_brand_and_shorthand_claims():
    assert choose("GF Vegemite 235g")[1] == ["vegemite-gluten-free"]
    assert "vegemite-gluten-free" not in choose("Vegemite except GF")[1]
    assert choose("Example white paper towel twin pack")[1] == ["white"]
    assert choose("Dairy free milk")[1] == []
    assert choose("LF milk")[1] == ["lf"]


def test_regular_listing_cannot_absorb_a_separately_labelled_variant():
    p = copy.deepcopy(RAW[0])
    p["listings"].append(RAW[2]["listings"][0])
    with pytest.raises(ValueError, match="labelled variant"):
        validate_batch([p])
    regular = fixture("regular", "shampoo", "Example Shampoo", "Shampoo", None, "100mL", 500)
    other = fixture("gentle", "shampoo", "Example Gentle Shampoo", "Shampoo", "Gentle", "100mL", 501)
    regular["listings"][0]["title"] = "Example Gentle Shampoo"
    with pytest.raises(ValueError, match="names the variant"):
        validate_batch([regular, other])


def test_location_clue_does_not_force_a_different_food():
    assert parse_query("mango chunks from the frozen fruit section")["required"] == {"mango", "chunk"}
    assert choose("plain vanilla ice cream for spiders")[1] == ["ice"]


@pytest.mark.parametrize("query, eligible", [
    ("Tim Tams apart from double coat", {"tim-tam-original", "tim-tam-caramel"}),
    ("Tim Tams, don't want caramel", {"tim-tam-original", "tim-tam-double-coat"}),
    ("Vegemite in 235 gram jars", {"vegemite-gluten-free", "vegemite-40-salt-reduced"}),
    ("Sample Daily Care shampoo, don't need conditioner", {"wash"}),
    ("Which brands of full cream milk come in 1 litre bottles, not lactose free?", {"regular"}),
    ("Which brands of full cream milk come in 5 litre bottles?", set()),
    ("Coles home brand jasmine rice", {"jasmine"}),
    ("Sample shampoo in raspberry, don't need conditioner", set()),
])
def test_conversational_fillers_keep_material_clues(query, eligible):
    assert set(choose(query)[1]) == eligible


def test_preparation_is_a_use_clue():
    assert parse_query("cheese I can grate myself")["uses"] == ["grate"]
