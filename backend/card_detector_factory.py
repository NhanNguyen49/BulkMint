import logging
from functools import lru_cache

from app_config import AppSettings
from card_detector import CardDetectionError, OpenCVCardDetector
from card_detector_protocol import CardDetector
from yolo_card_detector import YOLOCardDetector

logger = logging.getLogger(__name__)


@lru_cache
def get_card_detector() -> CardDetector:
    return build_card_detector(AppSettings.from_environment())


def build_card_detector(settings: AppSettings) -> CardDetector:
    backend = settings.card_detector_backend

    if backend == "opencv":
        logger.info("Using OpenCV card detector backend")
        return OpenCVCardDetector()

    if backend == "yolo":
        logger.info("Using YOLO card detector backend")
        return _build_yolo_detector(settings)

    if backend == "auto":
        if not settings.card_detection_model_path:
            logger.warning(
                "CARD_DETECTOR_BACKEND=auto but CARD_DETECTION_MODEL_PATH is not configured; "
                "falling back to OpenCV"
            )
            return OpenCVCardDetector()

        try:
            logger.info("Using YOLO card detector backend via auto mode")
            return _build_yolo_detector(settings)
        except CardDetectionError:
            logger.warning("YOLO card detector unavailable in auto mode; falling back to OpenCV")
            return OpenCVCardDetector()

    raise CardDetectionError(f"Unsupported card detector backend: {backend}")


def _build_yolo_detector(settings: AppSettings) -> YOLOCardDetector:
    if not settings.card_detection_model_path:
        raise CardDetectionError(
            "CARD_DETECTION_MODEL_PATH is required when CARD_DETECTOR_BACKEND=yolo"
        )
    return YOLOCardDetector(model_path=settings.card_detection_model_path)
