"""Regression checks for the owner-approved development-v2 decisions."""

import json
from pathlib import Path

from scripts.freeze_development_v2 import DATASET, REVIEW, accepted_annotation, validate_accepted
from scripts.prepare_development_v2 import sha256


def test_approved_frame_clipped_corners_are_not_scored() -> None:
    path = REVIEW / "proposed_annotations/02-four-sideways.json"
    proposal = json.loads(path.read_text())
    source = json.loads((REVIEW / "source_backup" / path.name).read_text())
    accepted = accepted_annotation(proposal)
    for index, uncertain in ((0, (0, 1)), (3, (2, 3))):
        card = accepted["cards"][index]
        assert card["visibility"] == "frame_clipped"
        assert card["frame_clipped"] and not card["overlapping"]
        assert card["needs_reposition"] and not card["polygon_scored"]
        assert all(card["corners"][position] is None for position in uncertain)
        assert all(
            source["cards"][index]["corners"][position] is not None for position in uncertain
        )


def test_frozen_v2_validates_and_v1_hash_is_unchanged() -> None:
    summary = validate_accepted(DATASET, REVIEW)
    assert (summary["images"], summary["cards"], summary["fully_visible"]) == (14, 77, 72)
    assert summary["scored_polygons"] == 74
    manifest = json.loads((DATASET / "development/frozen_v2/manifest.json").read_text())
    assert manifest["validation"] == summary
    assert manifest["frozen_v1_manifest_sha256"] == sha256(
        DATASET / "development/frozen_v1/manifest.json"
    )
    assert all(
        sha256(DATASET / "development/frozen_v2/annotations" / f"{Path(name).stem}.json")
        == item["annotation_sha256"]
        for name, item in manifest["images"].items()
    )
