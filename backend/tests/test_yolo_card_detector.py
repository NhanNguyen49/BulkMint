from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from card_detector import CardDetectionSettings
from image_validation import ImageObject, ValidatedImage
from yolo_card_detector import YOLOCardDetector, _yolo_candidates_from_results


class FakeBoxes:
    def __init__(self, xyxy: list[list[float]], conf: list[float]) -> None:
        self.xyxy = np.array(xyxy)
        self.conf = np.array(conf)


class FakeResult:
    def __init__(self, xyxy: list[list[float]], conf: list[float]) -> None:
        self.boxes = FakeBoxes(xyxy, conf)


class FakeModel:
    def __init__(self, results: list[FakeResult]) -> None:
        self.results = results

    def __call__(self, _image: Any) -> list[FakeResult]:
        return self.results


def fake_model_loader(results: list[FakeResult]) -> Any:
    return lambda _model_path: FakeModel(results)


@pytest.fixture
def model_path(tmp_path: Path) -> Iterator[str]:
    path = tmp_path / "card-detector.pt"
    path.write_bytes(b"fake model")
    yield str(path)


def validated_png() -> ValidatedImage:
    image = Image.new("RGB", (400, 300), "white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    content = buffer.getvalue()
    image_object = ImageObject(
        content=content,
        content_type="image/png",
        extension="png",
        byte_size=len(content),
        sha256="0" * 64,
    )
    return ValidatedImage(original=image_object, normalized=image_object)


def test_yolo_box_conversion_clamps_to_image_bounds_and_sorts() -> None:
    candidates = _yolo_candidates_from_results(
        results=[
            FakeResult(
                xyxy=[
                    [250, 140, 390, 290],
                    [-10, -20, 120, 160],
                    [40, 170, 180, 290],
                ],
                conf=[0.7, 0.95, 0.8],
            )
        ],
        image_width=400,
        image_height=300,
        settings=CardDetectionSettings(),
    )

    assert [(candidate.x, candidate.y) for candidate in candidates] == [
        (0, 0),
        (250, 140),
        (40, 170),
    ]
    assert candidates[0].width == 120
    assert candidates[0].height == 160
    assert candidates[0].source == "yolo"


def test_yolo_detection_respects_max_detection_count(model_path: str) -> None:
    detector = YOLOCardDetector(
        model_path=model_path,
        settings=CardDetectionSettings(max_detection_count=2),
        model_loader=fake_model_loader(
            [
                FakeResult(
                    xyxy=[
                        [10, 10, 80, 120],
                        [100, 10, 170, 120],
                        [190, 10, 260, 120],
                    ],
                    conf=[0.6, 0.95, 0.8],
                )
            ]
        ),
    )

    response = detector.detect(validated_png())

    assert response.count == 2
    assert [(detection.x, detection.y) for detection in response.detections] == [
        (100, 10),
        (190, 10),
    ]


def test_yolo_detection_generates_crops_and_debug_source_metadata(model_path: str) -> None:
    detector = YOLOCardDetector(
        model_path=model_path,
        model_loader=fake_model_loader(
            [FakeResult(xyxy=[[10, 10, 140, 210]], conf=[0.91])]
        ),
    )

    response = detector.detect(validated_png(), debug=True)

    assert response.count == 1
    assert response.detections[0].crop_image.startswith("data:image/jpeg;base64,")
    assert response.debug is not None
    assert response.debug.diagnostics[0].source == "yolo"
    assert response.debug.diagnostics[0].confidence == 0.91
