import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from threading import Barrier, Lock
from uuid import UUID

import httpx
import pytest

from card_models import CardCreate, CardUpdate, DetectedGame
from cards_repository import (
    CardIdempotencyConflictError,
    CardNotFoundError,
    CardsRepositoryRequestError,
    SupabaseCardsRepository,
)

USER_ID = UUID("c03d31fd-fe2e-45f8-8df3-fc6a1a4927bf")
CARD_ID = UUID("089c94e8-489a-4f87-a1ee-80f25c3f4b34")
ACCESS_TOKEN = "test-user-access-token"
CARD_PAYLOAD = {
    "detected_game": "One Piece",
    "card_name": "Roronoa Zoro",
    "set": "Romance Dawn",
    "card_number": "OP01-025",
    "rarity": "Rare",
    "condition_guess": "Near Mint",
    "suggested_price": "$8.00",
    "ebay_title": "Roronoa Zoro OP01-025",
    "ebay_description": "One Piece trading card.",
}
DATABASE_ROW = {
    "id": str(CARD_ID),
    "created_at": datetime(2026, 7, 1, tzinfo=UTC).isoformat(),
    "detected_game": CARD_PAYLOAD["detected_game"],
    "card_name": CARD_PAYLOAD["card_name"],
    "set_name": CARD_PAYLOAD["set"],
    "card_number": CARD_PAYLOAD["card_number"],
    "rarity": CARD_PAYLOAD["rarity"],
    "condition_guess": CARD_PAYLOAD["condition_guess"],
    "price_amount": 8,
    "currency": "USD",
    "status": "draft",
}


def test_repository_lists_only_authenticated_owner_cards() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["apikey"] == "test-publishable-key"
        assert request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"
        assert request.url.params["owner_id"] == f"eq.{USER_ID}"
        assert request.url.params["status"] == "neq.archived"
        assert request.url.params["order"] == "created_at.desc"
        assert request.url.params["limit"] == "50"
        return httpx.Response(200, json=[DATABASE_ROW])

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    cards = repository.list_cards(owner_id=USER_ID, access_token=ACCESS_TOKEN)

    assert len(cards) == 1
    assert cards[0].id == CARD_ID
    assert cards[0].set == CARD_PAYLOAD["set"]


@pytest.mark.parametrize(
    (
        "q",
        "set_name",
        "rarity",
        "detected_game",
        "expected_parameter",
        "expected_value",
    ),
    [
        (
            "Zoro",
            None,
            None,
            None,
            "or",
            "(card_name.ilike.*Zoro*,detected_game.ilike.*Zoro*)",
        ),
        (None, "Romance", None, None, "set_name", "ilike.*Romance*"),
        (None, None, "Rare", None, "rarity", "ilike.Rare"),
        (
            None,
            None,
            None,
            "One Piece",
            "detected_game",
            "eq.One Piece",
        ),
    ],
)
def test_repository_applies_inventory_search_filters(
    q: str | None,
    set_name: str | None,
    rarity: str | None,
    detected_game: DetectedGame | None,
    expected_parameter: str,
    expected_value: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["owner_id"] == f"eq.{USER_ID}"
        assert request.url.params["status"] == "neq.archived"
        assert request.url.params[expected_parameter] == expected_value
        return httpx.Response(200, json=[DATABASE_ROW])

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    cards = repository.list_cards(
        owner_id=USER_ID,
        access_token=ACCESS_TOKEN,
        q=q,
        set_name=set_name,
        rarity=rarity,
        detected_game=detected_game,
    )

    assert len(cards) == 1


def test_repository_includes_archived_only_when_requested() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["owner_id"] == f"eq.{USER_ID}"
        assert request.url.params["status"] == "eq.archived"
        assert request.url.params["limit"] == "10"
        return httpx.Response(
            200,
            json=[{**DATABASE_ROW, "status": "archived"}],
        )

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    cards = repository.list_cards(
        owner_id=USER_ID,
        access_token=ACCESS_TOKEN,
        status="archived",
        limit=10,
    )

    assert cards[0].status == "archived"


def test_repository_attaches_owner_to_created_card() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"
        assert request.headers["prefer"] == "return=representation"

        payload = json.loads(request.content)
        assert payload["owner_id"] == str(USER_ID)
        assert payload["detected_game"] == CARD_PAYLOAD["detected_game"]
        assert payload["set_name"] == CARD_PAYLOAD["set"]
        assert payload["price_amount"] is None
        assert payload["currency"] == "USD"
        assert payload["status"] == "draft"
        assert "suggested_price" not in payload
        assert "ebay_title" not in payload
        assert "ebay_description" not in payload
        assert "owner_id" not in CARD_PAYLOAD
        return httpx.Response(201, json=[DATABASE_ROW])

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    card = repository.create_card(
        owner_id=USER_ID,
        access_token=ACCESS_TOKEN,
        card=CardCreate.model_validate(CARD_PAYLOAD),
    )

    assert card.id == CARD_ID


def test_repository_reuses_existing_card_for_save_idempotency_key() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        assert request.method == "GET"
        assert request.url.params["owner_id"] == f"eq.{USER_ID}"
        assert request.url.params["save_idempotency_key"] == "eq.bulk-parent-0"
        return httpx.Response(200, json=[{**DATABASE_ROW, "save_request_sha256": "a" * 64}])

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    card = repository.create_card(
        owner_id=USER_ID,
        access_token=ACCESS_TOKEN,
        card=CardCreate.model_validate(CARD_PAYLOAD),
        save_idempotency_key="bulk-parent-0",
        save_request_sha256="a" * 64,
    )

    assert card.id == CARD_ID
    assert calls == ["GET"]


def test_concurrent_save_requests_create_only_one_card() -> None:
    lock = Lock()
    initial_reads = Barrier(2)
    rows: list[dict[str, object]] = []
    reads = [0]
    created = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            with lock:
                row = rows[0] if rows else None
                reads[0] += 1
                synchronize = row is None and reads[0] <= 2
            if synchronize:
                initial_reads.wait(timeout=5)
            return httpx.Response(200, json=[row] if row is not None else [])
        assert request.method == "POST"
        with lock:
            if rows:
                return httpx.Response(409, json={"code": "23505"})
            row = {**DATABASE_ROW, "save_request_sha256": "a" * 64}
            rows.append(row)
            created[0] += 1
            return httpx.Response(201, json=[row])

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    def save() -> tuple[UUID, bool]:
        card, created = repository.create_card_with_state(
            owner_id=USER_ID,
            access_token=ACCESS_TOKEN,
            card=CardCreate.model_validate(CARD_PAYLOAD),
            save_idempotency_key="bulk-save-concurrent",
            save_request_sha256="a" * 64,
        )
        return card.id, created

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _index: save(), range(2)))
    assert outcomes == [(CARD_ID, True), (CARD_ID, False)] or outcomes == [
        (CARD_ID, False), (CARD_ID, True)
    ]
    assert created[0] == 1
    with pytest.raises(CardIdempotencyConflictError):
        repository.create_card_with_state(
            owner_id=USER_ID,
            access_token=ACCESS_TOKEN,
            card=CardCreate.model_validate(CARD_PAYLOAD),
            save_idempotency_key="bulk-save-concurrent",
            save_request_sha256="b" * 64,
        )


def test_repository_preserves_upstream_http_status_for_diagnostics() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": "42703"})

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(CardsRepositoryRequestError, match="HTTP 400"):
        repository.get_by_save_idempotency_key(
            owner_id=USER_ID,
            access_token=ACCESS_TOKEN,
            save_idempotency_key="bulk-parent-0",
        )


def test_repository_updates_only_authenticated_owner_cards() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PATCH"
        assert request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"
        assert request.headers["prefer"] == "return=representation"
        assert request.url.params["id"] == f"eq.{CARD_ID}"
        assert request.url.params["owner_id"] == f"eq.{USER_ID}"

        payload = json.loads(request.content)
        assert payload == {
            "detected_game": "Pokemon",
            "card_name": "Updated Zoro",
            "price_amount": 12.5,
            "currency": "USD",
            "status": "active",
        }
        return httpx.Response(
            200,
            json=[
                {
                    **DATABASE_ROW,
                    "detected_game": "Pokemon",
                    "card_name": "Updated Zoro",
                    "price_amount": 12.5,
                    "status": "active",
                }
            ],
        )

    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(handler),
    )

    card = repository.update_card(
        owner_id=USER_ID,
        access_token=ACCESS_TOKEN,
        card_id=CARD_ID,
        card_update=CardUpdate.model_validate(
            {
                "detected_game": "Pokemon",
                "card_name": "Updated Zoro",
                "price_amount": "12.50",
                "currency": "usd",
                "status": "active",
            }
        ),
    )

    assert card.card_name == "Updated Zoro"
    assert card.detected_game == "Pokemon"
    assert card.price_amount == Decimal("12.5")
    assert card.status == "active"


def test_repository_defaults_legacy_card_rows_to_unknown_game() -> None:
    legacy_row = {key: value for key, value in DATABASE_ROW.items() if key != "detected_game"}
    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=[legacy_row])
        ),
    )

    cards = repository.list_cards(owner_id=USER_ID, access_token=ACCESS_TOKEN)

    assert cards[0].detected_game == "Unknown"


def test_repository_raises_not_found_when_update_matches_no_rows() -> None:
    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=[])),
    )

    with pytest.raises(CardNotFoundError):
        repository.update_card(
            owner_id=USER_ID,
            access_token=ACCESS_TOKEN,
            card_id=CARD_ID,
            card_update=CardUpdate.model_validate({"card_name": "Missing card"}),
        )


def test_repository_delete_raises_not_found_when_delete_matches_no_rows() -> None:
    repository = SupabaseCardsRepository(
        supabase_url="https://test-project.supabase.co",
        publishable_key="test-publishable-key",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=[])),
    )

    with pytest.raises(CardNotFoundError):
        repository.delete_card(
            owner_id=USER_ID,
            access_token=ACCESS_TOKEN,
            card_id=CARD_ID,
        )
