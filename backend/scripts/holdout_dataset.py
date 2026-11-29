"""Validate, preview, and freeze human holdout labels without invoking a detector."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

DATASET = Path(__file__).resolve().parents[1] / "tests" / "card_detection_dataset"
DEFAULT_ROOT = DATASET / "holdout"
SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
VISIBILITY = {"fully_visible", "overlapping", "frame_clipped"}
CORNER_NAMES = ("top_left", "top_right", "bottom_right", "bottom_left")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def images_in(root: Path) -> list[Path]:
    folder = root / "images"
    if not folder.is_dir():
        raise ValueError(f"Missing holdout image directory: {folder}")
    images = sorted(path for path in folder.iterdir() if path.suffix.lower() in SUFFIXES)
    if len({path.stem for path in images}) != len(images):
        raise ValueError("Two holdout photographs share one annotation stem")
    return images


def scaffold_box_annotations(root: Path) -> int:
    """Add unanswered human-review fields to boxes drawn by the local editor."""
    if (root / "frozen_v1").exists():
        raise ValueError("Frozen holdout labels cannot be scaffolded")
    changed = 0
    for path in images_in(root):
        label = root / "annotations" / f"{path.stem}.json"
        if not label.is_file():
            raise ValueError(f"Draw independent boxes first: {label}")
        annotation = json.loads(label.read_text())
        cards = annotation.get("cards")
        if not isinstance(cards, list):
            raise ValueError(f"Invalid box annotation: {label}")
        if annotation.get("review") is not None or any(
            "corners" in card or "visibility" in card for card in cards
        ):
            raise ValueError(f"Refusing to overwrite holdout metadata: {label}")
        annotation["tags"] = []
        annotation["review"] = {"status": "draft", "reviewer": "", "verified_at": None}
        for card in cards:
            card.update(
                {
                    "visibility": None,
                    "overlapping": None,
                    "frame_clipped": None,
                    "needs_reposition": None,
                    "reposition_reason": None,
                    "corners": [None, None, None, None],
                    "corner_status": ["unmarked", "unmarked", "unmarked", "unmarked"],
                    "corner_note": "",
                }
            )
        label.write_text(json.dumps(annotation, indent=2) + "\n")
        changed += 1
    return changed


def validate_card(card: Any, width: int, height: int, name: str, index: int) -> None:
    where = f"{name} card {index}"
    if not isinstance(card, dict):
        raise ValueError(f"{where}: card must be an object")
    for key in ("x", "y", "width", "height"):
        if type(card.get(key)) is not int:
            raise ValueError(f"{where}: {key} must be an integer pixel coordinate")
    x, y, box_width, box_height = (card[key] for key in ("x", "y", "width", "height"))
    if x < 0 or y < 0 or box_width <= 0 or box_height <= 0:
        raise ValueError(f"{where}: invalid box")
    if x + box_width > width or y + box_height > height:
        raise ValueError(f"{where}: box extends outside the photograph")
    visibility = card.get("visibility")
    if visibility not in VISIBILITY:
        raise ValueError(f"{where}: visibility must be one of {sorted(VISIBILITY)}")
    if type(card.get("overlapping")) is not bool or type(card.get("frame_clipped")) is not bool:
        raise ValueError(f"{where}: overlapping and frame_clipped must be booleans")
    if visibility == "overlapping" and not card["overlapping"]:
        raise ValueError(f"{where}: overlapping visibility requires overlapping=true")
    if visibility == "frame_clipped" and not card["frame_clipped"]:
        raise ValueError(f"{where}: frame_clipped visibility requires frame_clipped=true")
    if card["frame_clipped"] and visibility != "frame_clipped":
        raise ValueError(f"{where}: a clipped card must have frame_clipped visibility")
    if type(card.get("needs_reposition")) is not bool:
        raise ValueError(f"{where}: needs_reposition must be boolean")
    reason = card.get("reposition_reason")
    if card["needs_reposition"] and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError(f"{where}: give a reposition_reason")
    if visibility != "fully_visible" and not card["needs_reposition"]:
        raise ValueError(f"{where}: incomplete cards require repositioning")
    if not card["needs_reposition"] and reason is not None:
        raise ValueError(f"{where}: reposition_reason must be null when no retake is needed")
    corners = card.get("corners")
    if not isinstance(corners, list) or len(corners) != 4:
        raise ValueError(f"{where}: corners must list four card-native positions")
    corner_status = card.get("corner_status")
    if corner_status is not None:
        if not isinstance(corner_status, list) or len(corner_status) != 4:
            raise ValueError(f"{where}: corner_status must contain four entries")
        for position, (point, status) in enumerate(zip(corners, corner_status, strict=True)):
            if status not in {"visible", "occluded", "frame_clipped", "uncertain", "unmarked"}:
                raise ValueError(f"{where}: invalid corner_status at {position}")
            if (point is None) == (status == "visible"):
                raise ValueError(f"{where}: corner point/status disagree at {position}")
            if point is None and status == "unmarked":
                raise ValueError(f"{where}: corner {position} is not explicitly marked")
    visible_corners = []
    for corner_name, point in zip(CORNER_NAMES, corners, strict=True):
        if point is None:
            continue
        if (
            not isinstance(point, list)
            or len(point) != 2
            or any(type(value) not in (int, float) for value in point)
        ):
            raise ValueError(f"{where}: {corner_name} must be [x, y] or null")
        px, py = point
        if not (0 <= px < width and 0 <= py < height):
            raise ValueError(f"{where}: {corner_name} lies outside the photograph")
        if not (x - 2 <= px <= x + box_width + 2 and y - 2 <= py <= y + box_height + 2):
            raise ValueError(f"{where}: {corner_name} lies outside the visible box")
        visible_corners.append(point)
    if any(point is None for point in corners) and not card.get("corner_note"):
        raise ValueError(f"{where}: explain any unscored physical corner in corner_note")
    if len(visible_corners) == 4:
        if len({tuple(point) for point in visible_corners}) != 4:
            raise ValueError(f"{where}: four physical corners must be distinct")
        polygon = np.asarray(corners, dtype=np.float32)
        if not cv2.isContourConvex(polygon) or abs(cv2.contourArea(polygon)) < 10:
            raise ValueError(f"{where}: four corners do not form a valid convex polygon")


def validate_dataset(
    root: Path, *, require_review: bool = False
) -> tuple[list[Path], dict[str, Any]]:
    images = images_in(root)
    annotations = root / "annotations"
    if not annotations.is_dir():
        raise ValueError(f"Missing annotation directory: {annotations}")
    image_stems = {path.stem for path in images}
    labels = {path.stem for path in annotations.glob("*.json")}
    if image_stems != labels:
        raise ValueError(
            f"Missing labels: {sorted(image_stems - labels)}; "
            f"orphan labels: {sorted(labels - image_stems)}"
        )
    seen_hashes: dict[str, str] = {}
    annotations_by_name = {}
    for path in images:
        digest = sha256(path)
        if digest in seen_hashes:
            raise ValueError(f"Exact duplicate images: {seen_hashes[digest]} and {path.name}")
        seen_hashes[digest] = path.name
        with Image.open(path) as image:
            width, height = image.size
            orientation = image.getexif().get(274, 1)
        if orientation != 1:
            raise ValueError(
                f"{path.name}: export upright pixels before annotating (EXIF {orientation})"
            )
        annotation = json.loads((annotations / f"{path.stem}.json").read_text())
        if not isinstance(annotation, dict):
            raise ValueError(f"{path.name}: annotation must be an object")
        if (
            annotation.get("version") != 1
            or annotation.get("image") != path.name
            or annotation.get("image_width") != width
            or annotation.get("image_height") != height
        ):
            raise ValueError(f"{path.name}: annotation identity, dimensions, or version mismatch")
        cards = annotation.get("cards")
        if not isinstance(cards, list) or annotation.get("expected_count") != len(cards):
            raise ValueError(f"{path.name}: expected_count must equal the number of visible cards")
        if not isinstance(annotation.get("tags"), list) or any(
            not isinstance(tag, str) for tag in annotation["tags"]
        ):
            raise ValueError(f"{path.name}: tags must be a list of collection conditions")
        for index, card in enumerate(cards):
            validate_card(card, width, height, path.name, index)
        boxes = [tuple(card[key] for key in ("x", "y", "width", "height")) for card in cards]
        if len(boxes) != len(set(boxes)):
            raise ValueError(f"{path.name}: duplicate card boxes")
        review = annotation.get("review")
        if require_review:
            if (
                not isinstance(review, dict)
                or review.get("status") != "verified"
                or not isinstance(review.get("reviewer"), str)
                or not review["reviewer"].strip()
                or not isinstance(review.get("verified_at"), str)
            ):
                raise ValueError(f"{path.name}: human review sign-off is required before freeze")
            try:
                verified_at = datetime.fromisoformat(review["verified_at"].replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError(f"{path.name}: review timestamp must be ISO 8601") from error
            if verified_at.tzinfo is None:
                raise ValueError(f"{path.name}: review timestamp needs a timezone")
        annotations_by_name[path.name] = annotation
    for split in ("development", "regression"):
        for other in (DATASET / split / "images").glob("*"):
            if other.suffix.lower() in SUFFIXES and sha256(other) in seen_hashes:
                raise ValueError(
                    f"Holdout contains a byte-identical {split} photograph: {other.name}"
                )
    return images, annotations_by_name


def freeze(root: Path, reviewer: str) -> Path:
    images, annotations = validate_dataset(root, require_review=True)
    if not images:
        raise ValueError("Cannot freeze an empty holdout")
    if not reviewer.strip():
        raise ValueError("A human freeze reviewer name is required")
    frozen = root / "frozen_v1"
    if frozen.exists():
        raise ValueError(f"Refusing to overwrite existing freeze: {frozen}")
    frozen.mkdir()
    (frozen / "annotations").mkdir()
    manifest: dict[str, Any] = {
        "version": 1,
        "split": "holdout",
        "frozen_at_utc": datetime.now(UTC).isoformat(),
        "freeze_reviewer": reviewer.strip(),
        "images": {},
    }
    for path in images:
        source = root / "annotations" / f"{path.stem}.json"
        shutil.copy2(source, frozen / "annotations" / source.name)
        manifest["images"][path.name] = {
            "image_sha256": sha256(path),
            "annotation_sha256": sha256(source),
            "labeled_cards": len(annotations[path.name]["cards"]),
        }
    (frozen / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify_freeze(root)
    return frozen / "manifest.json"


def verify_freeze(root: Path) -> dict[str, Any]:
    manifest_path = root / "frozen_v1" / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Holdout is not frozen; detector evaluation is prohibited")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("version") != 1 or manifest.get("split") != "holdout":
        raise ValueError("Invalid holdout freeze manifest")
    images, annotations = validate_dataset(root, require_review=True)
    if {path.name for path in images} != set(manifest.get("images", {})):
        raise ValueError("Frozen holdout image set changed")
    for path in images:
        label = root / "annotations" / f"{path.stem}.json"
        copy = root / "frozen_v1" / "annotations" / label.name
        entry = manifest["images"][path.name]
        if (
            sha256(path) != entry["image_sha256"]
            or sha256(label) != entry["annotation_sha256"]
            or not copy.is_file()
            or sha256(copy) != entry["annotation_sha256"]
            or len(annotations[path.name]["cards"]) != entry["labeled_cards"]
        ):
            raise ValueError(f"Frozen holdout checksum mismatch: {path.name}")
    return manifest


def preview(root: Path, output: Path) -> Path:
    images, annotations = validate_dataset(root)
    if not images:
        raise ValueError("Add photographs and annotations before generating previews")
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in images:
        image = Image.open(path).convert("RGB")
        draw = ImageDraw.Draw(image)
        for index, card in enumerate(annotations[path.name]["cards"]):
            x, y, width, height = (card[key] for key in ("x", "y", "width", "height"))
            color = "#28f080" if card["visibility"] == "fully_visible" else "#ffcc44"
            draw.rectangle((x, y, x + width, y + height), outline=color, width=5)
            draw.text((x + 3, y + 3), f"GT {index} {card['visibility']}", fill=color)
            if all(point is not None for point in card["corners"]):
                draw.line(card["corners"] + [card["corners"][0]], fill="cyan", width=3)
            for name, point in zip(CORNER_NAMES, card["corners"], strict=True):
                if point is None:
                    continue
                px, py = point
                draw.ellipse((px - 6, py - 6, px + 6, py + 6), fill="cyan")
                draw.text((px + 7, py + 2), name, fill="cyan")
        image.thumbnail((1800, 1800))
        target = output / f"{path.stem}-ground-truth.jpg"
        image.save(target, quality=92)
        rows.append(
            f"<li><a href='{escape(target.name, quote=True)}'>{escape(path.name)}</a> "
            f"— {len(annotations[path.name]['cards'])} cards</li>"
        )
    index_path = output / "index.html"
    index_path.write_text(
        "<!doctype html><meta charset='utf-8'><title>Holdout ground-truth review</title>"
        "<h1>Holdout ground-truth review</h1><p>No detector predictions are shown. "
        "Verify every original at full resolution before freezing labels.</p><ul>"
        + "".join(rows)
        + "</ul>"
    )
    return index_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("scaffold", "validate", "preview", "freeze", "verify"))
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    if args.command == "scaffold":
        print(f"Scaffolded {scaffold_box_annotations(args.root)} box annotations")
    elif args.command == "validate":
        images, annotations = validate_dataset(args.root)
        count = sum(len(item["cards"]) for item in annotations.values())
        print(f"{len(images)} images, {count} cards")
    elif args.command == "preview":
        output = (
            args.output
            or Path(__file__).resolve().parents[1]
            / "test-artifacts"
            / "holdout-annotation-previews"
        )
        print(preview(args.root, output))
    elif args.command == "freeze":
        if args.reviewer is None:
            parser.error("freeze requires --reviewer after human visual verification")
        print(freeze(args.root, args.reviewer))
    else:
        manifest = verify_freeze(args.root)
        print(f"Verified frozen holdout: {len(manifest['images'])} images")


if __name__ == "__main__":
    main()
