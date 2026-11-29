import os
import shutil

from scripts.prepare_development_v2 import (
    DATASET,
    REVIEW,
    match_cards,
    polygon_bbox,
    verify_sources,
)


def test_v2_correspondence_uses_geometry_when_card_order_changes() -> None:
    frozen = [
        {"x": 10, "y": 10, "width": 100, "height": 150},
        {"x": 210, "y": 10, "width": 100, "height": 150},
    ]
    manually_drawn = [
        {"x": 211, "y": 11, "width": 99, "height": 149},
        {"x": 9, "y": 11, "width": 101, "height": 149},
    ]
    matches = match_cards(frozen, manually_drawn)
    assert [index for index, _, _ in matches] == [1, 0]
    assert all(score > 0.95 for _, score, _ in matches)


def test_polygon_bbox_accepts_clockwise_cyclic_start_without_reordering() -> None:
    corners = [[110, 10], [112, 210], [10, 212], [8, 12]]
    original = [point.copy() for point in corners]
    assert polygon_bbox(corners) == {"x": 8, "y": 10, "width": 104, "height": 202}
    assert corners == original
    assert polygon_bbox([[10, 10], [110, 210], [110, 10], [10, 210]]) is None


def test_v2_sources_verify_without_failed_holdout_draft(tmp_path) -> None:
    """The checkpoint must reproduce without committing duplicate holdout photos."""
    dataset = tmp_path / "dataset"
    for relative in (
        "development/images",
        "development/annotations",
        "development/frozen_v1",
    ):
        shutil.copytree(DATASET / relative, dataset / relative, copy_function=os.link)
    review = dataset / "development/v2_annotation_review"
    review.mkdir(parents=True)
    shutil.copytree(REVIEW / "source_backup", review / "source_backup", copy_function=os.link)
    shutil.copyfile(REVIEW / "source_backup_manifest.json", review / "source_backup_manifest.json")
    assert not (dataset / "holdout").exists()
    assert len(verify_sources(dataset, review)["images"]) == 14
