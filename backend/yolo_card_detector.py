from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import numpy as np

from card_detection_models import (
    CardDetection,
    CardDetectionDebug,
    CardDetectionDebugCounts,
    CardDetectionDebugStages,
    CardDetectionDiagnostic,
    CardDetectionResponse,
)
from card_detector import (
    CardDetectionError,
    CardDetectionSettings,
    DetectionCandidate,
    OpenCVCardDetector,
    render_crop_preview,
    render_debug_preview,
)
from image_validation import ValidatedImage

logger = logging.getLogger(__name__)


class YOLOCardDetector:
    """YOLO-backed detector for trained trading-card models.

    The confidence value returned by this detector is model confidence, unlike
    OpenCVCardDetector's non-ML geometry heuristic.
    """

    def __init__(
        self,
        *,
        model_path: str,
        settings: CardDetectionSettings = CardDetectionSettings(),
        model_loader: Callable[[str], Any] | None = None,
    ) -> None:
        if not model_path.strip():
            raise CardDetectionError(
                "CARD_DETECTION_MODEL_PATH is required when CARD_DETECTOR_BACKEND=yolo"
            )
        if not Path(model_path).expanduser().is_file():
            raise CardDetectionError("Configured YOLO card detection model file does not exist")

        self.model_path = model_path
        self.settings = settings
        self._model = (model_loader or _load_ultralytics_model)(model_path)

    def detect(self, image: ValidatedImage, *, debug: bool = False) -> CardDetectionResponse:
        pil_image = OpenCVCardDetector._decode_image(image.content)
        rgb_image = np.array(pil_image)
        image_height, image_width = rgb_image.shape[:2]

        candidates = _yolo_candidates_from_results(
            results=self._model(rgb_image),
            image_width=image_width,
            image_height=image_height,
            settings=self.settings,
        )
        detections = [
            CardDetection(
                index=index,
                x=candidate.x,
                y=candidate.y,
                width=candidate.width,
                height=candidate.height,
                confidence=candidate.confidence,
                crop_image=render_crop_preview(pil_image, candidate, self.settings),
            )
            for index, candidate in enumerate(candidates)
        ]

        return CardDetectionResponse(
            image_width=image_width,
            image_height=image_height,
            count=len(detections),
            detections=detections,
            debug_image=render_debug_preview(pil_image, detections),
            debug=_build_yolo_debug_payload(pil_image, candidates, detections) if debug else None,
        )


def _load_ultralytics_model(model_path: str) -> Any:
    try:
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as error:
        raise CardDetectionError(
            "Ultralytics is not installed. Install the optional YOLO dependency before "
            "using CARD_DETECTOR_BACKEND=yolo."
        ) from error

    try:
        return YOLO(model_path)
    except Exception as error:
        logger.exception("Unable to load configured YOLO card detection model")
        raise CardDetectionError("Unable to load configured YOLO card detection model") from error


def _yolo_candidates_from_results(
    *,
    results: Any,
    image_width: int,
    image_height: int,
    settings: CardDetectionSettings,
) -> list[DetectionCandidate]:
    candidates: list[DetectionCandidate] = []
    candidate_id = 0
    for result in _iter_results(results):
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            continue

        xyxy_values = _to_numpy(getattr(boxes, "xyxy", []))
        confidence_values = _to_numpy(getattr(boxes, "conf", []))
        for index, raw_box in enumerate(xyxy_values):
            confidence = float(confidence_values[index]) if index < len(confidence_values) else 0.0
            candidate = _candidate_from_xyxy(
                raw_box=raw_box,
                confidence=confidence,
                image_width=image_width,
                image_height=image_height,
                candidate_id=candidate_id,
            )
            candidate_id += 1
            if candidate is not None:
                candidates.append(candidate)

    highest_confidence = sorted(
        candidates,
        key=lambda item: (item.confidence, item.area),
        reverse=True,
    )[: settings.max_detection_count]
    return sorted(highest_confidence, key=lambda item: (item.y, item.x))


def _iter_results(results: Any) -> Iterable[Any]:
    if isinstance(results, list | tuple):
        return results
    return [results]


def _to_numpy(value: Any) -> np.ndarray:
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        return np.asarray(value.numpy())
    return np.asarray(value)


def _candidate_from_xyxy(
    *,
    raw_box: Any,
    confidence: float,
    image_width: int,
    image_height: int,
    candidate_id: int,
) -> DetectionCandidate | None:
    if len(raw_box) < 4:
        return None

    x1 = max(0, min(image_width, round(float(raw_box[0]))))
    y1 = max(0, min(image_height, round(float(raw_box[1]))))
    x2 = max(0, min(image_width, round(float(raw_box[2]))))
    y2 = max(0, min(image_height, round(float(raw_box[3]))))
    width = x2 - x1
    height = y2 - y1
    if width <= 0 or height <= 0:
        return None

    return DetectionCandidate(
        x=x1,
        y=y1,
        width=width,
        height=height,
        confidence=round(max(0.0, min(1.0, confidence)), 4),
        area=float(width * height),
        candidate_id=candidate_id,
        source="yolo",
        rectangularity=1.0,
        aspect_ratio=width / height,
    )


def _build_yolo_debug_payload(
    image: Any,
    candidates: list[DetectionCandidate],
    detections: list[CardDetection],
) -> CardDetectionDebug:
    diagnostics = [
        CardDetectionDiagnostic(
            candidate_id=candidate.candidate_id,
            source="yolo",
            status="accepted",
            reason="accepted",
            x=candidate.x,
            y=candidate.y,
            width=candidate.width,
            height=candidate.height,
            area=candidate.area,
            aspect_ratio=candidate.aspect_ratio,
            rectangularity=candidate.rectangularity,
            confidence=candidate.confidence,
        )
        for candidate in candidates
    ]
    preview = render_debug_preview(image, detections)
    return CardDetectionDebug(
        counts=CardDetectionDebugCounts(
            contours_found=0,
            plausible_candidates=len(candidates),
            accepted_candidates=len(detections),
            suppressed_candidates=0,
        ),
        stages=CardDetectionDebugStages(
            edge_map=preview,
            adaptive_threshold=preview,
            morphology_result=preview,
            accepted_contours=preview,
            rejected_contours=preview,
        ),
        diagnostics=diagnostics,
    )
