"""Apply the owner-approved November 2026 holdout annotation review once.

The hash-checked source backup is immutable. No detector is imported or run here.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.scripts.holdout_dataset import DEFAULT_ROOT, validate_dataset

TAGS = {
    1: ["dark_background", "close_spacing"],
    2: ["dark_background", "grid", "close_spacing"],
    3: ["dark_background", "grid", "close_spacing"],
    4: ["dark_background", "rotated", "mixed_spacing"],
    5: ["mixed_background", "keyboard_visible", "grid"],
    6: ["dark_background", "rotated", "mixed_spacing"],
    7: ["dark_background", "grid"],
    8: ["dark_background", "rotated", "overlap"],
    9: ["dark_background", "frame_clipped"],
    10: ["negative", "dark_background", "keyboard_visible", "non_card_object"],
}

# Image 08 card IDs follow the immutable source backup, not polygon position.
OCCLUDED: dict[int, tuple[int, ...]] = {
    1: (1, 2),  # Drum Kingdom under X. Drake and Charlotte Angel.
    5: (0, 3),  # BB under Guernica and Charlotte Oven.
    7: (1,),  # Charlotte Angel under Charlotte Oven.
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def box_from_points(card: dict[str, Any], width: int, height: int) -> None:
    """Bound verified corners; retain the original rectangle for provenance."""
    card["historical_box"] = {key: card[key] for key in ("x", "y", "width", "height")}
    points = [point for point in card["corners"] if point is not None]
    if len(points) == 4:
        left = max(0, math.floor(min(point[0] for point in points)))
        top = max(0, math.floor(min(point[1] for point in points)))
        right = min(width, math.ceil(max(point[0] for point in points)) + 1)
        bottom = min(height, math.ceil(max(point[1] for point in points)) + 1)
    else:
        # A clipped/occluded card has no inferred complete polygon. Start with
        # the human-drawn visible-extent rectangle and include verified points.
        old = card["historical_box"]
        left = max(0, math.floor(min(old["x"], *(point[0] for point in points))))
        top = max(0, math.floor(min(old["y"], *(point[1] for point in points))))
        right = min(
            width,
            math.ceil(max(old["x"] + old["width"], *(point[0] for point in points))) + 1,
        )
        bottom = min(
            height,
            math.ceil(max(old["y"] + old["height"], *(point[1] for point in points))) + 1,
        )
    card.update(x=left, y=top, width=right - left, height=bottom - top)


def main() -> None:
    root = DEFAULT_ROOT
    if (root / "frozen_v1").exists():
        raise ValueError("Refusing to change a frozen holdout")
    backup = root / "annotation_review/source_backup"
    manifest = json.loads((root / "annotation_review/source_backup_manifest.json").read_text())
    labels = sorted((root / "annotations").glob("holdout_*.json"))
    if len(labels) != 10:
        raise ValueError("Expected ten draft annotations")
    now = datetime.now(UTC).isoformat()
    rewritten: dict[Path, dict[str, Any]] = {}
    for photo, path in enumerate(labels, 1):
        original = backup / path.name
        expected = manifest["annotation_files"][path.name]["sha256"]
        if sha256(original) != expected or sha256(path) != expected:
            raise ValueError(f"Original/manual annotation hash mismatch: {path.name}")
        annotation = json.loads(path.read_text())
        cards = annotation["cards"]
        if photo == 10:
            if len(cards) != 1 or cards[0].get("id") != 1:
                raise ValueError("Unexpected photo-10 negative-scene annotation")
            cards.clear()
        if photo == 3:
            cards[4]["visibility"] = "fully_visible"  # Aphelandra.
        if photo == 6:
            cards[0]["visibility"] = "fully_visible"  # Scratchmen Apoo.
        if photo == 8:
            if [card["id"] for card in cards] != list(range(1, 8)):
                raise ValueError("Photo-08 card identities changed")
            for card in cards:
                identifier = card["id"]
                card["overlapping"] = True
                if identifier in {4, 6}:  # Guernica, Charlotte Oven: on top.
                    card["visibility"] = "fully_visible"
                    card["needs_reposition"] = False
                    card["reposition_reason"] = None
                else:
                    card["visibility"] = "overlapping"
                    card["needs_reposition"] = True
                    card["reposition_reason"] = "Physical card border is occluded by another card"
                if identifier in OCCLUDED:
                    card["historical_corners"] = [point[:] for point in card["corners"]]
                    for position in OCCLUDED[identifier]:
                        card["corners"][position] = None
                        card["corner_status"][position] = "occluded"
                    card["corner_note"] = (
                        "Physical corner(s) hidden by another card; original clicked "
                        "coordinates retained in historical_corners and source backup."
                    )
                elif identifier in {2, 3}:
                    card["corner_note"] = (
                        "All four physical corners visible; a different card occludes "
                        "part of an outer edge."
                    )
        if photo == 9:
            for card in cards[:2]:
                card["visibility"] = "frame_clipped"
                card["frame_clipped"] = True
                card["needs_reposition"] = True
                card["reposition_reason"] = "Top physical border and corners leave the photograph"
                card["historical_corners"] = [point[:] for point in card["corners"]]
                for position in (0, 1):
                    card["corners"][position] = None
                    card["corner_status"][position] = "frame_clipped"
                card["corner_note"] = (
                    "Both top physical corners lie outside the photograph; original "
                    "frame-edge clicks retained in historical_corners and source backup."
                )
        for card in cards:
            if photo != 8:
                card["overlapping"] = False
            card["frame_clipped"] = photo == 9 and card["id"] in {1, 2}
            if card["visibility"] == "fully_visible":
                card["needs_reposition"] = False
                card["reposition_reason"] = None
            elif card["needs_reposition"] is not True:
                card["needs_reposition"] = True
            box_from_points(card, annotation["image_width"], annotation["image_height"])
        annotation["expected_count"] = len(cards)
        annotation["tags"] = TAGS[photo]
        annotation["review"] = {
            "status": "verified",
            "reviewer": "dataset owner approval with Codex native-resolution audit",
            "verified_at": now,
        }
        rewritten[path] = annotation
    # Validate candidate files in an isolated directory before touching live labels.
    with tempfile.TemporaryDirectory(prefix="bulkmint-holdout-finalize-") as temporary:
        staging = Path(temporary)
        (staging / "images").mkdir()
        (staging / "annotations").mkdir()
        for image in (root / "images").glob("holdout_*.jpg"):
            shutil.copy2(image, staging / "images" / image.name)
        for path, annotation in rewritten.items():
            (staging / "annotations" / path.name).write_text(
                json.dumps(annotation, indent=2) + "\n"
            )
        validate_dataset(staging, require_review=True)
    for path, annotation in rewritten.items():
        path.write_text(json.dumps(annotation, indent=2) + "\n")
    validate_dataset(root, require_review=True)
    print("Updated and strictly validated 10 holdout draft annotations; source backup unchanged.")


if __name__ == "__main__":
    main()
