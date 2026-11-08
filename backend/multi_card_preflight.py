from __future__ import annotations

import logging
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageOps

from card_analysis import CardAnalysisError
from card_detection_models import CardDetection, CardDetectionResponse
from card_detector import CardDetectionError
from card_detector_factory import get_card_detector
from card_detector_protocol import CardDetector
from image_validation import ImageObject, ValidatedImage

MULTI_CARD_MIN_CONFIDENCE = 0.65
DOMINANT_CARD_MIN_CONFIDENCE = 0.55
DOMINANT_CARD_MIN_AREA_RATIO = 0.45
NESTED_CARD_MAX_AREA_RATIO = 0.35
PREFLIGHT_BORDER_PX = 8
MULTIPLE_CARDS_MESSAGE = (
    "Multiple cards were detected in this image. Use Bulk Scan Beta to select and analyze "
    "one card at a time."
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SingleCardPreflightResult:
    """Conservative detector result used before a single-card AI workflow."""

    confident_count: int
    detector_available: bool


class MultiCardPreflightError(CardAnalysisError):
    def __init__(self) -> None:
        super().__init__(MULTIPLE_CARDS_MESSAGE, status_code=409)


def validate_single_card_image(
    image: ValidatedImage,
    *,
    detector: CardDetector | None = None,
) -> SingleCardPreflightResult:
    """Reject only confidently distinct detections; detector uncertainty is non-blocking.

    The OpenCV detector's accepted candidates have already passed its geometry and
    duplicate-suppression stages. A detector failure therefore leaves the decision to
    the AI/review workflow rather than rejecting a legitimate single-card upload.
    """

    active_detector = detector or get_card_detector()
    try:
        detection: CardDetectionResponse = active_detector.detect(
            _add_preflight_context(image)
        )
    except CardDetectionError:
        return SingleCardPreflightResult(confident_count=0, detector_available=False)

    dominant_candidates = [
        candidate
        for candidate in detection.detections
        if (
            candidate.confidence >= DOMINANT_CARD_MIN_CONFIDENCE
            and candidate.width * candidate.height
            >= detection.image_width
            * detection.image_height
            * DOMINANT_CARD_MIN_AREA_RATIO
        )
    ]
    confident_candidates = [
        candidate
        for candidate in detection.detections
        if candidate.confidence >= MULTI_CARD_MIN_CONFIDENCE
    ]
    confident_count = sum(
        not any(
            _is_nested_candidate(candidate, dominant, detection.image_width, detection.image_height)
            for dominant in dominant_candidates
            if dominant is not candidate
        )
        for candidate in confident_candidates
    )
    logger.debug(
        "single-card preflight candidates=%d confident=%d dominant=%d retained=%d",
        len(detection.detections),
        len(confident_candidates),
        len(dominant_candidates),
        confident_count,
    )
    if confident_count >= 2:
        raise MultiCardPreflightError()
    return SingleCardPreflightResult(confident_count=confident_count, detector_available=True)


def _add_preflight_context(image: ValidatedImage) -> ValidatedImage:
    """Keep edge-touching card crops from being mistaken for inner artwork."""
    with Image.open(BytesIO(image.content)) as source:
        expanded = ImageOps.expand(
            source.convert("RGB"),
            border=PREFLIGHT_BORDER_PX,
            fill="white",
        )
        output = BytesIO()
        expanded.save(output, format="JPEG", quality=95)
    content = output.getvalue()
    normalized = ImageObject(
        content=content,
        content_type="image/jpeg",
        extension="jpg",
        byte_size=len(content),
        sha256=sha256(content).hexdigest(),
    )
    return ValidatedImage(original=image.original, normalized=normalized)


def _is_nested_candidate(
    candidate: CardDetection,
    dominant: CardDetection,
    image_width: int,
    image_height: int,
) -> bool:
    candidate_area = candidate.width * candidate.height
    dominant_area = dominant.width * dominant.height
    if candidate_area >= dominant_area or candidate_area > (
        image_width * image_height * NESTED_CARD_MAX_AREA_RATIO
    ):
        return False
    candidate_left = candidate.x
    candidate_top = candidate.y
    candidate_right = candidate_left + candidate.width
    candidate_bottom = candidate_top + candidate.height
    dominant_left = dominant.x
    dominant_top = dominant.y
    dominant_right = dominant_left + dominant.width
    dominant_bottom = dominant_top + dominant.height
    return (
        candidate_left >= dominant_left
        and candidate_top >= dominant_top
        and candidate_right <= dominant_right
        and candidate_bottom <= dominant_bottom
    )
