"""Read-only holdout annotation audit and original-pixel PDF preview.

This tool never imports or invokes a detector and never writes annotation files.
"""

from __future__ import annotations

import hashlib
import json
import textwrap
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1] / "tests/card_detection_dataset"
HOLDOUT = ROOT / "holdout"
OUTPUT = Path(__file__).resolve().parents[1] / "test-artifacts/holdout-annotation-review"
PDF = Path.home() / "Desktop/BulkMint_Holdout_Annotation_Review.pdf"
VISIBILITY = {"fully_visible", "overlapping", "frame_clipped"}
EXPECTED = [4, 9, 10, 5, 6, 6, 6, 7, 4, 0]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = Path("/System/Library/Fonts/Supplemental/Arial.ttf")
    return ImageFont.truetype(str(path), size) if path.exists() else ImageFont.load_default()


def phash(path: Path) -> np.ndarray:
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("L").resize((32, 32))
    low = cv2.dct(np.asarray(image, dtype=np.float32))[:8, :8]
    values = sorted(float(value) for value in low.ravel()[1:])
    return low > values[len(values) // 2]


def dhash(path: Path) -> np.ndarray:
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("L").resize((9, 8))
    pixels = np.asarray(image)
    return pixels[:, 1:] > pixels[:, :-1]


def ring_valid(corners: Any) -> bool:
    if not isinstance(corners, list) or len(corners) != 4:
        return False
    if any(
        not isinstance(point, list)
        or len(point) != 2
        or any(type(value) not in (int, float) for value in point)
        for point in corners
    ):
        return False
    if len({tuple(point) for point in corners}) != 4:
        return False
    points = np.asarray(corners, dtype=np.float32)
    if not cv2.isContourConvex(points) or abs(cv2.contourArea(points)) <= 10:
        return False
    crosses = []
    for index in range(4):
        first = points[(index + 1) % 4] - points[index]
        second = points[(index + 2) % 4] - points[(index + 1) % 4]
        crosses.append(float(first[0] * second[1] - first[1] * second[0]))
    return min(crosses) > 1


def review_card(card: dict[str, Any], width: int, height: int) -> list[str]:
    issues: list[str] = []
    try:
        x, y, box_width, box_height = (card[key] for key in ("x", "y", "width", "height"))
        valid_box = all(type(value) is int for value in (x, y, box_width, box_height))
        valid_box &= x >= 0 and y >= 0 and box_width > 0 and box_height > 0
        valid_box &= x + box_width <= width and y + box_height <= height
    except (KeyError, TypeError):
        valid_box = False
    if not valid_box:
        issues.append("invalid_box")
    if card.get("visibility") not in VISIBILITY:
        issues.append("missing_or_invalid_visibility")
    for field in ("overlapping", "frame_clipped", "needs_reposition"):
        if type(card.get(field)) is not bool:
            issues.append(f"missing_{field}")
    if card.get("visibility") == "overlapping" and card.get("overlapping") is not True:
        issues.append("overlap_classification_conflict")
    if card.get("visibility") == "frame_clipped" and card.get("frame_clipped") is not True:
        issues.append("frame_classification_conflict")
    if card.get("visibility") in {"overlapping", "frame_clipped"}:
        if card.get("needs_reposition") is not True:
            issues.append("incomplete_card_reposition_unanswered")
        if not card.get("reposition_reason"):
            issues.append("missing_reposition_reason")
    corners = card.get("corners")
    statuses = card.get("corner_status")
    if not ring_valid(corners):
        issues.append("invalid_or_incomplete_quadrilateral")
    if not isinstance(statuses, list) or len(statuses) != 4:
        issues.append("invalid_corner_status")
    elif isinstance(corners, list) and len(corners) == 4:
        for index, (point, status) in enumerate(zip(corners, statuses, strict=True)):
            if status not in {"visible", "occluded", "frame_clipped", "uncertain", "unmarked"}:
                issues.append(f"invalid_corner_status_{index + 1}")
            if point is not None and status != "visible":
                issues.append(f"point_status_conflict_{index + 1}")
            if point is None and status == "visible":
                issues.append(f"missing_visible_corner_{index + 1}")
    if isinstance(corners, list):
        for index, point in enumerate(corners):
            if point is None:
                continue
            if (
                not isinstance(point, list)
                or len(point) != 2
                or any(type(value) not in (int, float) for value in point)
            ):
                issues.append(f"invalid_coordinate_{index + 1}")
                continue
            if not (0 <= point[0] < width and 0 <= point[1] < height):
                issues.append(f"corner_outside_image_{index + 1}")
            if valid_box and not (
                x - 2 <= point[0] <= x + box_width + 2 and y - 2 <= point[1] <= y + box_height + 2
            ):
                if "corner_outside_box" not in issues:
                    issues.append("corner_outside_box")
    if card.get("visibility") == "frame_clipped":
        issues.append("frame_side_corners_unverified_unscore_polygon")
    if card.get("visibility") == "overlapping":
        issues.append("occluded_corner_review_required_unscore_polygon")
    return issues


def render_photo(
    image_path: Path,
    annotation: dict[str, Any],
    per_card: list[dict[str, Any]],
    expected: int,
    image_issues: list[str],
    output: Path,
) -> Image.Image:
    image = Image.open(image_path).convert("RGB")
    overlay = image.copy()
    draw = ImageDraw.Draw(overlay)
    label_font = font(27)
    for index, (card, result) in enumerate(zip(annotation["cards"], per_card, strict=True), 1):
        if all(type(card.get(key)) is int for key in ("x", "y", "width", "height")):
            x, y, width, height = (card[key] for key in ("x", "y", "width", "height"))
            draw.rectangle((x, y, x + width, y + height), outline="#ff4fc3", width=5)
        corners = card.get("corners", [])
        if len(corners) == 4 and all(
            isinstance(point, list) and len(point) == 2 for point in corners
        ):
            draw.line(corners + [corners[0]], fill="#27d9e9", width=5)
            for number, point in enumerate(corners, 1):
                px, py = point
                draw.ellipse((px - 7, py - 7, px + 7, py + 7), fill="#27d9e9")
                draw.text((px + 8, py + 3), str(number), fill="#ffef89", font=label_font)
        x = int(card.get("x", 0))
        y = int(card.get("y", 0))
        color = "#ffac45" if result["issues"] else "#9cff84"
        draw.text(
            (x + 6, y + 7), f"C{index} {card.get('visibility') or '?'}", fill=color, font=label_font
        )
    output.mkdir(parents=True, exist_ok=True)
    overlay.save(output / f"{image_path.stem}-overlay.jpg", quality=94)
    page = Image.new("RGB", (2000, 2700), "white")
    page_draw = ImageDraw.Draw(page)
    page_draw.text((70, 55), image_path.name, fill="black", font=font(51))
    page_draw.text(
        (70, 125),
        f"Expected {expected} cards | Saved {len(annotation['cards'])} | "
        f"Image issues {len(image_issues)}",
        fill="#9a1f1f" if expected != len(annotation["cards"]) else "#333333",
        font=font(33),
    )
    fitted = overlay.copy()
    fitted.thumbnail((1800, 1700))
    page.paste(fitted, ((2000 - fitted.width) // 2, 205))
    page_draw.text(
        (70, 1950),
        "Magenta: saved box | Cyan: drawn polygon/numbered corners | Orange: review issue",
        fill="black",
        font=font(27),
    )
    cursor = 2005
    for issue in image_issues:
        page_draw.text((75, cursor), f"IMAGE: {issue}", fill="#ad2020", font=font(26))
        cursor += 39
    for index, (card, result) in enumerate(zip(annotation["cards"], per_card, strict=True), 1):
        text = f"C{index} {card.get('visibility') or 'UNCLASSIFIED'}: "
        text += (
            ", ".join(result["issues"])
            if result["issues"]
            else "geometry valid; metadata review pending"
        )
        for line in textwrap.wrap(text, 115):
            if cursor > 2590:
                break
            page_draw.text(
                (75, cursor), line, fill="#ad2020" if result["issues"] else "#333333", font=font(23)
            )
            cursor += 31
    return page


def main() -> None:
    if PDF.exists():
        raise ValueError(f"Refusing to overwrite an existing review PDF: {PDF}")
    if OUTPUT.exists() and any(OUTPUT.iterdir()):
        raise ValueError(f"Refusing to overwrite an existing audit: {OUTPUT}")
    intake = json.loads((HOLDOUT / "intake_manifest.json").read_text())
    v1 = json.loads((ROOT / "development/frozen_v1/manifest.json").read_text())
    v2 = json.loads((ROOT / "development/frozen_v2/manifest.json").read_text())
    v1_hashes = {entry["image_sha256"] for entry in v1["images"].values()}
    v2_hashes = {entry["image_sha256"] for entry in v2["images"].values()}
    old_images = sorted((ROOT / "development/images").glob("*.jpg"))
    assert {sha256(path) for path in old_images} == v1_hashes == v2_hashes
    images = sorted((HOLDOUT / "images").glob("holdout_*.jpg"))
    labels = sorted((HOLDOUT / "annotations").glob("holdout_*.json"))
    if len(images) != 10 or {path.stem for path in images} != {path.stem for path in labels}:
        raise ValueError("Expected exactly ten paired holdout photographs and annotations")
    backup = json.loads((HOLDOUT / "annotation_review/source_backup_manifest.json").read_text())
    for label in labels:
        if sha256(label) != backup["annotation_files"][label.name]["sha256"]:
            raise ValueError(f"Manual annotation changed after backup: {label.name}")
    old_phash = {path.name: phash(path) for path in old_images}
    old_dhash = {path.name: dhash(path) for path in old_images}
    report: dict[str, Any] = {
        "status": "draft_not_frozen_human_review_required",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_backup_manifest_sha256": sha256(
            HOLDOUT / "annotation_review/source_backup_manifest.json"
        ),
        "images": [],
    }
    pages: list[Image.Image] = []
    issue_counts: Counter[str] = Counter()
    visibility_counts: Counter[str] = Counter()
    total_cards = 0
    for index, image_path in enumerate(images):
        annotation_path = HOLDOUT / "annotations" / f"{image_path.stem}.json"
        annotation = json.loads(annotation_path.read_text())
        with Image.open(image_path) as image:
            width, height = image.size
        image_issues = []
        if annotation.get("image") != image_path.name or (
            annotation.get("image_width"),
            annotation.get("image_height"),
        ) != (width, height):
            image_issues.append("identity_or_dimensions_mismatch")
        if annotation.get("expected_count") != len(annotation.get("cards", [])):
            image_issues.append("annotation_expected_count_mismatch")
        if len(annotation.get("cards", [])) != EXPECTED[index]:
            image_issues.append("saved_count_conflicts_with_supplied_count")
        if not annotation.get("tags"):
            image_issues.append("scene_tags_missing")
        cards = annotation.get("cards", [])
        ids = [card.get("id") for card in cards]
        if len(ids) != len(set(ids)):
            image_issues.append("duplicate_card_ids")
        boxes = [tuple(card.get(key) for key in ("x", "y", "width", "height")) for card in cards]
        if len(boxes) != len(set(boxes)):
            image_issues.append("duplicate_card_boxes")
        per_card = []
        for number, card in enumerate(cards, 1):
            issues = review_card(card, width, height)
            if index == 9:
                issues.append("non_card_object_in_negative_scene")
            for issue in issues:
                issue_counts[issue] += 1
            visibility_counts[str(card.get("visibility"))] += 1
            per_card.append({"card_id": card.get("id", number), "issues": issues})
        for issue in image_issues:
            issue_counts[issue] += 1
        digest = sha256(image_path)
        p_distance, p_name = min(
            (int(np.count_nonzero(phash(image_path) != hashed)), name)
            for name, hashed in old_phash.items()
        )
        d_distance, d_name = min(
            (int(np.count_nonzero(dhash(image_path) != hashed)), name)
            for name, hashed in old_dhash.items()
        )
        original = (
            Path.home() / "Desktop/BulkMint_Holdout" / intake["photos"][index]["original_filename"]
        )
        if digest != intake["photos"][index]["sha256"] or digest != sha256(original):
            raise ValueError(f"Original/copy hash mismatch: {image_path.name}")
        report["images"].append(
            {
                "image": image_path.name,
                "image_sha256": digest,
                "annotation_sha256": sha256(annotation_path),
                "expected_user_count": EXPECTED[index],
                "saved_count": len(cards),
                "visibility": dict(Counter(str(card.get("visibility")) for card in cards)),
                "image_issues": image_issues,
                "cards": per_card,
                "independence": {
                    "exact_match_frozen_v1": digest in v1_hashes,
                    "exact_match_frozen_v2": digest in v2_hashes,
                    "nearest_phash_hamming_64": p_distance,
                    "nearest_phash_image": p_name,
                    "nearest_dhash_hamming_64": d_distance,
                    "nearest_dhash_image": d_name,
                },
            }
        )
        pages.append(
            render_photo(image_path, annotation, per_card, EXPECTED[index], image_issues, OUTPUT)
        )
        total_cards += len(cards)
    report["summary"] = {
        "photographs": len(images),
        "expected_user_cards": sum(EXPECTED),
        "saved_annotations": total_cards,
        "visibility": dict(visibility_counts),
        "issues": dict(issue_counts),
        "geometrically_valid_quadrilaterals": total_cards
        - issue_counts["invalid_or_incomplete_quadrilateral"],
        "provisionally_polygon_eligible": sum(
            1
            for image in report["images"]
            for card in image["cards"]
            if not any(
                issue in card["issues"]
                for issue in (
                    "missing_or_invalid_visibility",
                    "invalid_or_incomplete_quadrilateral",
                    "frame_side_corners_unverified_unscore_polygon",
                    "occluded_corner_review_required_unscore_polygon",
                    "non_card_object_in_negative_scene",
                )
            )
        ),
    }
    summary_page = Image.new("RGB", (2000, 2700), "white")
    draw = ImageDraw.Draw(summary_page)
    draw.text((80, 75), "BulkMint holdout annotation review", fill="black", font=font(54))
    draw.text(
        (80, 155),
        "Draft labels only — no detector run and no freeze",
        fill="#ac2525",
        font=font(34),
    )
    lines = [
        f"Photographs: {len(images)} | Expected: {sum(EXPECTED)} | Saved boxes: {total_cards}",
        f"Visibility labels: {dict(visibility_counts)}",
        f"Valid geometric rings: {report['summary']['geometrically_valid_quadrilaterals']}",
        f"Provisional polygon candidates: {report['summary']['provisionally_polygon_eligible']}",
        "Clipped and overlapping polygons remain unscored pending physical-corner review.",
        "The can in photo 10 is a non-card object; do not use its polygon as ground truth.",
        "All manually placed coordinates remain unchanged in a hash-checked source backup.",
        "Independence: no exact development duplicate; see audit JSON for pHash/dHash distances.",
        "Resolve all issues and obtain human approval before freezing or evaluating detectors.",
        "",
        "Issue counts:",
    ]
    lines += [f"{key}: {value}" for key, value in sorted(issue_counts.items())]
    cursor = 255
    for line in lines:
        draw.text((85, cursor), line, fill="#222222", font=font(28))
        cursor += 49
    pages.insert(0, summary_page)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    pages[0].save(PDF, "PDF", save_all=True, append_images=pages[1:], resolution=170)
    print(json.dumps({"pdf": str(PDF), "summary": report["summary"]}, indent=2))


if __name__ == "__main__":
    main()
