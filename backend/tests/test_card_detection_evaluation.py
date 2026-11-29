import hashlib
import json
from pathlib import Path

import pytest

import scripts.evaluate_card_detection as evaluation
from scripts.evaluate_card_detection import (
    Box,
    evaluate_split,
    iou,
    match_boxes,
    summarize_manual_crop_reviews,
    verify_frozen_dataset,
)


def test_one_to_one_matching_counts_duplicate_prediction_as_false_positive() -> None:
    labels = [Box(0, 0, 100, 150), Box(150, 0, 100, 150)]
    predictions = [Box(0, 0, 100, 150), Box(2, 2, 100, 150), Box(150, 0, 100, 150)]
    matches = match_boxes(predictions, labels, 0.5)
    assert len(matches) == 2
    assert {prediction for prediction, _, _ in matches} == {0, 2}
    assert iou(labels[0], labels[1]) == 0


def test_empty_development_split_reports_no_accuracy_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "development" / "images").mkdir(parents=True)
    monkeypatch.setattr(evaluation, "DATASET", tmp_path)
    report = evaluate_split("development", 0.5)
    assert report["images_evaluated"] == 0
    assert report["labeled_cards"] == 0
    assert report["precision"] is None
    assert report["recall"] is None
    assert report["f1"] is None


def test_manual_crop_quality_is_separate_from_detection_match() -> None:
    rows = [
        {
            "image": "photo.jpg",
            "detected": 2,
            "matches": [{"prediction": 0, "label": 0, "iou": 0.95}],
            "fully_visible_labels": [0],
        }
    ]
    reviews = {
        "version": 1,
        "images": {
            "photo.jpg": {
                "0": {
                    "boundary_complete": False,
                    "single_card": True,
                    "upright": False,
                    "usable": False,
                }
            }
        },
    }
    result = summarize_manual_crop_reviews(rows, reviews)
    assert result["metrics"]["usable"] == {"passed": 0, "reviewed": 1, "rate": 0.0}
    assert result["metrics"]["boundary_complete"]["rate"] == 0.0
    assert result["metrics"]["single_card"]["rate"] == 1.0


def test_unreviewed_crop_metrics_have_no_rate() -> None:
    result = summarize_manual_crop_reviews([], None)
    assert result["metrics"]["usable"]["rate"] is None


def test_frozen_benchmark_rejects_changed_annotation(tmp_path: Path) -> None:
    (tmp_path / "images").mkdir()
    (tmp_path / "annotations").mkdir()
    frozen = tmp_path / "frozen_v1"
    (frozen / "annotations").mkdir(parents=True)
    (tmp_path / "images" / "photo.jpg").write_bytes(b"image")
    (tmp_path / "annotations" / "photo.json").write_bytes(b"changed")
    (frozen / "annotations" / "photo.json").write_bytes(b"original")
    (frozen / "manifest.json").write_text(
        json.dumps(
            {
                "images": {
                    "photo.jpg": {
                        "image_sha256": hashlib.sha256(b"image").hexdigest(),
                        "annotation_sha256": hashlib.sha256(b"original").hexdigest(),
                    }
                }
            }
        )
    )
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_frozen_dataset(tmp_path)
