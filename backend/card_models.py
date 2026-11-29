from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

CardStatus = Literal["draft", "active", "listed", "sold", "archived"]
DetectedGame = Literal[
    "Pokemon",
    "One Piece",
    "Magic: The Gathering",
    "Yu-Gi-Oh!",
    "Disney Lorcana",
    "Digimon",
    "Dragon Ball Super",
    "Unknown",
]
CardName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
CardNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
CardRarity = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
ConditionGuess = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
PriceDisplay = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
EbayTitle = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
EbayDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
CurrencyCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        pattern=r"^[A-Za-z]{3}$",
        min_length=3,
        max_length=3,
    ),
]
PriceAmount = Annotated[Decimal, Field(ge=Decimal("0"), max_digits=12, decimal_places=2)]


def display_price(amount: object, currency: object) -> str:
    if amount is None:
        return "Unknown"

    try:
        normalized_amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise ValueError("Supabase returned an invalid card price") from error

    normalized_currency = str(currency or "USD").upper()
    if normalized_currency == "USD":
        return f"${normalized_amount}"

    return f"{normalized_amount} {normalized_currency}"


class CardIdentification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detected_game: DetectedGame
    card_name: CardName
    set: SetName
    card_number: CardNumber
    rarity: CardRarity
    condition_guess: ConditionGuess
    condition_confidence: Literal["high", "medium", "low", "unscored"] = "unscored"
    condition_explanation: str = "Visual condition has not been assessed."
    ebay_title: EbayTitle
    ebay_description: EbayDescription


class ConditionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: ConditionGuess
    confidence: Literal["high", "medium", "low", "unscored"]
    evidence: str
    model_version: str
    assessed_at: datetime


class CardAnalysis(CardIdentification):
    condition_assessment: ConditionAssessment | None = None
    suggested_price: Literal["Unknown"] = "Unknown"
    identification_status: Literal["unverified", "review_required"] = "unverified"
    validation_warnings: list[str] = Field(default_factory=list)


class CardCreate(CardIdentification):
    condition_assessment: ConditionAssessment | None = None
    detected_game: DetectedGame = "Unknown"
    suggested_price: PriceDisplay = "Unknown"
    identification_status: Literal["unverified", "review_required"] = "unverified"
    validation_warnings: list[str] = Field(default_factory=list)

    def to_database_payload(self, owner_id: UUID) -> dict[str, object]:
        return {
            "owner_id": str(owner_id),
            "detected_game": self.detected_game,
            "card_name": self.card_name,
            "set_name": self.set,
            "card_number": self.card_number,
            "rarity": self.rarity,
            "condition_guess": self.condition_guess,
            "condition_assessment": (
                self.condition_assessment.model_dump(mode="json")
                if self.condition_assessment is not None
                else None
            ),
            "price_amount": None,
            "currency": "USD",
            "status": "draft",
        }


class CardResponse(CardCreate):
    id: UUID
    created_at: datetime
    price_amount: Decimal | None = None
    currency: CurrencyCode = "USD"
    status: CardStatus = "draft"
    image_id: UUID | None = None
    image_url: str | None = None
    save_request_sha256: str | None = None

    @classmethod
    def from_database_row(cls, row: object) -> "CardResponse":
        if not isinstance(row, dict):
            raise ValueError("Supabase returned a non-object card row")

        return cls.model_validate(
            {
                "id": row.get("id"),
                "created_at": row.get("created_at"),
                "detected_game": row.get("detected_game") or "Unknown",
                "card_name": row.get("card_name"),
                "set": row.get("set_name"),
                "card_number": row.get("card_number"),
                "rarity": row.get("rarity"),
                "condition_guess": row.get("condition_guess"),
                "condition_assessment": row.get("condition_assessment"),
                "price_amount": row.get("price_amount"),
                "currency": row.get("currency") or "USD",
                "status": row.get("status") or "draft",
                "save_request_sha256": row.get("save_request_sha256"),
                "suggested_price": display_price(
                    row.get("price_amount"),
                    row.get("currency"),
                ),
                # Listing persistence is deliberately outside Phase 4.
                "ebay_title": "",
                "ebay_description": "",
            }
        )


class CardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detected_game: DetectedGame | None = None
    card_name: CardName | None = None
    set: SetName | None = None
    card_number: CardNumber | None = None
    rarity: CardRarity | None = None
    condition_guess: ConditionGuess | None = None
    price_amount: PriceAmount | None = None
    currency: CurrencyCode | None = None
    status: CardStatus | None = None

    @model_validator(mode="after")
    def validate_update_fields(self) -> "CardUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one editable field is required")

        for field_name in self.model_fields_set:
            if field_name != "price_amount" and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")

        return self

    def to_database_payload(self) -> dict[str, object]:
        payload = self.model_dump(exclude_unset=True)

        if "set" in payload:
            payload["set_name"] = payload.pop("set")
        if "price_amount" in payload and payload["price_amount"] is not None:
            payload["price_amount"] = float(payload["price_amount"])

        return payload
