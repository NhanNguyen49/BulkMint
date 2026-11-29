import base64
from collections.abc import Iterator
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import main
from auth import AuthenticatedUser, get_current_user
from card_analysis import CardAnalysisService
from card_detection_models import CardDetection, CardDetectionResponse
from card_detector import DetectionCandidate, OpenCVCardDetector
from card_models import CardIdentification
from image_validation import MAX_IMAGE_BYTES
from main import app

USER_ID = UUID("9fe0413d-9038-4da6-8f5f-dccaa95b7922")
ANALYSIS_RESULT = {
    "detected_game": "One Piece",
    "card_name": "Test Card",
    "set": "Test Set",
    "card_number": "TEST-001",
    "rarity": "Rare",
    "condition_guess": "Near Mint",
    "suggested_price": "Unknown",
    "ebay_title": "Test Card",
    "ebay_description": "Test description",
}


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


def image_bytes(image_format: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (2, 2), color="white").save(buffer, format=image_format)
    return buffer.getvalue()


def test_health_is_public_and_minimal() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_analyze_card_rejects_missing_authentication() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/analyze-card",
            files={"file": ("card.png", image_bytes("PNG"), "image/png")},
        )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("filename", "content", "content_type", "expected_status"),
    [
        ("card.txt", b"not an image", "text/plain", 415),
        ("card.jpg", b"x" * (MAX_IMAGE_BYTES + 1), "image/jpeg", 413),
        ("card.png", b"not an image", "image/png", 400),
    ],
)
def test_analyze_card_validates_upload(
    authenticated_client: TestClient,
    filename: str,
    content: bytes,
    content_type: str,
    expected_status: int,
) -> None:
    response = authenticated_client.post(
        "/analyze-card",
        files={"file": (filename, content, content_type)},
    )

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("filename", "content_type", "image_format"),
    [
        ("card.jpg", "image/jpeg", "JPEG"),
        ("card.jpeg", "image/jpeg", "JPEG"),
        ("card.png", "image/png", "PNG"),
        ("card.webp", "image/webp", "WEBP"),
        ("card.heic", "image/heic", "HEIF"),
        ("card.heif", "image/heif", "HEIF"),
        ("card.avif", "image/avif", "AVIF"),
    ],
)
def test_analyze_card_accepts_and_normalizes_supported_image(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    content_type: str,
    image_format: str,
) -> None:
    parse_response = mock_analysis(monkeypatch, ANALYSIS_RESULT)

    response = authenticated_client.post(
        "/analyze-card",
        files={
            "file": (
                filename,
                image_bytes(image_format),
                content_type,
            )
        },
    )

    assert response.status_code == 200
    body = response.json()
    assessment = body.pop("condition_assessment")
    assert assessment["category"] == "Near Mint"
    assert assessment["confidence"] == "unscored"
    assert assessment["model_version"].endswith("/identification-condition-v2")
    assert assessment["assessed_at"]
    assert body == {
        **ANALYSIS_RESULT,
        "condition_confidence": "unscored",
        "condition_explanation": "Visual condition has not been assessed.",
        "identification_status": "unverified",
        "validation_warnings": [],
    }
    request = parse_response.call_args.kwargs
    image_url = request["input"][0]["content"][0]["image_url"]
    assert image_url.startswith("data:image/jpeg;base64,")
    normalized_bytes = base64.b64decode(image_url.partition(",")[2])
    with Image.open(BytesIO(normalized_bytes)) as normalized:
        assert normalized.format == "JPEG"
        assert normalized.mode == "RGB"


@pytest.mark.parametrize(
    ("detected_game", "card_name", "card_number"),
    [
        ("Pokemon", "Charizard ex", "125/197"),
        ("One Piece", "Monkey D. Luffy", "OP01-003"),
        ("Magic: The Gathering", "Lightning Bolt", "150"),
        ("Yu-Gi-Oh!", "Dark Magician", "LOB-005"),
    ],
)
def test_analyze_card_detects_representative_trading_card_games(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    detected_game: str,
    card_name: str,
    card_number: str,
) -> None:
    result = {
        **ANALYSIS_RESULT,
        "detected_game": detected_game,
        "card_name": card_name,
        "card_number": card_number,
    }
    parse_response = mock_analysis(monkeypatch, result)

    response = authenticated_client.post(
        "/analyze-card",
        files={"file": ("card.png", image_bytes("PNG"), "image/png")},
    )

    assert response.status_code == 200
    assert response.json()["detected_game"] == detected_game
    prompt = parse_response.call_args.kwargs["instructions"]
    assert "First identify the trading card game" in prompt
    assert parse_response.call_args.kwargs["text_format"] is CardIdentification


def test_analyze_card_rejects_confident_multi_card_image_before_ai(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis_service = Mock()
    detector = Mock()
    detector.detect.return_value = detection_response([0.91, 0.84])
    monkeypatch.setattr(main, "get_card_detector", lambda: detector)
    monkeypatch.setattr(main, "get_card_analysis_service", lambda: analysis_service)

    response = authenticated_client.post(
        "/analyze-card",
        files={"file": ("grid.png", image_bytes("PNG"), "image/png")},
    )

    assert response.status_code == 409
    assert "Use Bulk Scan Beta" in response.json()["detail"]
    analysis_service.analyze.assert_not_called()


def test_analyze_card_preflight_handles_out_of_bounds_candidates(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse_response = mock_analysis(monkeypatch, ANALYSIS_RESULT)
    detector = OpenCVCardDetector()
    candidates = [
        DetectionCandidate(
            x=-1, y=0, width=2, height=2, confidence=0.91, area=4
        ),
        DetectionCandidate(
            x=1, y=0, width=2, height=2, confidence=0.84, area=4
        ),
    ]
    monkeypatch.setattr(detector, "_detect_candidates", lambda _image, _debug: candidates)
    monkeypatch.setattr(main, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/analyze-card",
        files={"file": ("grid.png", image_bytes("PNG"), "image/png")},
    )

    assert response.status_code == 200
    parse_response.assert_called_once()


def test_analyze_card_allows_single_confident_detection(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse_response = mock_analysis(monkeypatch, ANALYSIS_RESULT)
    detector = Mock()
    detector.detect.return_value = detection_response([0.91])
    monkeypatch.setattr(main, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/analyze-card",
        files={"file": ("card.png", image_bytes("PNG"), "image/png")},
    )

    assert response.status_code == 200
    parse_response.assert_called_once()


def test_analyze_card_does_not_block_on_uncertain_extra_candidate(
    authenticated_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse_response = mock_analysis(monkeypatch, ANALYSIS_RESULT)
    detector = Mock()
    detector.detect.return_value = detection_response([0.91, 0.42])
    monkeypatch.setattr(main, "get_card_detector", lambda: detector)

    response = authenticated_client.post(
        "/analyze-card",
        files={"file": ("card.png", image_bytes("PNG"), "image/png")},
    )

    assert response.status_code == 200
    parse_response.assert_called_once()


def detection_response(confidences: list[float]) -> CardDetectionResponse:
    detections = [
        CardDetection(
            index=index,
            x=index * 100,
            y=0,
            width=80,
            height=120,
            confidence=confidence,
            crop_image="data:image/jpeg;base64,test",
        )
        for index, confidence in enumerate(confidences)
    ]
    return CardDetectionResponse(
        image_width=400,
        image_height=300,
        count=len(detections),
        detections=detections,
        debug_image="data:image/jpeg;base64,test",
    )


def mock_analysis(monkeypatch: pytest.MonkeyPatch, result: dict[str, str]) -> Mock:
    identification = {key: value for key, value in result.items() if key != "suggested_price"}
    parse_response = Mock(return_value=SimpleNamespace(
        status="completed", output=[],
        output_parsed=CardIdentification.model_validate(identification),
    ))
    service = CardAnalysisService(client=Mock(responses=Mock(parse=parse_response)))
    monkeypatch.setattr(main, "get_card_analysis_service", lambda: service)
    return parse_response
