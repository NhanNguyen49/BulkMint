import os
from functools import lru_cache
from uuid import UUID

import httpx
from pydantic import ValidationError

from card_models import (
    CardCreate,
    CardResponse,
    CardStatus,
    CardUpdate,
    DetectedGame,
)

CARD_COLUMNS = ",".join(
    (
        "id",
        "created_at",
        "detected_game",
        "card_name",
        "set_name",
        "card_number",
        "rarity",
        "condition_guess",
        "condition_assessment",
        "price_amount",
        "currency",
        "status",
        "save_request_sha256",
    )
)


class CardsRepositoryConfigurationError(RuntimeError):
    """Raised when the Supabase Data API configuration is incomplete."""


class CardsRepositoryError(RuntimeError):
    """Raised when Supabase cannot complete or validate a cards operation."""


class CardsRepositoryRequestError(CardsRepositoryError):
    """Raised when Supabase rejects a cards request with an HTTP status."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"Supabase cards request failed (HTTP {status_code})")


class CardNotFoundError(CardsRepositoryError):
    """Raised when the requested card is missing or not owned by the caller."""


class CardIdempotencyConflictError(CardsRepositoryError):
    """A save key was previously used with another payload."""


class SupabaseCardsRepository:
    def __init__(
        self,
        *,
        supabase_url: str,
        publishable_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.supabase_url = supabase_url.rstrip("/")
        self.publishable_key = publishable_key
        self.transport = transport

    @classmethod
    def from_environment(cls) -> "SupabaseCardsRepository":
        supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
        publishable_key = os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv(
            "SUPABASE_ANON_KEY", ""
        )

        if not supabase_url:
            raise CardsRepositoryConfigurationError("SUPABASE_URL is required")
        if not publishable_key:
            raise CardsRepositoryConfigurationError(
                "SUPABASE_PUBLISHABLE_KEY or SUPABASE_ANON_KEY is required"
            )

        return cls(
            supabase_url=supabase_url,
            publishable_key=publishable_key,
        )

    def list_cards(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        q: str | None = None,
        status: CardStatus | None = None,
        set_name: str | None = None,
        rarity: str | None = None,
        detected_game: DetectedGame | None = None,
        limit: int = 50,
    ) -> list[CardResponse]:
        params = {
            "select": CARD_COLUMNS,
            "owner_id": f"eq.{owner_id}",
            "status": f"eq.{status}" if status is not None else "neq.archived",
            "order": "created_at.desc",
            "limit": str(limit),
        }
        if q is not None:
            escaped_query = self._escape_like_pattern(q)
            params["or"] = (
                f"(card_name.ilike.*{escaped_query}*,"
                f"detected_game.ilike.*{escaped_query}*)"
            )
        if set_name is not None:
            params["set_name"] = f"ilike.*{self._escape_like_pattern(set_name)}*"
        if rarity is not None:
            params["rarity"] = f"ilike.{self._escape_like_pattern(rarity)}"
        if detected_game is not None:
            params["detected_game"] = f"eq.{detected_game}"

        response = self._request(
            "GET",
            "/rest/v1/cards",
            access_token=access_token,
            params=params,
        )
        return self._parse_rows(response)

    def create_card(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card: CardCreate,
        save_idempotency_key: str | None = None,
        save_request_sha256: str | None = None,
    ) -> CardResponse:
        card_response, _created = self.create_card_with_state(
            owner_id=owner_id,
            access_token=access_token,
            card=card,
            save_idempotency_key=save_idempotency_key,
            save_request_sha256=save_request_sha256,
        )
        return card_response

    def create_card_with_state(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card: CardCreate,
        save_idempotency_key: str | None,
        save_request_sha256: str | None,
    ) -> tuple[CardResponse, bool]:
        if save_idempotency_key:
            existing = self.get_by_save_idempotency_key(
                owner_id=owner_id,
                access_token=access_token,
                save_idempotency_key=save_idempotency_key,
            )
            if existing is not None:
                self._check_save_fingerprint(existing, save_request_sha256)
                return existing, False
        payload = card.to_database_payload(owner_id)
        if save_idempotency_key:
            payload["save_idempotency_key"] = save_idempotency_key
            payload["save_request_sha256"] = save_request_sha256
        try:
            response = self._request(
                "POST",
                "/rest/v1/cards",
                access_token=access_token,
                headers={"Prefer": "return=representation"},
                json=payload,
                params={"select": CARD_COLUMNS},
            )
        except CardsRepositoryError:
            if save_idempotency_key:
                existing = self.get_by_save_idempotency_key(
                    owner_id=owner_id,
                    access_token=access_token,
                    save_idempotency_key=save_idempotency_key,
                )
                if existing is not None:
                    self._check_save_fingerprint(existing, save_request_sha256)
                    return existing, False
            raise
        rows = self._parse_rows(response)
        if len(rows) != 1:
            raise CardsRepositoryError("Supabase did not return exactly one created card")

        return rows[0], True

    @staticmethod
    def _check_save_fingerprint(existing: CardResponse, expected: str | None) -> None:
        if expected is None or existing.save_request_sha256 != expected:
            raise CardIdempotencyConflictError("Idempotency key belongs to a different save")

    def get_by_save_idempotency_key(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        save_idempotency_key: str,
    ) -> CardResponse | None:
        response = self._request(
            "GET",
            "/rest/v1/cards",
            access_token=access_token,
            params={
                "select": CARD_COLUMNS,
                "owner_id": f"eq.{owner_id}",
                "save_idempotency_key": f"eq.{save_idempotency_key}",
                "limit": "1",
            },
        )
        rows = self._parse_rows(response)
        return rows[0] if rows else None

    def delete_card(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card_id: UUID,
    ) -> None:
        response = self._request(
            "DELETE",
            "/rest/v1/cards",
            access_token=access_token,
            headers={"Prefer": "return=representation"},
            params={
                "id": f"eq.{card_id}",
                "owner_id": f"eq.{owner_id}",
                "select": "id",
            },
        )
        try:
            body = response.json()
        except ValueError as error:
            raise CardsRepositoryError("Supabase returned an invalid delete response") from error

        if not isinstance(body, list):
            raise CardsRepositoryError("Supabase returned an invalid delete response")
        if not body:
            raise CardNotFoundError("Card not found")
        if len(body) != 1:
            raise CardsRepositoryError("Supabase did not delete exactly one card")

    def update_card(
        self,
        *,
        owner_id: UUID,
        access_token: str,
        card_id: UUID,
        card_update: CardUpdate,
    ) -> CardResponse:
        response = self._request(
            "PATCH",
            "/rest/v1/cards",
            access_token=access_token,
            headers={"Prefer": "return=representation"},
            params={
                "id": f"eq.{card_id}",
                "owner_id": f"eq.{owner_id}",
                "select": CARD_COLUMNS,
            },
            json=card_update.to_database_payload(),
        )
        rows = self._parse_rows(response)
        if not rows:
            raise CardNotFoundError("Card not found")
        if len(rows) != 1:
            raise CardsRepositoryError("Supabase did not return exactly one updated card")

        return rows[0]

    def _request(
        self,
        method: str,
        path: str,
        *,
        access_token: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        json: dict[str, object] | None = None,
    ) -> httpx.Response:
        request_headers = {
            "apikey": self.publishable_key,
            "Authorization": f"Bearer {access_token}",
            **(headers or {}),
        }

        try:
            with httpx.Client(
                base_url=self.supabase_url,
                timeout=10,
                transport=self.transport,
            ) as client:
                response = client.request(
                    method,
                    path,
                    headers=request_headers,
                    params=params,
                    json=json,
                )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise CardsRepositoryRequestError(error.response.status_code) from error
        except httpx.HTTPError as error:
            raise CardsRepositoryError("Supabase cards request failed") from error

        return response

    @staticmethod
    def _parse_rows(response: httpx.Response) -> list[CardResponse]:
        try:
            body = response.json()
            if not isinstance(body, list):
                raise ValueError("Supabase cards response is not a list")

            return [CardResponse.from_database_row(row) for row in body]
        except (ValueError, ValidationError) as error:
            raise CardsRepositoryError("Supabase returned an invalid cards response") from error

    @staticmethod
    def _escape_like_pattern(value: str) -> str:
        return (
            value.replace("\\", "\\\\")
            .replace("*", "\\*")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )


@lru_cache
def get_cards_repository() -> SupabaseCardsRepository:
    return SupabaseCardsRepository.from_environment()
