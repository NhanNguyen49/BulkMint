import base64
import json
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import card_detection_api
import card_detector as card_detector_module
from auth import AuthenticatedUser, get_current_user
from card_detector import (
    CardDetectionSettings,
    DetectionCandidate,
    DetectionDebugCapture,
    OpenCVCardDetector,
    _clip_candidate_to_image,
    _perspective_crop,
    render_crop_preview,
)
from image_validation import MAX_IMAGE_BYTES, ImageObject, ValidatedImage
from main import app
from multi_card_preflight import MultiCardPreflightError, validate_single_card_image

USER_ID = UUID("51a9c68c-8a0b-4a1f-8ee6-50fd6231dc92")


@pytest.fixture
def authenticated_client() -> Iterator[TestClient]:
    user = AuthenticatedUser(
        user_id=USER_ID,
        claims={"sub": str(USER_ID), "role": "authenticated"},
        access_token="test-access-token",
    )
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def image_bytes(
    *,
    cards: list[tuple[int, int, int, int]],
    size: tuple[int, int] = (1200, 900),
    image_format: str = "PNG",
) -> bytes:
    image = Image.new("RGB", size, color=(245, 245, 245))
    draw = ImageDraw.Draw(image)
    for x, y, width, height in cards:
        draw.rectangle(
            (x, y, x + width, y + height),
            fill=(232, 232, 232),
            outline=(20, 20, 20),
            width=8,
        )
        if width > 60 and height > 60:
            draw.rectangle(
                (x + 24, y + 24, x + width - 24, y + height - 24),
                outline=(90, 90, 90),
                width=3,
            )

    buffer = BytesIO()
    image.save(buffer, format=image_format)
    return buffer.getvalue()


def grid_image_bytes(
    *,
    rows: int = 3,
    columns: int = 3,
    size: tuple[int, int] = (1500, 1500),
    image_format: str = "PNG",
) -> bytes:
    image = Image.new("RGB", size, color=(238, 238, 235))
    draw = ImageDraw.Draw(image)
    card_width = 300
    card_height = 420
    gap_x = 80
    gap_y = 45
    start_x = 110
    start_y = 80

    for row in range(rows):
        for column in range(columns):
            x = start_x + column * (card_width + gap_x)
            y = start_y + row * (card_height + gap_y)
            draw.rounded_rectangle(
                (x + 10, y + 14, x + card_width + 10, y + card_height + 14),
                radius=22,
                fill=(198, 198, 190),
            )
            draw.rounded_rectangle(
                (x, y, x + card_width, y + card_height),
                radius=22,
                fill=(246, 246, 244),
                outline=(24, 24, 24),
                width=6,
            )
            draw.rounded_rectangle(
                (x + 28, y + 34, x + card_width - 28, y + card_height - 94),
                radius=14,
                outline=(90, 90, 90),
                width=3,
            )
            draw.rectangle(
                (x + 34, y + card_height - 70, x + card_width - 34, y + card_height - 36),
                outline=(110, 110, 110),
                width=2,
            )

    buffer = BytesIO()
    image.save(buffer, format=image_format)
    return buffer.getvalue()


def boundary_grid_image_bytes() -> bytes:
    """Reproduce a three-column layout whose left cards meet the photo boundary."""
    image = Image.new("RGB", (1400, 1500), color=(238, 238, 235))
    draw = ImageDraw.Draw(image)
    card_width = 300
    card_height = 420

    for row in range(3):
        for column in range(3):
            x = column * 380
            y = 80 + row * 465
            draw.rounded_rectangle(
                (x + 10, y + 14, x + card_width + 10, y + card_height + 14),
                radius=22,
                fill=(198, 198, 190),
            )
            draw.rounded_rectangle(
                (x, y, x + card_width, y + card_height),
                radius=22,
                fill=(246, 246, 244),
                outline=(24, 24, 24),
                width=6,
            )

    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def validated_image_from_bytes(content: bytes) -> ValidatedImage:
    image_object = ImageObject(
        content=content,
        content_type="image/png",
        extension="png",
        byte_size=len(content),
        sha256="0" * 64,
    )
    return ValidatedImage(
        original=image_object,
        normalized=image_object,
    )


def detect_from_bytes(content: bytes) -> int:
    return OpenCVCardDetector().detect(validated_image_from_bytes(content)).count


def decode_data_uri_image(data_uri: str) -> Image.Image:
    prefix, _separator, encoded = data_uri.partition(",")
    assert prefix == "data:image/jpeg;base64"
    return Image.open(BytesIO(base64.b64decode(encoded)))


def test_detect_cards_requires_authentication() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/detect-cards",
            files={"file": ("cards.png", image_bytes(cards=[]), "image/png")},
        )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("filename", "content", "content_type", "expected_status"),
    [
        ("cards.txt", b"not an image", "text/plain", 415),
        ("cards.jpg", b"x" * (MAX_IMAGE_BYTES + 1), "image/jpeg", 413),
        ("cards.png", b"not an image", "image/png", 400),
    ],
)
def test_detect_cards_validates_upload(
    authenticated_client: TestClient,
    filename: str,
    content: bytes,
    content_type: str,
    expected_status: int,
) -> None:
    response = authenticated_client.post(
        "/detect-cards",
        files={"file": (filename, content, content_type)},
    )

    assert response.status_code == expected_status


def test_detect_cards_endpoint_returns_boxes_and_debug_image(
    authenticated_client: TestClient,
) -> None:
    response = authenticated_client.post(
        "/detect-cards",
        files={
            "file": (
                "cards.png",
                image_bytes(cards=[(120, 120, 260, 370), (520, 120, 260, 370)]),
                "image/png",
            )
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["image_width"] > 0
    assert body["image_height"] > 0
    assert body["count"] == 2
    assert len(body["detections"]) == 2
    assert body["detections"][0]["index"] == 0
    assert body["detections"][0]["confidence"] > 0
    assert body["detections"][0]["crop_image"].startswith("data:image/jpeg;base64,")
    assert body["debug_image"].startswith("data:image/jpeg;base64,")
    assert "debug" not in body


def test_detect_cards_debug_mode_returns_intermediate_processing_stages(
    authenticated_client: TestClient,
) -> None:
    response = authenticated_client.post(
        "/detect-cards?debug=true",
        files={
            "file": (
                "cards.png",
                image_bytes(cards=[(120, 120, 260, 370), (520, 120, 260, 370)]),
                "image/png",
            )
        },
    )

    assert response.status_code == 200
    debug = response.json()["debug"]
    assert debug["stages"]["edge_map"].startswith("data:image/jpeg;base64,")
    assert debug["stages"]["adaptive_threshold"].startswith("data:image/jpeg;base64,")
    assert debug["stages"]["morphology_result"].startswith("data:image/jpeg;base64,")
    assert debug["stages"]["accepted_contours"].startswith("data:image/jpeg;base64,")
    assert debug["stages"]["rejected_contours"].startswith("data:image/jpeg;base64,")
    assert isinstance(debug["diagnostics"], list)


def test_detect_cards_endpoint_clips_negative_candidate_coordinates(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector = OpenCVCardDetector()
    candidate = DetectionCandidate(x=-24, y=-12, width=300, height=420, confidence=0.8, area=126000)
    monkeypatch.setattr(detector, "_detect_candidates", lambda _image, _debug: [candidate])
    monkeypatch.setattr(card_detector_module, "_has_independent_visual_evidence", lambda *_: True)
    monkeypatch.setattr(card_detection_api, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/detect-cards",
        files={"file": ("card.png", image_bytes(cards=[]), "image/png")},
    )

    assert response.status_code == 200
    detection = response.json()["detections"][0]
    assert detection["x"] == 0
    assert detection["y"] == 0
    assert detection["width"] == 276
    assert detection["height"] == 408
    assert detection["needs_reposition"] is True


def test_detector_returns_one_crop_per_detection() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(image_bytes(cards=[(120, 120, 260, 370), (520, 120, 260, 370)]))
    )

    assert response.count == 2
    assert len([detection.crop_image for detection in response.detections]) == 2


def test_crop_data_uri_is_valid_jpeg() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(image_bytes(cards=[(200, 150, 300, 420)]))
    )

    crop = decode_data_uri_image(response.detections[0].crop_image)

    assert crop.format == "JPEG"


def test_crop_padding_is_clamped_to_image_boundaries() -> None:
    image = Image.new("RGB", (400, 400), color="white")
    candidate = DetectionCandidate(x=0, y=0, width=120, height=180, confidence=0.8, area=21600)

    crop_uri = render_crop_preview(image, candidate, CardDetectionSettings(crop_padding_ratio=1.0))
    crop = decode_data_uri_image(crop_uri)

    assert crop.width <= 400
    assert crop.height <= 400
    assert crop.width > candidate.width
    assert crop.height > candidate.height


def test_perspective_crop_uses_four_distinct_corners() -> None:
    image = Image.new("RGB", (700, 1200), "black")
    corners = ((420.0, 618.0), (121.0, 926.0), (327.0, 1145.0), (628.0, 814.0))
    ImageDraw.Draw(image).polygon(corners, fill="white")
    candidate = DetectionCandidate(
        x=121,
        y=618,
        width=508,
        height=528,
        confidence=0.9,
        area=200000,
        corners=corners,
    )

    crop = _perspective_crop(image, candidate)

    assert crop is not None
    assert crop.width > 100 and crop.height > 100
    assert np.asarray(crop.convert("L")).mean() > 100


def test_overlapping_outlines_trigger_batch_warning_and_no_listing_ready_crop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector = OpenCVCardDetector()
    candidates = [
        DetectionCandidate(
            x=x,
            y=y,
            width=200,
            height=300,
            confidence=confidence,
            area=60000,
            corners=((x, y), (x + 200, y), (x + 200, y + 300), (x, y + 300)),
        )
        for x, y, confidence in ((100, 100, 0.9), (180, 180, 0.7))
    ]
    monkeypatch.setattr(detector, "_detect_candidates", lambda _image, _debug: candidates)
    monkeypatch.setattr(card_detector_module, "_has_independent_visual_evidence", lambda *_: True)

    response = detector.detect(validated_image_from_bytes(image_bytes(cards=[])))

    assert response.count == 2
    assert any("hidden cards may be missed" in warning for warning in response.batch_warnings)
    assert response.detections[1].needs_reposition
    assert all(not detection.listing_ready for detection in response.detections)


def test_tiled_recovery_crop_does_not_include_neighboring_card() -> None:
    image = Image.new("RGB", (200, 150), color=(220, 30, 30))
    ImageDraw.Draw(image).rectangle((0, 0, 99, 149), fill=(20, 40, 160))
    candidate = DetectionCandidate(
        x=0,
        y=0,
        width=100,
        height=150,
        confidence=0.55,
        area=15000,
        source="adaptive_tiled_recovery",
    )

    crop = decode_data_uri_image(
        render_crop_preview(image, candidate, CardDetectionSettings(crop_padding_ratio=0.1))
    )

    assert crop.size == (100, 150)
    pixel = crop.convert("RGB").getpixel((95, 75))
    assert isinstance(pixel, tuple)
    assert pixel[2] > pixel[0]


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        (
            DetectionCandidate(x=-24, y=10, width=124, height=180, confidence=0.8, area=1),
            (0, 10, 100, 180),
        ),
        (
            DetectionCandidate(x=10, y=-30, width=120, height=190, confidence=0.8, area=1),
            (10, 0, 120, 160),
        ),
        (
            DetectionCandidate(x=330, y=10, width=100, height=180, confidence=0.8, area=1),
            (330, 10, 70, 180),
        ),
        (
            DetectionCandidate(x=10, y=350, width=120, height=90, confidence=0.8, area=1),
            (10, 350, 120, 50),
        ),
    ],
)
def test_candidate_bounds_are_intersected_with_image(
    candidate: DetectionCandidate,
    expected: tuple[int, int, int, int],
) -> None:
    clipped = _clip_candidate_to_image(candidate, image_width=400, image_height=400)

    assert clipped is not None
    assert (clipped.x, clipped.y, clipped.width, clipped.height) == expected
    assert clipped.x + clipped.width <= 400
    assert clipped.y + clipped.height <= 400


def test_candidate_fully_outside_image_is_rejected() -> None:
    candidate = DetectionCandidate(x=-200, y=20, width=100, height=180, confidence=0.8, area=1)

    assert _clip_candidate_to_image(candidate, image_width=400, image_height=400) is None


def test_detect_response_and_crop_use_clipped_candidate_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector = OpenCVCardDetector()
    candidate = DetectionCandidate(x=-24, y=-12, width=450, height=430, confidence=0.8, area=1)
    monkeypatch.setattr(detector, "_detect_candidates", lambda _image, _debug: [candidate])
    monkeypatch.setattr(card_detector_module, "_has_independent_visual_evidence", lambda *_: True)

    response = detector.detect(validated_image_from_bytes(image_bytes(cards=[], size=(400, 400))))

    assert response.count == 1
    detection = response.detections[0]
    assert (detection.x, detection.y, detection.width, detection.height) == (0, 0, 400, 400)
    crop = decode_data_uri_image(detection.crop_image)
    assert crop.size == (400, 400)


def test_detector_finds_one_clear_rectangular_card() -> None:
    assert detect_from_bytes(image_bytes(cards=[(200, 150, 300, 420)])) == 1


def test_detector_finds_multiple_non_overlapping_cards() -> None:
    assert (
        detect_from_bytes(
            image_bytes(cards=[(80, 90, 240, 340), (420, 90, 240, 340), (760, 90, 240, 340)])
        )
        == 3
    )


def test_detector_recalls_three_by_three_card_grid_with_shadows() -> None:
    response = OpenCVCardDetector().detect(validated_image_from_bytes(grid_image_bytes()))

    assert response.count >= 8
    assert response.count <= 9
    assert all(
        detection.crop_image.startswith("data:image/jpeg;base64,")
        for detection in response.detections
    )


def test_three_by_three_fixture_is_rejected_by_single_card_preflight() -> None:
    detector = OpenCVCardDetector()
    image = validated_image_from_bytes(grid_image_bytes())
    response = detector.detect(image)

    assert response.count >= 8
    with pytest.raises(MultiCardPreflightError, match="Use Bulk Scan Beta"):
        validate_single_card_image(image, detector=detector)


def test_real_nine_card_fixture_has_nine_distinct_complete_detections() -> None:
    fixture = Path(__file__).parent / "fixtures" / "real-nine-card.png"
    with Image.open(fixture) as image:
        assert image.size == (966, 1266)

    response = OpenCVCardDetector().detect(validated_image_from_bytes(fixture.read_bytes()))
    detected_boxes = [
        (detection.x, detection.y, detection.width, detection.height)
        for detection in response.detections
    ]
    ground_truth = [
        (0, 50, 278, 410),
        (320, 50, 280, 410),
        (680, 45, 275, 415),
        (0, 460, 278, 395),
        (320, 465, 280, 390),
        (680, 490, 275, 375),
        (0, 870, 280, 396),
        (320, 875, 280, 390),
        (680, 875, 280, 390),
    ]

    assert response.count == 9
    assert all(
        max(_box_iou(detected, expected) for detected in detected_boxes) >= 0.70
        for expected in ground_truth
    )
    assert all(
        _box_iou(first, second) < 0.20
        for index, first in enumerate(detected_boxes)
        for second in detected_boxes[index + 1 :]
    )


@pytest.mark.parametrize("fixture_name", ["real-nine-card.png", "tight-ten-card.webp"])
def test_real_regression_dataset_has_distinct_complete_detections(
    fixture_name: str,
) -> None:
    dataset = Path(__file__).parent / "card_detection_dataset" / "regression"
    fixture = dataset / "images" / fixture_name
    annotation = json.loads((dataset / "annotations" / f"{fixture.stem}.json").read_text())
    response = OpenCVCardDetector().detect(validated_image_from_bytes(fixture.read_bytes()))
    detected_boxes = [
        (detection.x, detection.y, detection.width, detection.height)
        for detection in response.detections
    ]
    expected_boxes = [
        (card["x"], card["y"], card["width"], card["height"]) for card in annotation["cards"]
    ]

    assert response.count == annotation["expected_count"]
    assert all(
        max(_box_iou(detected, expected) for detected in detected_boxes) >= 0.65
        for expected in expected_boxes
    )
    assert all(
        _box_iou(first, second) < 0.20
        for index, first in enumerate(detected_boxes)
        for second in detected_boxes[index + 1 :]
    )


def test_real_fixture_crops_pass_single_card_preflight() -> None:
    fixture = Path(__file__).parent / "fixtures" / "real-nine-card.png"
    source = validated_image_from_bytes(fixture.read_bytes())
    response = OpenCVCardDetector().detect(source)

    assert response.count == 9
    for detection in response.detections:
        crop = decode_data_uri_image(detection.crop_image)
        output = BytesIO()
        crop.save(output, format="JPEG", quality=90)
        crop_image = validated_image_from_bytes(output.getvalue())
        validate_single_card_image(crop_image, detector=OpenCVCardDetector())
    assert all(
        detection.crop_image.startswith("data:image/jpeg;base64,")
        for detection in response.detections
    )


def _box_iou(
    first: tuple[int, int, int, int],
    second: tuple[int, int, int, int],
) -> float:
    first_x, first_y, first_width, first_height = first
    second_x, second_y, second_width, second_height = second
    intersection_width = max(
        0,
        min(first_x + first_width, second_x + second_width) - max(first_x, second_x),
    )
    intersection_height = max(
        0,
        min(first_y + first_height, second_y + second_height) - max(first_y, second_y),
    )
    intersection = intersection_width * intersection_height
    union = first_width * first_height + second_width * second_height - intersection
    return intersection / union if union else 0.0


def test_detector_recalls_three_by_three_grid_touching_left_boundary() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(boundary_grid_image_bytes()), debug=True
    )

    assert response.count == 9
    assert sum(detection.x < 40 for detection in response.detections) == 3
    assert response.debug is not None
    assert not any(
        diagnostic.reason == "outside image boundary" for diagnostic in response.debug.diagnostics
    )


def test_regular_grid_recovery_fills_missing_boundary_cells_without_duplicates() -> None:
    candidates = [
        DetectionCandidate(
            x=column * 300,
            y=row * 400,
            width=260,
            height=360,
            confidence=0.8,
            area=93_600,
            candidate_id=row * 3 + column,
            source="test",
            rectangularity=0.8,
            aspect_ratio=260 / 360,
        )
        for row in range(3)
        for column in range(3)
        if not (column == 0 and row in {0, 2})
    ]
    partial = DetectionCandidate(
        x=0,
        y=200,
        width=260,
        height=160,
        confidence=0.67,
        area=41_600,
        candidate_id=99,
        source="test",
        rectangularity=0.8,
        aspect_ratio=260 / 160,
    )
    candidates.append(partial)
    recovered = card_detector_module._recover_regular_grid_candidates(
        candidates,
        image_width=900,
        image_height=1200,
        settings=CardDetectionSettings(),
    )

    assert {(candidate.x, candidate.y) for candidate in recovered} == {(0, 0), (0, 800)}
    assert card_detector_module._looks_like_boundary_partial(
        partial,
        recovered,
        image_width=900,
        image_height=1200,
    )


def test_detector_rejects_frame_sized_card_like_contour() -> None:
    image = Image.new("RGB", (1200, 900), color="white")
    ImageDraw.Draw(image).rectangle((0, 0, 1199, 899), outline="black", width=2)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(buffer.getvalue()), debug=True
    )

    assert response.count == 0
    assert response.debug is not None
    assert any(
        diagnostic.reason == "spans image boundary" for diagnostic in response.debug.diagnostics
    )


def test_detector_returns_no_cards_for_blank_image() -> None:
    assert detect_from_bytes(image_bytes(cards=[])) == 0


def test_no_detections_returns_no_crops() -> None:
    response = OpenCVCardDetector().detect(validated_image_from_bytes(image_bytes(cards=[])))

    assert response.count == 0
    assert response.detections == []


def test_detector_rejects_tiny_contours() -> None:
    assert detect_from_bytes(image_bytes(cards=[(40, 40, 30, 44)])) == 0


def test_detector_suppresses_duplicate_overlapping_boxes() -> None:
    candidates = [
        DetectionCandidate(x=10, y=10, width=300, height=420, confidence=0.9, area=126000),
        DetectionCandidate(x=20, y=20, width=300, height=420, confidence=0.8, area=125000),
        DetectionCandidate(x=500, y=10, width=300, height=420, confidence=0.7, area=126000),
    ]

    selected = OpenCVCardDetector._suppress_and_sort(candidates)

    assert [(item.x, item.y) for item in selected] == [(10, 10), (500, 10)]


def test_detector_respects_maximum_detection_limit() -> None:
    settings = CardDetectionSettings()
    candidates = [
        DetectionCandidate(
            x=index * 20,
            y=index * 20,
            width=10,
            height=14,
            confidence=0.9,
            area=140,
        )
        for index in range(settings.max_detection_count + 5)
    ]

    selected = OpenCVCardDetector._suppress_and_sort(candidates, settings)

    assert len(selected) == settings.max_detection_count


def test_detector_can_collect_candidate_rejection_diagnostics() -> None:
    debug_capture = DetectionDebugCapture(diagnostics=[])
    image = np.array(Image.open(BytesIO(image_bytes(cards=[(80, 80, 620, 80)]))).convert("RGB"))

    candidates = OpenCVCardDetector()._detect_candidates(image, debug_capture)

    assert candidates == []
    assert debug_capture.contours_found > 0
    assert debug_capture.plausible_candidates > 0
    assert any(
        diagnostic.reason == "aspect ratio rejected" for diagnostic in debug_capture.diagnostics
    )


@pytest.mark.parametrize(
    "cards",
    [
        [(180, 120, 260, 370)],
        [(160, 200, 420, 280)],
    ],
)
def test_detector_accepts_portrait_and_landscape_cards(
    cards: list[tuple[int, int, int, int]],
) -> None:
    assert detect_from_bytes(image_bytes(cards=cards)) == 1


def test_portrait_crop_dimensions_remain_portrait() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(image_bytes(cards=[(180, 120, 260, 370)]))
    )

    crop = decode_data_uri_image(response.detections[0].crop_image)

    assert crop.height > crop.width


def test_sideways_card_crop_is_normalized_to_portrait() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(image_bytes(cards=[(160, 200, 420, 280)]))
    )

    crop = decode_data_uri_image(response.detections[0].crop_image)

    assert crop.height > crop.width


def test_crop_response_size_stays_bounded_for_large_images() -> None:
    response = OpenCVCardDetector().detect(
        validated_image_from_bytes(
            image_bytes(
                cards=[(1000, 900, 900, 1260)],
                size=(3000, 2400),
            )
        )
    )

    crop = decode_data_uri_image(response.detections[0].crop_image)

    assert max(crop.size) <= CardDetectionSettings().max_crop_dimension
    assert len(response.detections[0].crop_image) < 300_000
    assert max(decode_data_uri_image(response.debug_image).size) <= 1600
