from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import httpx

from card_models import CardCreate, CardResponse, CardUpdate, ConditionAssessment
from justtcg_pricing import JustTCGPricing
from listing_repository import ListingCardContext


def card(game: str = "One Piece") -> ListingCardContext:
    return ListingCardContext(
        card_id=UUID(int=1),
        detected_game=game,
        card_name="Luffy",
        set_name="Romance Dawn",
        card_number="OP01-001",
        rarity="Rare",
        condition_guess="Near Mint",
        price_amount=None,
        currency="USD",
    )


def response(variants: list[dict[str, object]]) -> dict[str, object]:
    return {
        "data": [
            {
                "game": "One Piece Card Game",
                "name": "Luffy",
                "set_name": "Romance Dawn",
                "number": "OP01-001",
                "variants": variants,
            }
        ],
        "meta": {"hasMore": False},
    }


def variant(identifier: str = "variant-1") -> dict[str, object]:
    return {
        "uuid": identifier,
        "condition": "Near Mint",
        "printing": "Normal",
        "price": 12.5,
        "priceStatus": "current",
        "lastUpdated": 1795000000,
    }


def test_justtcg_exact_match_and_cached_deduplication() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=response([variant()]))

    pricing = JustTCGPricing(
        api_key="test-only", enabled=True, transport=httpx.MockTransport(handler)
    )
    first = pricing.lookup(card())
    second = pricing.lookup(card())
    assert first.status == second.status == "available"
    assert len(requests) == 1
    assert requests[0].headers["x-api-key"] == "test-only"
    assert "OP01-001" in str(requests[0].url)
    assert "include_statistics" not in requests[0].url.params
    assert first.variants[0].price_amount == Decimal("12.5")
    assert first.variants[0].price_kind == "provider_reported_market"


def test_justtcg_ambiguity_and_unmatched_fail_closed() -> None:
    pricing = JustTCGPricing(
        api_key="test-only",
        enabled=True,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=response([variant(), variant("variant-2")]),
            )
        ),
    )
    result = pricing.lookup(card())
    assert result.status == "ambiguous"
    assert len(result.variants) == 2
    assert JustTCGPricing(api_key="", enabled=False).lookup(card()).status == "unconfigured"
    assert JustTCGPricing(api_key="test", enabled=False).lookup(card()).status == "unconfigured"


def test_justtcg_rejects_wrong_condition_and_set() -> None:
    wrong_condition = variant()
    wrong_condition["condition"] = "Lightly Played"
    pricing = JustTCGPricing(
        api_key="test",
        enabled=True,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=response([wrong_condition]),
            )
        ),
    )
    assert pricing.lookup(card()).status == "unmatched"
    wrong_set = response([variant()])
    wrong_set["data"][0]["set_name"] = "Another Set"
    pricing2 = JustTCGPricing(
        api_key="test",
        enabled=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=wrong_set)),
    )
    assert pricing2.lookup(card()).status == "unmatched"


def test_pokemon_number_padding_matches_without_changing_set_or_identity() -> None:
    pokemon = replace(
        card("Pokemon"), card_name="Pikachu", set_name="Base Set", card_number="58/102"
    )
    payload = {
        "data": [{
            "game": "Pokemon", "name": "Pikachu", "set_name": "Base Set",
            "number": "058/102", "variants": [variant()],
        }],
        "meta": {"hasMore": False},
    }
    pricing = JustTCGPricing(
        api_key="test", enabled=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
    )
    assert pricing.lookup(pokemon).status == "available"


def test_laboon_is_not_matched_to_ryuma_card_number() -> None:
    laboon = replace(card(), card_name="Laboon", set_name="Adventure on Kami's Island")
    payload = {
        "data": [{
            "game": "One Piece Card Game", "name": "Laboon",
            "set_name": "Adventure on Kami's Island", "number": "OP15-035",
            "variants": [variant()],
        }],
        "meta": {"hasMore": False},
    }
    pricing = JustTCGPricing(
        api_key="test", enabled=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
    )
    assert pricing.lookup(replace(laboon, card_number="OP15-036")).status == "unmatched"


def test_justtcg_rate_limit_and_provider_failure() -> None:
    limited = JustTCGPricing(
        api_key="test",
        enabled=True,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "60"})
        ),
    )
    assert limited.lookup(card()).status == "rate_limited"
    failed = JustTCGPricing(
        api_key="test",
        enabled=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    assert failed.lookup(card()).status == "provider_error"
    invalid_key = JustTCGPricing(
        api_key="test",
        enabled=True,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"code": "INVALID_API_KEY"})
        ),
    )
    assert invalid_key.lookup(card()).status == "provider_error"


def test_original_felix_assessment_survives_manual_condition_edit() -> None:
    assessment = ConditionAssessment(
        category="Near Mint",
        confidence="low",
        evidence="Front corners visible; back unseen.",
        model_version="test-model/v2",
        assessed_at=datetime.now(UTC),
    )
    card_create = CardCreate(
        detected_game="Pokemon",
        card_name="Test Card",
        set="Test Set",
        card_number="001",
        rarity="Rare",
        condition_guess="Lightly Played",
        ebay_title="Test Card",
        ebay_description="Review card",
        condition_assessment=assessment,
    )
    payload = card_create.to_database_payload(UUID(int=1))
    assert payload["condition_guess"] == "Lightly Played"
    assert isinstance(payload["condition_assessment"], dict)
    assert payload["condition_assessment"]["category"] == "Near Mint"
    saved = CardResponse.from_database_row(
        {
            "id": str(UUID(int=2)),
            "created_at": datetime.now(UTC).isoformat(),
            "detected_game": "Pokemon",
            "card_name": "Test Card",
            "set_name": "Test Set",
            "card_number": "001",
            "rarity": "Rare",
            "condition_guess": "Lightly Played",
            "condition_assessment": payload["condition_assessment"],
        }
    )
    assert saved.condition_assessment == assessment
    assert "condition_assessment" not in CardUpdate(condition_guess="Damaged").to_database_payload()
