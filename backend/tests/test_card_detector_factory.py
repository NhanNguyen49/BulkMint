from pathlib import Path

import pytest

from app_config import AppSettings
from card_detector import CardDetectionError, OpenCVCardDetector
from card_detector_factory import build_card_detector
from yolo_card_detector import YOLOCardDetector


def settings(
    *,
    backend: str,
    model_path: str | None = None,
) -> AppSettings:
    return AppSettings(
        environment="development",
        cors_allowed_origins=("http://localhost:3000",),
        docs_enabled=True,
        card_detector_backend=backend,
        card_detection_model_path=model_path,
    )


def test_factory_selects_opencv_backend() -> None:
    detector = build_card_detector(settings(backend="opencv"))

    assert isinstance(detector, OpenCVCardDetector)


def test_yolo_backend_requires_model_path() -> None:
    with pytest.raises(CardDetectionError, match="CARD_DETECTION_MODEL_PATH"):
        build_card_detector(settings(backend="yolo"))


def test_yolo_backend_requires_existing_model_path(tmp_path: Path) -> None:
    missing_model = tmp_path / "missing.pt"

    with pytest.raises(CardDetectionError, match="does not exist"):
        YOLOCardDetector(model_path=str(missing_model))


def test_auto_backend_falls_back_to_opencv_without_model_path() -> None:
    detector = build_card_detector(settings(backend="auto"))

    assert isinstance(detector, OpenCVCardDetector)


def test_auto_backend_falls_back_to_opencv_when_yolo_is_unavailable(tmp_path: Path) -> None:
    model_path = tmp_path / "card-detector.pt"
    model_path.write_bytes(b"not a real model")

    detector = build_card_detector(settings(backend="auto", model_path=str(model_path)))

    assert isinstance(detector, OpenCVCardDetector)
