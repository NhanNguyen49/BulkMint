from typing import Protocol

from card_detection_models import CardDetectionResponse
from image_validation import ValidatedImage


class CardDetector(Protocol):
    def detect(self, image: ValidatedImage, *, debug: bool = False) -> CardDetectionResponse:
        """Detect card candidates in an uploaded image."""
