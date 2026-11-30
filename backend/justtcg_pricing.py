"""Conservative JustTCG lookup; provider reports market prices, not sold transactions."""

import os
import re
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict

from listing_repository import ListingCardContext

SOURCE = "JustTCG"
API_URL = "https://api.justtcg.com/v1/cards"


class MarketVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    card_name: str
    set_name: str
    card_number: str
    condition: str
    printing: str
    language: str
    price_amount: Decimal
    currency: Literal["USD"] = "USD"
    source: Literal["JustTCG"] = "JustTCG"
    price_kind: Literal["provider_reported_market"] = "provider_reported_market"
    observed_at: datetime
    retrieved_at: datetime


class MarketLookup(BaseModel):
    status: Literal[
        "available",
        "unconfigured",
        "unsupported",
        "unmatched",
        "ambiguous",
        "rate_limited",
        "provider_error",
    ]
    variants: list[MarketVariant] = []
    message: str


def _key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


def _number_key(value: str | None) -> tuple[str, ...]:
    """Ignore display padding while preserving the order of card-number parts."""
    parts = re.findall(r"[a-z]+|\d+", (value or "").casefold())
    return tuple(str(int(part)) if part.isdigit() else part for part in parts)


class JustTCGPricing:
    def __init__(
        self,
        *,
        api_key: str,
        enabled: bool,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.enabled = enabled
        self.transport = transport
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str, str, str], tuple[float, MarketLookup]] = {}
        self._next_request_at = 0.0
        self._request_times: list[float] = []
        self._daily_usage: dict[str, int] = {}
        self._monthly_usage: dict[str, int] = {}

    def lookup(self, card: ListingCardContext) -> MarketLookup:
        if card.detected_game not in ("Pokemon", "One Piece"):
            return MarketLookup(
                status="unsupported", message="Rocket supports Pokémon and One Piece."
            )
        if not self.api_key or not self.enabled:
            return MarketLookup(
                status="unconfigured",
                message="Market pricing is not enabled. Enter an asking price manually.",
            )
        if not card.card_name or not card.set_name or not card.card_number:
            return MarketLookup(
                status="unmatched",
                message="Name, set, and number are required for a safe price match.",
            )
        cache_key = (
            _key(card.detected_game),
            _key(card.card_name),
            _key(card.set_name),
            _key(card.card_number),
        )
        with self._lock:
            cached = self._cache.get(cache_key)
            now = time.monotonic()
            if cached and cached[0] > now:
                return cached[1]
            # Fail quickly instead of waiting on the request thread. The lock also
            # deduplicates concurrent identical lookups within this process.
            self._request_times = [t for t in self._request_times if now - t < 60]
            utc_now = datetime.now(UTC)
            day = utc_now.strftime("%Y-%m-%d")
            month = utc_now.strftime("%Y-%m")
            if self._daily_usage.get(day, 0) >= 100 or self._monthly_usage.get(month, 0) >= 1000:
                return MarketLookup(
                    status="rate_limited",
                    message=(
                        "Rocket's local JustTCG request budget is exhausted. Enter a manual price."
                    ),
                )
            if now < self._next_request_at or len(self._request_times) >= 10:
                return MarketLookup(
                    status="rate_limited",
                    message="Rocket is waiting for the provider rate limit. Try again shortly.",
                )
            self._request_times.append(now)
            self._daily_usage = {day: self._daily_usage.get(day, 0) + 1}
            self._monthly_usage = {month: self._monthly_usage.get(month, 0) + 1}
            self._next_request_at = now + 6.1
            result = self._fetch(card)
            ttl = 600 if result.status in ("available", "ambiguous", "unmatched") else 30
            self._cache[cache_key] = (time.monotonic() + ttl, result)
            return result

    def _fetch(self, card: ListingCardContext) -> MarketLookup:
        try:
            with httpx.Client(timeout=8, transport=self.transport) as client:
                response = client.get(
                    API_URL,
                    headers={"x-api-key": self.api_key},
                    params={
                        "game": "pokemon"
                        if card.detected_game == "Pokemon"
                        else "one-piece-card-game",
                        "q": card.card_name,
                        "number": card.card_number,
                        "limit": 20,
                        "include_price_history": "false",
                    },
                )
            if response.status_code == 429:
                try:
                    error_code = response.json().get("code")
                except (ValueError, AttributeError):
                    error_code = None
                if error_code in ("DAILY_LIMIT_EXCEEDED", "REQUEST_LIMIT_EXCEEDED"):
                    self._next_request_at = time.monotonic() + 86400
                retry = response.headers.get("Retry-After")
                try:
                    self._next_request_at = max(
                        self._next_request_at, time.monotonic() + min(float(retry or 30), 3600)
                    )
                except ValueError:
                    self._next_request_at = time.monotonic() + 30
                return MarketLookup(
                    status="rate_limited",
                    message="JustTCG rate limit reached. Enter a manual price or retry later.",
                )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise ValueError("Invalid provider response")
            meta = payload.get("meta")
            if isinstance(meta, dict) and meta.get("hasMore"):
                return MarketLookup(
                    status="ambiguous",
                    message="Too many provider matches to verify safely. Enter a manual price.",
                )
            variants: list[MarketVariant] = []
            retrieved = datetime.now(UTC)
            for item in payload["data"]:
                if not isinstance(item, dict):
                    continue
                expected_game = (
                    "One Piece Card Game" if card.detected_game == "One Piece" else "Pokemon"
                )
                if _number_key(str(item.get("number") or "")) != _number_key(
                    card.card_number
                ):
                    continue
                if any(
                    _key(str(item.get(field) or "")) != _key(expected)
                    for field, expected in (
                        ("game", expected_game),
                        ("name", card.card_name),
                        ("set_name", card.set_name),
                    )
                ):
                    continue
                raw_variants = item.get("variants")
                if not isinstance(raw_variants, list):
                    continue
                for raw in raw_variants:
                    if not isinstance(raw, dict) or raw.get("priceStatus") != "current":
                        continue
                    if _key(str(raw.get("condition") or "")) != _key(card.condition_guess):
                        continue
                    try:
                        price = Decimal(str(raw["price"]))
                        observed = datetime.fromtimestamp(int(raw["lastUpdated"]), UTC)
                        if not price.is_finite() or price < 0 or not raw.get("uuid"):
                            continue
                        variants.append(
                            MarketVariant(
                                id=str(raw["uuid"]),
                                card_name=str(item["name"]),
                                set_name=str(item["set_name"]),
                                card_number=str(item["number"]),
                                condition=str(raw["condition"]),
                                printing=str(raw["printing"]),
                                language=str(raw.get("language") or "English"),
                                price_amount=price,
                                observed_at=observed,
                                retrieved_at=retrieved,
                            )
                        )
                    except (KeyError, TypeError, ValueError, InvalidOperation):
                        continue
            if not variants:
                return MarketLookup(
                    status="unmatched",
                    message=(
                        "No exact, currently priced card variant was found. "
                        "Enter an asking price manually."
                    ),
                )
            return MarketLookup(
                status="available" if len(variants) == 1 else "ambiguous",
                variants=variants,
                message=(
                    "Select the exact condition, printing, and language before "
                    "accepting a provider-reported market price."
                ),
            )
        except (httpx.HTTPError, ValueError, TypeError):
            return MarketLookup(
                status="provider_error",
                message="JustTCG pricing is unavailable. Enter an asking price manually.",
            )


@lru_cache
def get_justtcg_pricing() -> JustTCGPricing:
    return JustTCGPricing(
        api_key=os.getenv("JUSTTCG_API_KEY", ""),
        enabled=os.getenv("JUSTTCG_LIVE_ENABLED") == "1",
    )
