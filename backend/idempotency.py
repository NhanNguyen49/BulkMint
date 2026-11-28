import hashlib
import json

from card_models import CardCreate
from image_validation import ValidatedImage


def identification_request_hash(image: ValidatedImage) -> str:
    return image.sha256


def listing_request_hash(card_id: object) -> str:
    return hashlib.sha256(f"listing_draft:{card_id}".encode()).hexdigest()


def card_save_request_hash(card: CardCreate, image: ValidatedImage | None) -> str:
    payload = {
        "card": card.model_dump(mode="json"),
        "image_sha256": image.original.sha256 if image is not None else None,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()
