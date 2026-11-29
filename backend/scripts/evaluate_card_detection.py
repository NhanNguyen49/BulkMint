"""Evaluate annotated card photographs without changing detector settings.

Run from backend/: .venv/bin/python scripts/evaluate_card_detection.py --split regression
Holdout is gated to prevent accidental tuning: add --final-evaluation.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from card_detector import OpenCVCardDetector  # noqa: E402
from image_validation import ImageObject, ValidatedImage  # noqa: E402

DATASET = Path(__file__).resolve().parents[1] / "tests" / "card_detection_dataset"
SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def verify_frozen_dataset(folder: Path) -> None:
    manifest_path = folder / "frozen_v1" / "manifest.json"
    if not manifest_path.is_file():
        return
    manifest = json.loads(manifest_path.read_text())
    actual_names = {
        path.name for path in (folder / "images").iterdir() if path.suffix.lower() in SUFFIXES
    }
    if actual_names != set(manifest["images"]):
        raise ValueError("Frozen benchmark image set changed")
    for name, checksums in manifest["images"].items():
        image_path = folder / "images" / name
        annotation_path = folder / "annotations" / f"{Path(name).stem}.json"
        frozen_path = folder / "frozen_v1" / "annotations" / annotation_path.name
        for path, expected in (
            (image_path, checksums["image_sha256"]),
            (annotation_path, checksums["annotation_sha256"]),
            (frozen_path, checksums["annotation_sha256"]),
        ):
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError(f"Frozen benchmark checksum mismatch: {path}")


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int


def iou(a: Box, b: Box) -> float:
    overlap = max(0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x)) * max(
        0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    )
    union = a.width * a.height + b.width * b.height - overlap
    return overlap / union if union else 0.0


def match_boxes(
    predictions: list[Box], labels: list[Box], threshold: float
) -> list[tuple[int, int, float]]:
    """One-to-one maximum-IoU matching, independent of detector output order."""
    pairs = sorted(
        (
            (iou(pred, label), pi, li)
            for pi, pred in enumerate(predictions)
            for li, label in enumerate(labels)
        ),
        reverse=True,
    )
    matched_predictions: set[int] = set()
    matched_labels: set[int] = set()
    matches = []
    for score, pi, li in pairs:
        if score < threshold:
            break
        if pi not in matched_predictions and li not in matched_labels:
            matched_predictions.add(pi)
            matched_labels.add(li)
            matches.append((pi, li, score))
    return matches


def evaluate_image(path: Path, annotation: dict[str, Any], threshold: float) -> dict[str, Any]:
    content = path.read_bytes()
    with Image.open(BytesIO(content)) as image:
        width, height = image.size
    if (annotation.get("image"), annotation.get("image_width"), annotation.get("image_height")) != (
        path.name,
        width,
        height,
    ):
        raise ValueError(f"Annotation image or dimensions disagree: {path.name}")
    raw_cards = annotation.get("cards")
    if not isinstance(raw_cards, list) or annotation.get("expected_count") != len(raw_cards):
        raise ValueError(f"Invalid annotation count: {path.name}")
    labels = [
        Box(**{key: int(card[key]) for key in ("x", "y", "width", "height")}) for card in raw_cards
    ]
    if any(
        b.width <= 0
        or b.height <= 0
        or b.x < 0
        or b.y < 0
        or b.x + b.width > width
        or b.y + b.height > height
        for b in labels
    ):
        raise ValueError(f"Invalid annotation box: {path.name}")
    suffix = path.suffix.lower()
    content_type = "image/jpeg" if suffix in {".jpg", ".jpeg"} else f"image/{suffix[1:]}"
    source = ImageObject(
        content=content,
        content_type=content_type,
        extension=path.suffix[1:].lower(),
        byte_size=len(content),
        sha256="0" * 64,
    )
    started = perf_counter()
    result = OpenCVCardDetector().detect(ValidatedImage(original=source, normalized=source))
    latency_ms = round((perf_counter() - started) * 1000, 2)
    predictions = [Box(d.x, d.y, d.width, d.height) for d in result.detections]
    matches = match_boxes(predictions, labels, threshold)
    matched_p = {pi for pi, _, _ in matches}
    matched_l = {li for _, li, _ in matches}
    visibility_counts: dict[str, int] = {}
    matched_by_visibility: dict[str, int] = {}
    for li, card in enumerate(raw_cards):
        visibility = str(card.get("visibility", "fully_visible"))
        visibility_counts[visibility] = visibility_counts.get(visibility, 0) + 1
        if li in matched_l:
            matched_by_visibility[visibility] = matched_by_visibility.get(visibility, 0) + 1
    crop_flags: list[dict[str, object]] = []
    for pi, li, score in matches:
        detection = result.detections[pi]
        try:
            crop = Image.open(BytesIO(base64.b64decode(detection.crop_image.split(",", 1)[1])))
            crop.load()
            crop_size = crop.size
        except (OSError, ValueError, IndexError):
            crop_size = (0, 0)
        label = labels[li]
        expected_aspect = label.width / label.height
        actual_aspect = crop_size[0] / crop_size[1] if crop_size[1] else 0
        reasons = []
        if min(crop_size) < 100:
            reasons.append("crop too small or undecodable")
        if score < 0.75:
            reasons.append("box IoU below 0.75; inspect crop edges")
        if actual_aspect and abs(actual_aspect / expected_aspect - 1) > 0.25:
            reasons.append("crop aspect differs from label by over 25%")
        if raw_cards[li].get("orientation") == "sideways" and crop_size[0] > crop_size[1]:
            reasons.append("sideways card remains landscape in crop")
        if reasons:
            crop_flags.append(
                {"prediction": pi, "label": li, "size": crop_size, "reasons": reasons}
            )
    merged = [
        pi
        for pi, pred in enumerate(predictions)
        if sum(iou(pred, label) >= 0.25 for label in labels) > 1
    ]
    return {
        "image": path.name,
        "tags": annotation.get("tags", []),
        "labeled": len(labels),
        "latency_ms": latency_ms,
        "detected": len(predictions),
        "tp": len(matches),
        "fp": len(predictions) - len(matches),
        "fn": len(labels) - len(matches),
        "mean_matched_iou": round(mean(score for _, _, score in matches), 4) if matches else None,
        "matches": [
            {"prediction": pi, "label": li, "iou": round(score, 4)} for pi, li, score in matches
        ],
        "false_positives": sorted(set(range(len(predictions))) - matched_p),
        "missed_labels": sorted(set(range(len(labels))) - matched_l),
        "visibility_counts": visibility_counts,
        "matched_by_visibility": matched_by_visibility,
        "fully_visible_labels": [
            li for li, card in enumerate(raw_cards) if card.get("visibility") == "fully_visible"
        ],
        "merged_predictions": merged,
        "reposition_flags": [
            detection.index for detection in result.detections if detection.needs_reposition
        ],
        "batch_warnings": result.batch_warnings,
        "incomplete_flagged": sum(
            result.detections[pi].needs_reposition
            for pi, li, _ in matches
            if raw_cards[li].get("visibility") in ("overlapping", "frame_clipped")
        ),
        "crop_flags": crop_flags,
        "crop_quality_note": (
            "Box overlap, size and aspect are proxies; review perspective, "
            "edges and occlusion visually."
        ),
    }


def summarize_manual_crop_reviews(
    rows: list[dict[str, Any]], reviews: dict[str, Any] | None
) -> dict[str, Any]:
    """Keep visual crop judgments separate from geometric detection matches."""
    fields = ("boundary_complete", "single_card", "upright", "usable")
    totals: dict[str, dict[str, Any]] = {
        field: {"passed": 0, "reviewed": 0, "rate": None} for field in fields
    }
    reviewed_images = 0
    if reviews is not None:
        if reviews.get("version") != 1 or not isinstance(reviews.get("images"), dict):
            raise ValueError("Crop review must have version 1 and an images object")
        known_images = {row["image"] for row in rows}
        unknown = set(reviews["images"]) - known_images
        if unknown:
            raise ValueError(f"Crop review refers to unknown images: {sorted(unknown)}")
        for row in rows:
            image_reviews = reviews["images"].get(row["image"])
            if image_reviews is None:
                continue
            if not isinstance(image_reviews, dict):
                raise ValueError(f"Invalid crop review for {row['image']}")
            reviewed_images += 1
            matches = {match["prediction"]: match["label"] for match in row["matches"]}
            for key, judgment in image_reviews.items():
                try:
                    prediction = int(key)
                except ValueError as exc:
                    raise ValueError(f"Invalid prediction index in {row['image']}: {key}") from exc
                if str(prediction) != key or not 0 <= prediction < row["detected"]:
                    raise ValueError(f"Invalid prediction index in {row['image']}: {key}")
                if not isinstance(judgment, dict) or set(judgment) - set(fields):
                    raise ValueError(f"Invalid crop judgment in {row['image']}: {key}")
                for field, passed in judgment.items():
                    if not isinstance(passed, bool):
                        raise ValueError(f"Crop judgment must be boolean: {row['image']} P{key}")
                    if field == "usable" and prediction not in matches:
                        raise ValueError(f"Usable requires a matched card: {row['image']} P{key}")
                    if field == "usable" and matches[prediction] not in row["fully_visible_labels"]:
                        raise ValueError(
                            f"Usable requires a fully visible card: {row['image']} P{key}"
                        )
                    totals[field]["reviewed"] += 1
                    totals[field]["passed"] += int(passed)
    for item in totals.values():
        if item["reviewed"]:
            item["rate"] = round(item["passed"] / item["reviewed"], 4)
    return {
        "reviewed_images": reviewed_images,
        "metrics": totals,
        "note": "Visual judgments are required; box IoU does not establish crop usability.",
    }


def evaluate_split(
    split: str, threshold: float, crop_reviews: dict[str, Any] | None = None
) -> dict[str, Any]:
    folder = DATASET / split
    if split == "holdout":
        # A holdout run requires human sign-off and immutable source checksums.
        from scripts.holdout_dataset import verify_freeze  # noqa: PLC0415

        verify_freeze(folder)
    else:
        verify_frozen_dataset(folder)
    images = sorted(
        path for path in (folder / "images").iterdir() if path.suffix.lower() in SUFFIXES
    )
    rows = []
    for path in images:
        annotation_path = folder / "annotations" / f"{path.stem}.json"
        if not annotation_path.is_file():
            raise ValueError(f"Missing annotation: {annotation_path}")
        rows.append(evaluate_image(path, json.loads(annotation_path.read_text()), threshold))
    tp, fp, fn = (sum(int(row[key]) for row in rows) for key in ("tp", "fp", "fn"))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    scores = [match["iou"] for row in rows for match in row["matches"]]
    visibility = {
        status: {
            "labeled": sum(row["visibility_counts"].get(status, 0) for row in rows),
            "matched": sum(row["matched_by_visibility"].get(status, 0) for row in rows),
        }
        for status in ("fully_visible", "overlapping", "frame_clipped")
    }
    for counts in visibility.values():
        counts["missed"] = counts["labeled"] - counts["matched"]
    incomplete = sum(
        row["visibility_counts"].get(status, 0)
        for row in rows
        for status in ("overlapping", "frame_clipped")
    )
    incomplete_flagged = sum(row["incomplete_flagged"] for row in rows)
    latencies = sorted(row["latency_ms"] for row in rows)
    return {
        "split": split,
        "match_iou_threshold": threshold,
        "images_evaluated": len(rows),
        "labeled_cards": sum(int(row["labeled"]) for row in rows),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
        "mean_matched_iou": round(mean(scores), 4) if scores else None,
        "latency_ms": {
            "median": round(median(latencies), 2) if latencies else None,
            "mean": round(mean(latencies), 2) if latencies else None,
            "note": (
                "Detector call including crop encoding; excludes image file I/O and debug stages."
            ),
        },
        "polygon_iou": None,
        "polygon_iou_note": (
            "Unavailable: labels have no verified corners and detector results expose no polygons."
        ),
        "manual_crop_quality": summarize_manual_crop_reviews(rows, crop_reviews),
        "visibility": visibility,
        "incomplete_card_flagging": {
            "correct": incomplete_flagged,
            "total": incomplete,
            "rate": round(incomplete_flagged / incomplete, 4) if incomplete else None,
            "note": "Only matched incomplete labels can be flagged by a per-detection response.",
        },
        "images": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "regression", "holdout"), required=True)
    parser.add_argument("--match-iou", type=float, default=0.5)
    parser.add_argument(
        "--final-evaluation", action="store_true", help="Required to inspect holdout results"
    )
    parser.add_argument("--output", type=Path, help="Write JSON report to this path")
    parser.add_argument(
        "--crop-review", type=Path, help="Optional version 1 manual crop review JSON"
    )
    args = parser.parse_args()
    if not 0 < args.match_iou <= 1:
        parser.error("--match-iou must be in (0, 1]")
    if args.split == "holdout" and not args.final_evaluation:
        parser.error("Holdout evaluation requires --final-evaluation; do not tune on holdout")
    crop_reviews = json.loads(args.crop_review.read_text()) if args.crop_review else None
    report = evaluate_split(args.split, args.match_iou, crop_reviews)
    serialized = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(serialized)
    else:
        print(serialized, end="")


if __name__ == "__main__":
    main()
