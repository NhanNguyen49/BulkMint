import json
from hashlib import sha256
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from PIL import Image, ImageDraw

import scripts.evaluate_card_detection as evaluation
from detector_versions.common.image_validation import ImageObject, ValidatedImage
from detector_versions.final_v2.card_detector import OpenCVCardDetector as FinalV2Detector
from detector_versions.joint_candidate.card_detector import OpenCVCardDetector as JointDetector
from scripts.annotate_card_dataset import (
    build_handler,
    validate_holdout_boxes,
    validate_holdout_update,
)
from scripts.compare_holdout_detectors import (
    capture,
    corner_localization_error,
    polygon_iou,
    summarize_version,
    verify_versions,
)
from scripts.holdout_dataset import (
    freeze,
    scaffold_box_annotations,
    validate_dataset,
    verify_freeze,
)


def holdout_photo(root: Path) -> Path:
    (root / "images").mkdir()
    (root / "annotations").mkdir()
    image = Image.new("RGB", (420, 620), "#555555")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((70, 60, 350, 500), radius=12, fill="white", outline="black")
    path = root / "images" / "new-photo.jpg"
    image.save(path)
    label = {
        "version": 1,
        "image": path.name,
        "image_width": 420,
        "image_height": 620,
        "expected_count": 1,
        "cards": [{"x": 70, "y": 60, "width": 280, "height": 440}],
    }
    (root / "annotations" / "new-photo.json").write_text(json.dumps(label))
    return path


def test_holdout_freeze_requires_review_and_detects_changed_labels(tmp_path: Path) -> None:
    holdout_photo(tmp_path)
    assert scaffold_box_annotations(tmp_path) == 1
    with pytest.raises(ValueError, match="visibility"):
        validate_dataset(tmp_path)
    label_path = tmp_path / "annotations" / "new-photo.json"
    label = json.loads(label_path.read_text())
    label["tags"] = ["synthetic_test"]
    label["cards"][0].update(
        {
            "visibility": "fully_visible",
            "overlapping": False,
            "frame_clipped": False,
            "needs_reposition": False,
            "reposition_reason": None,
            "corners": [[70, 60], [350, 60], [350, 500], [70, 500]],
            "corner_status": ["visible"] * 4,
        }
    )
    label_path.write_text(json.dumps(label))
    with pytest.raises(ValueError, match="human review"):
        freeze(tmp_path, "Reviewer")
    label["review"] = {
        "status": "verified",
        "reviewer": "Human reviewer",
        "verified_at": "2026-11-28T00:00:00Z",
    }
    label_path.write_text(json.dumps(label))
    freeze(tmp_path, "Human reviewer")
    assert len(verify_freeze(tmp_path)["images"]) == 1
    label["cards"][0]["width"] = 279
    label_path.write_text(json.dumps(label))
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_freeze(tmp_path)


def test_unfrozen_holdout_cannot_run_either_evaluator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "holdout"
    (root / "images").mkdir(parents=True)
    (root / "annotations").mkdir()
    monkeypatch.setattr(evaluation, "DATASET", tmp_path)
    with pytest.raises(ValueError, match="not frozen"):
        evaluation.evaluate_split("holdout", 0.5)
    with pytest.raises(ValueError, match="not frozen"):
        capture(root, tmp_path / "output")


def test_corner_editor_preserves_saved_box_and_id(tmp_path: Path) -> None:
    image_path = holdout_photo(tmp_path)
    existing = json.loads((tmp_path / "annotations" / "new-photo.json").read_text())
    existing["cards"][0]["id"] = "human-card-7"
    existing["cards"][0]["visibility"] = "fully_visible"
    existing["review"] = {
        "status": "verified", "reviewer": "A", "verified_at": "2026-11-29T00:00:00Z"
    }
    card = dict(existing["cards"][0])
    card["corners"] = [[70, 60], [350, 60], [350, 500], [70, 500]]
    card["corner_status"] = ["visible"] * 4
    updated = validate_holdout_update({"cards": [card]}, existing, image_path)
    assert updated["cards"][0]["id"] == "human-card-7"
    assert {key: updated["cards"][0][key] for key in ("x", "y", "width", "height")} == {
        "x": 70, "y": 60, "width": 280, "height": 440
    }
    assert updated["review"]["status"] == "draft"
    card["width"] = 279
    with pytest.raises(ValueError, match="saved width"):
        validate_holdout_update({"cards": [card]}, updated, image_path)


def test_box_editor_starts_a_new_holdout_without_inventing_corners(tmp_path: Path) -> None:
    image_path = holdout_photo(tmp_path)
    payload = {"cards": [{"x": 70, "y": 60, "width": 280, "height": 440}]}
    draft = validate_holdout_boxes(payload, None, image_path)
    assert draft["expected_count"] == 1
    assert draft["cards"][0]["id"] == 1
    assert draft["cards"][0]["corners"] == [None] * 4
    assert draft["cards"][0]["visibility"] is None
    assert draft["review"]["status"] == "draft"
    assert validate_holdout_boxes({"cards": []}, None, image_path)["expected_count"] == 0
    draft["cards"][0]["corners"][0] = [70, 60]
    with pytest.raises(ValueError, match="corner or verified"):
        validate_holdout_boxes(payload, draft, image_path)


def test_new_holdout_box_route_creates_a_resumable_corner_draft(tmp_path: Path) -> None:
    root = tmp_path / "holdout"
    root.mkdir()
    image_path = holdout_photo(root)
    (root / "annotations" / "new-photo.json").unlink()
    server = ThreadingHTTPServer(("127.0.0.1", 0), build_handler(root))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        with urlopen(base + "/boxes") as response:
            assert b"BulkMint card annotator" in response.read()
        with urlopen(base) as response:
            assert b"/boxes" in response.read()
        payload = json.dumps(
            {
                "mode": "boxes",
                "base_sha256": None,
                "cards": [{"x": 70, "y": 60, "width": 280, "height": 440}],
            }
        ).encode()
        request = Request(
            base + "/api/annotations/" + image_path.name,
            payload,
            {"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            saved = json.load(response)
        assert saved["cards"][0]["corners"] == [None] * 4
        assert saved["cards"][0]["id"] == 1
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_corner_editor_rejects_crossed_or_duplicate_points(tmp_path: Path) -> None:
    image_path = holdout_photo(tmp_path)
    existing = json.loads((tmp_path / "annotations" / "new-photo.json").read_text())
    card = dict(existing["cards"][0])
    card["corner_status"] = ["visible"] * 4
    card["corners"] = [[70, 60], [350, 500], [350, 60], [70, 500]]
    with pytest.raises(ValueError, match="quadrilateral"):
        validate_holdout_update({"cards": [card]}, existing, image_path)
    card["corners"] = [[70, 60], [350, 60], [350, 60], [70, 500]]
    with pytest.raises(ValueError, match="quadrilateral"):
        validate_holdout_update({"cards": [card]}, existing, image_path)
    card["corners"] = [[70, 60], [350, 60], None, [70, 500]]
    card["corner_status"][2] = "occluded"
    updated = validate_holdout_update({"cards": [card]}, existing, image_path)
    assert updated["cards"][0]["corners"][2] is None


def test_holdout_corner_save_keeps_backup_and_rejects_stale_edit(tmp_path: Path) -> None:
    root = tmp_path / "holdout"
    root.mkdir()
    holdout_photo(root)
    label_path = root / "annotations" / "new-photo.json"
    existing = json.loads(label_path.read_text())
    existing["cards"][0]["id"] = "kept-id"
    label_path.write_text(json.dumps(existing))
    before = label_path.read_bytes()
    card = dict(existing["cards"][0])
    card["corners"] = [[70, 60], [350, 60], [350, 500], [70, 500]]
    card["corner_status"] = ["visible"] * 4
    payload = json.dumps({"base_sha256": sha256(before).hexdigest(), "cards": [card]}).encode()
    server = ThreadingHTTPServer(("127.0.0.1", 0), build_handler(root))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/annotations/new-photo.jpg"
        request = Request(url, payload, {"Content-Type": "application/json"}, method="POST")
        with urlopen(request) as response:
            assert response.status == 200
        saved = json.loads(label_path.read_text())
        assert saved["cards"][0]["id"] == "kept-id"
        assert saved["cards"][0]["corners"] == card["corners"]
        backups = list((root / "annotation_history" / "new-photo").glob("*.json"))
        assert len(backups) == 1 and backups[0].read_bytes() == before
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_corner_error_uses_cyclic_alignment_and_requires_four_points() -> None:
    labeled = [[10, 10], [110, 10], [110, 210], [10, 210]]
    predicted = labeled[1:] + labeled[:1]
    assert polygon_iou(predicted, labeled) == pytest.approx(1)
    assert corner_localization_error(predicted, labeled) == pytest.approx(0)
    assert corner_localization_error(predicted, labeled[:3] + [None]) is None


def test_confirmed_usable_denominator_includes_misses_and_unscored(tmp_path: Path) -> None:
    (tmp_path / "annotations").mkdir()
    cards = [
        {
            "visibility": "fully_visible",
            "needs_reposition": False,
            "corners": [None, None, None, None],
        }
        for _ in range(3)
    ]
    (tmp_path / "annotations" / "photo.json").write_text(json.dumps({"cards": cards}))
    detections = [{"needs_reposition": False}, {"needs_reposition": False}]
    matches = [
        {
            "prediction": 0,
            "label": 0,
            "box_iou": 0.9,
            "raw_polygon_iou": None,
            "crop_polygon_iou": None,
        },
        {
            "prediction": 1,
            "label": 1,
            "box_iou": 0.8,
            "raw_polygon_iou": None,
            "crop_polygon_iou": None,
        },
    ]
    captured = {
        "images": [
            {
                "image": "photo.jpg",
                "versions": {
                    "final_v2": {"detections": detections, "matches": matches, "latency_ms": 50}
                },
            }
        ]
    }
    reviews = {
        "images": {
            "photo.jpg": {
                "0": {"ground_truth_id": 0, "visibility": "fully_visible", "usable_crop": "pass"},
                "1": {
                    "ground_truth_id": 1,
                    "visibility": "fully_visible",
                    "usable_crop": "unscored",
                },
            }
        }
    }
    result = summarize_version(captured, tmp_path, "final_v2", reviews)
    usable = result["fully_visible_usable"]
    assert usable["all_ground_truth_cards"] == 3
    assert usable["confirmed_pass"] == 1
    assert usable["unscored_matched"] == 1
    assert usable["missed"] == 1
    assert usable["confirmed_rate"] == 0.3333
    assert usable["scored_only_rate"] == 1.0


def test_versioned_detectors_keep_original_regression_counts() -> None:
    verify_versions()
    fixtures = (("real-nine-card.png", "image/png", 9), ("tight-ten-card.webp", "image/webp", 10))
    for name, content_type, expected in fixtures:
        content = (
            Path(__file__).parent / "card_detection_dataset" / "regression" / "images" / name
        ).read_bytes()
        source = ImageObject(content, content_type, Path(name).suffix[1:], len(content), "0" * 64)
        image = ValidatedImage(source, source)
        assert FinalV2Detector().detect(image).count == expected
        assert JointDetector().detect(image).count == expected
