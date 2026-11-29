"""Accept reviewed development-v2 labels and freeze them without changing source labels."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from scripts.holdout_dataset import validate_card
from scripts.prepare_development_v2 import (
    BOX_KEYS,
    DATASET,
    REVIEW,
    polygon_bbox,
    sha256,
    verify_sources,
)


def accepted_annotation(proposal: dict[str, Any]) -> dict[str, Any]:
    """Apply the dataset owner's explicit 2026-11-29 review decisions."""
    annotation = json.loads(json.dumps(proposal))
    name = Path(annotation["image"]).stem
    cards = annotation["cards"]
    if name == "01-two-cards-dark":
        leo = cards[1]
        leo["corner_note"] = "Lower-right physical corner is outside the frame; no point inferred."
        leo.update(x=929, y=211, width=607, height=860)
        leo["bbox_source"] = "historical_box_extended_to_visible_corner_and_frame"
    if name == "02-four-sideways":
        for index, uncertain in ((0, (0, 1)), (3, (2, 3))):
            card = cards[index]
            card.update(
                visibility="frame_clipped",
                overlapping=False,
                frame_clipped=True,
                needs_reposition=True,
                reposition_reason=(
                    "Physical border intersects photograph frame; reposition and retake"
                ),
                polygon_scored=False,
                corner_note=(
                    "Frame-side manual coordinates retained for history; "
                    "physical corners uncertain and unscored."
                ),
            )
            for position in uncertain:
                card["corner_status"][position] = "uncertain"
                card["corners"][position] = None
        # The visible upper and left borders and the frame limit determine this box.
        cards[3].update(x=315, y=1162, width=518, height=374)
        cards[3]["bbox_source"] = "verified_visible_geometry_and_frame"
        cards[0]["bbox_source"] = "historical_box_covers_visible_geometry"
    if name == "04-four-cards-with-mouse":
        buggy = cards[3]
        buggy.update(
            visibility="fully_visible",
            overlapping=False,
            frame_clipped=False,
            needs_reposition=False,
            reposition_reason=None,
        )
        buggy.update(polygon_bbox(buggy["corners"]) or {})
        buggy["bbox_source"] = "verified_polygon_minmax"
    if name == "06-five-overlapping-cards":
        margarita = cards[3]
        margarita.update(polygon_bbox(margarita["corners"]) or {})
        margarita["bbox_source"] = "verified_visible_polygon_minmax"
    for card in cards:
        card.setdefault(
            "polygon_scored",
            all(
                point is not None and status == "visible"
                for point, status in zip(card["corners"], card["corner_status"], strict=True)
            ),
        )
        if card["visibility"] == "fully_visible" and not card["polygon_scored"]:
            raise ValueError(f"Fully visible card lacks verified corners: {name}")
        if card["polygon_scored"] and polygon_bbox(card["corners"]) is None:
            raise ValueError(f"Scored polygon invalid: {name}")
        if card["polygon_scored"] and any(status != "visible" for status in card["corner_status"]):
            raise ValueError(f"Unverified corner scored: {name}")
    annotation["review"] = {
        "status": "verified",
        "reviewer": "Dataset owner approval in conversation, 2026-11-29",
        "verified_at": datetime.now(UTC).isoformat(),
        "basis": "15-page visual review and explicit photo 01, 02, 04, 06 decisions",
    }
    annotation["annotation_basis"] = "manual_physical_corners_and_owner_approved_metadata"
    return annotation


def validate_accepted(dataset: Path, review: Path) -> dict[str, Any]:
    v1 = verify_sources(dataset, review)
    accepted = review / "accepted_annotations"
    names = {f"{Path(name).stem}.json" for name in v1["images"]}
    if {path.name for path in accepted.glob("*.json")} != names:
        raise ValueError("Accepted annotation file set differs from frozen_v1 images")
    total = scored = full = incomplete = 0
    excluded = []
    for image_name in sorted(v1["images"]):
        stem = Path(image_name).stem
        source = json.loads((review / "source_backup" / f"{stem}.json").read_text())
        annotation = json.loads((accepted / f"{stem}.json").read_text())
        proposal = json.loads((review / "proposed_annotations" / f"{stem}.json").read_text())
        expected = accepted_annotation(proposal)
        expected.pop("review")
        actual = dict(annotation)
        actual.pop("review", None)
        if actual != expected:
            raise ValueError(f"Accepted label differs from approved decisions: {stem}")
        with Image.open(dataset / "development/images" / image_name) as image:
            width, height = image.size
        if annotation["version"] != 2 or annotation["image"] != image_name:
            raise ValueError(f"Bad annotation identity: {stem}")
        if annotation["image_width"] != width or annotation["image_height"] != height:
            raise ValueError(f"Bad image dimensions: {stem}")
        cards = annotation["cards"]
        if len(cards) != len(source["cards"]) or annotation["expected_count"] != len(cards):
            raise ValueError(f"Card count changed: {stem}")
        if annotation["tags"] != proposal["tags"]:
            raise ValueError(f"Approved image tags changed: {stem}")
        for index, (card, original) in enumerate(zip(cards, source["cards"], strict=True)):
            if card["corners"] != original["corners"]:
                allowed = stem == "02-four-sideways" and index in (0, 3)
                if not allowed or any(
                    current != previous and not (current is None and status == "uncertain")
                    for current, previous, status in zip(
                        card["corners"], original["corners"], card["corner_status"], strict=True
                    )
                ):
                    raise ValueError(f"Manual corner coordinates changed: {stem} card {index}")
            if card["historical_box"] != {key: original[key] for key in BOX_KEYS}:
                raise ValueError(f"Historical box changed: {stem} card {index}")
            validate_card(card, width, height, image_name, index)
            if card["visibility"] == "fully_visible":
                full += 1
                if not card["polygon_scored"]:
                    raise ValueError(f"Fully visible polygon unscored: {stem} card {index}")
            else:
                incomplete += 1
                if not card["needs_reposition"]:
                    raise ValueError(
                        f"Incomplete card not marked for reposition: {stem} card {index}"
                    )
            if card["polygon_scored"]:
                scored += 1
                if polygon_bbox(card["corners"]) is None or any(
                    status != "visible" for status in card["corner_status"]
                ):
                    raise ValueError(f"Invalid verified polygon: {stem} card {index}")
                derived = polygon_bbox(card["corners"])
                assert derived is not None
                if (
                    card["visibility"] == "fully_visible"
                    and any(card[key] != derived[key] for key in BOX_KEYS)
                    and card.get("bbox_source") != "historical_box_covers_visible_geometry"
                ):
                    raise ValueError(f"Box inconsistent with polygon: {stem} card {index}")
            else:
                excluded.append({"image": image_name, "card_index": index})
            total += 1
        boxes = [tuple(card[key] for key in BOX_KEYS) for card in cards]
        if len(boxes) != len(set(boxes)):
            raise ValueError(f"Duplicate boxes: {stem}")
        if annotation["review"]["status"] != "verified":
            raise ValueError(f"Review pending: {stem}")
    if (total, full, incomplete, scored) != (77, 72, 5, 74):
        raise ValueError(f"Unexpected counts: {total}, {full}, {incomplete}, {scored}")
    return {
        "images": len(names),
        "cards": total,
        "fully_visible": full,
        "incomplete": incomplete,
        "scored_polygons": scored,
        "excluded_polygons": excluded,
    }


def main() -> None:
    verify_sources(DATASET, REVIEW)
    accepted = REVIEW / "accepted_annotations"
    if accepted.exists():
        raise ValueError("Accepted annotations already exist; refusing overwrite")
    accepted.mkdir()
    try:
        for source in sorted((REVIEW / "proposed_annotations").glob("*.json")):
            data = accepted_annotation(json.loads(source.read_text()))
            (accepted / source.name).write_text(json.dumps(data, indent=2) + "\n")
        validation = validate_accepted(DATASET, REVIEW)
        freeze = DATASET / "development/frozen_v2"
        if freeze.exists():
            raise ValueError("Frozen_v2 already exists")
        freeze.mkdir()
        (freeze / "annotations").mkdir()
        manifest: dict[str, Any] = {
            "version": 2,
            "split": "development",
            "frozen_at_utc": datetime.now(UTC).isoformat(),
            "frozen_v1_manifest_sha256": sha256(DATASET / "development/frozen_v1/manifest.json"),
            "source_backup_manifest_sha256": sha256(REVIEW / "source_backup_manifest.json"),
            "validation": validation,
            "images": {},
        }
        for image in sorted((DATASET / "development/images").glob("*.jpg")):
            label = accepted / f"{image.stem}.json"
            shutil.copyfile(label, freeze / "annotations" / label.name)
            manifest["images"][image.name] = {
                "image_sha256": sha256(image),
                "annotation_sha256": sha256(label),
            }
        (freeze / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(
            json.dumps(
                {"validation": validation, "manifest_sha256": sha256(freeze / "manifest.json")},
                indent=2,
            )
        )
    except Exception:
        if accepted.exists() and not any((DATASET / "development/frozen_v2").glob("*")):
            shutil.rmtree(accepted)
        raise


if __name__ == "__main__":
    main()
