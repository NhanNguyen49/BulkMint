"""Capture and report a frozen holdout comparison of two versioned detectors.

No detector runs until human labels and image hashes pass holdout freeze verification.
Crop-quality fields are unscored until a human edits the generated review files.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import platform
import sys
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Any

import cv2
import numpy as np
import pydantic
from PIL import Image, ImageDraw
from PIL import __version__ as pillow_version

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from detector_versions.common.image_validation import ImageObject, ValidatedImage  # noqa: E402
from scripts.holdout_dataset import DEFAULT_ROOT, sha256, verify_freeze  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
VERSION_MANIFEST = BACKEND / "detector_versions" / "manifest.json"
DEFAULT_OUTPUT = BACKEND / "test-artifacts" / "holdout-comparison-v1"
REVIEW_FIELDS = (
    "boundary_complete",
    "four_corners_preserved",
    "single_card",
    "upright",
    "perspective_corrected",
    "name_and_id_preserved",
    "no_neighboring_card_content",
    "no_unrelated_object_content",
    "usable_crop",
)
STATES = {"pass", "fail", "unscored"}


def verify_versions() -> dict[str, Any]:
    manifest = json.loads(VERSION_MANIFEST.read_text())
    if manifest.get("version") != 1:
        raise ValueError("Unsupported detector version manifest")
    for name, expected in manifest["source_files"].items():
        path = BACKEND / name
        if not path.is_file() or sha256(path) != expected:
            raise ValueError(f"Versioned detector source changed: {path}")
    originals = manifest["source_checkpoints"]
    if (
        sha256(BACKEND / "detector_versions/original_sources/final_v2_card_detector.py")
        != originals["final_v2_detector_sha256"]
    ):
        raise ValueError("Final-v2 original checkpoint hash changed")
    if (
        sha256(BACKEND / "detector_versions/original_sources/joint_candidate_card_detector.py")
        != originals["joint_detector_sha256"]
    ):
        raise ValueError("Joint original checkpoint hash changed")
    return manifest


def box_iou(first: dict[str, int], second: dict[str, int]) -> float:
    overlap = max(
        0,
        min(first["x"] + first["width"], second["x"] + second["width"])
        - max(first["x"], second["x"]),
    ) * max(
        0,
        min(first["y"] + first["height"], second["y"] + second["height"])
        - max(first["y"], second["y"]),
    )
    union = first["width"] * first["height"] + second["width"] * second["height"] - overlap
    return overlap / union if union else 0.0


def match_boxes(
    predictions: list[dict[str, Any]], labels: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    pairs = sorted(
        (
            (box_iou(prediction, label), pi, li)
            for pi, prediction in enumerate(predictions)
            for li, label in enumerate(labels)
        ),
        reverse=True,
    )
    used_predictions: set[int] = set()
    used_labels: set[int] = set()
    matches = []
    for score, pi, li in pairs:
        if score < 0.5:
            break
        if pi not in used_predictions and li not in used_labels:
            used_predictions.add(pi)
            used_labels.add(li)
            matches.append({"prediction": pi, "label": li, "box_iou": round(score, 5)})
    return matches


def polygon_iou(predicted: Any, labeled: Any) -> float | None:
    if not isinstance(predicted, list) or not isinstance(labeled, list):
        return None
    if len(predicted) != 4 or len(labeled) != 4 or any(point is None for point in labeled):
        return None
    first = np.asarray(predicted, dtype=np.float32)
    second = np.asarray(labeled, dtype=np.float32)
    if not cv2.isContourConvex(first) or not cv2.isContourConvex(second):
        return None
    area_first = abs(float(cv2.contourArea(first)))
    area_second = abs(float(cv2.contourArea(second)))
    if area_first <= 1 or area_second <= 1:
        return None
    shared, _ = cv2.intersectConvexConvex(first, second)
    union = area_first + area_second - float(shared)
    return max(0.0, float(shared)) / union if union > 0 else None


def corner_localization_error(predicted: Any, labeled: Any) -> float | None:
    """Mean pixel error after cyclic alignment of four clockwise physical corners."""
    if not isinstance(predicted, list) or not isinstance(labeled, list):
        return None
    if len(predicted) != 4 or len(labeled) != 4 or any(point is None for point in labeled):
        return None
    first = np.asarray(predicted, dtype=np.float32)
    second = np.asarray(labeled, dtype=np.float32)
    if first.shape != (4, 2) or second.shape != (4, 2):
        return None
    if not cv2.isContourConvex(first) or not cv2.isContourConvex(second):
        return None
    return float(min(np.linalg.norm(np.roll(first, shift, axis=0) - second, axis=1).mean()
                     for shift in range(4)))


def source_image(path: Path) -> ValidatedImage:
    content = path.read_bytes()
    suffix = path.suffix.lower()
    content_type = "image/jpeg" if suffix in {".jpg", ".jpeg"} else f"image/{suffix[1:]}"
    source = ImageObject(
        content, content_type, suffix[1:], len(content), hashlib.sha256(content).hexdigest()
    )
    return ValidatedImage(source, source)


def ordered_points(corners: Any) -> np.ndarray:
    points = np.asarray(corners, dtype=np.float32)
    center = points.mean(axis=0)
    points = points[np.argsort(np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0]))]
    return np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)


def internal_quads(
    module: Any, detector: Any, image: Image.Image, response: Any, version: str
) -> list[dict[str, Any]]:
    rgb = np.asarray(image)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    candidates = []
    for raw in detector._detect_candidates(rgb):
        clipped = module._clip_candidate_to_image(
            raw, image_width=image.width, image_height=image.height
        )
        if clipped is not None and module._has_independent_visual_evidence(gray, clipped):
            candidates.append(clipped)
    if len(candidates) != response.count:
        raise ValueError("Cannot align private quadrilaterals with public detections")
    for candidate, detection in zip(candidates, response.detections, strict=True):
        if (candidate.x, candidate.y, candidate.width, candidate.height) != (
            detection.x,
            detection.y,
            detection.width,
            detection.height,
        ):
            raise ValueError("Internal candidate and response boxes differ")
    raw = [
        ordered_points(item.corners) if item.corners is not None else None for item in candidates
    ]
    can_refine = version == "joint_candidate" and all(points is not None for points in raw)
    edges = cv2.Canny(gray, 40, 120) if can_refine else None
    results = []
    for index, (candidate, points) in enumerate(zip(candidates, raw, strict=True)):
        if points is None:
            results.append({"raw_quad": None, "crop_quad": None, "refinement_accepted": False})
            continue
        selected = points
        accepted = False
        if can_refine:
            assert edges is not None
            selected, details = module.optimize(gray, edges, points, index, raw, "joint-2")
            accepted = details["accepted"]
        margin = (
            0.0
            if accepted or candidate.source == "border_refined_recovery"
            else module.PERSPECTIVE_BORDER_MARGIN
        )
        center = selected.mean(axis=0)
        crop_quad = center + (selected - center) * (1 + margin)
        crop_quad[:, 0] = np.clip(crop_quad[:, 0], 0, image.width - 1)
        crop_quad[:, 1] = np.clip(crop_quad[:, 1], 0, image.height - 1)
        results.append(
            {
                "raw_quad": points.tolist(),
                "crop_quad": crop_quad.tolist(),
                "refinement_accepted": accepted,
            }
        )
    return results


def draw_overlay(
    image: Image.Image, labels: list[dict[str, Any]], detections: list[dict[str, Any]]
) -> Image.Image:
    preview = image.copy()
    draw = ImageDraw.Draw(preview)
    for index, label in enumerate(labels):
        x, y, width, height = (label[key] for key in ("x", "y", "width", "height"))
        draw.rectangle((x, y, x + width, y + height), outline="lime", width=5)
        draw.text((x + 3, y + 3), f"GT {index} {label['visibility']}", fill="lime")
        if all(point is not None for point in label["corners"]):
            draw.line(label["corners"] + [label["corners"][0]], fill="lime", width=3)
        for point in label["corners"]:
            if point is not None:
                px, py = point
                draw.ellipse((px - 5, py - 5, px + 5, py + 5), fill="lime")
    for index, detection in enumerate(detections):
        x, y, width, height = (detection[key] for key in ("x", "y", "width", "height"))
        draw.rectangle((x, y, x + width, y + height), outline="red", width=4)
        draw.text((x + 3, y + 22), f"P {index}", fill="red")
        for field, color in (("raw_quad", "cyan"), ("crop_quad", "magenta")):
            if detection[field] is not None:
                points = detection[field]
                draw.line(points + [points[0]], fill=color, width=3)
    preview.thumbnail((1800, 1800))
    return preview


def capture(root: Path, output: Path) -> Path:
    freeze = verify_freeze(root)
    versions = verify_versions()
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Refusing to overwrite comparison capture: {output}")
    output.mkdir(parents=True, exist_ok=True)
    # Imports follow the freeze gate. Neither live card_detector nor a holdout
    # detector is invoked before the human-verified manifest passes.
    import detector_versions.final_v2.card_detector as final_module  # noqa: PLC0415
    import detector_versions.joint_candidate.card_detector as joint_module  # noqa: PLC0415

    modules = {"final_v2": final_module, "joint_candidate": joint_module}
    detectors = {name: module.OpenCVCardDetector() for name, module in modules.items()}
    runtime = {
        "python": platform.python_version(),
        "opencv": cv2.__version__,
        "numpy": np.__version__,
        "pillow": pillow_version,
        "pydantic": pydantic.__version__,
    }
    report: dict[str, Any] = {
        "version": 1,
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "holdout_manifest_sha256": sha256(root / "frozen_v1" / "manifest.json"),
        "detector_versions_manifest_sha256": sha256(VERSION_MANIFEST),
        "comparison_script_sha256": sha256(Path(__file__)),
        "runtime": runtime,
        "runtime_matches_recorded": runtime == versions["recorded_runtime"],
        "images": [],
    }
    templates: dict[str, dict[str, Any]] = {
        name: {"version": 1, "status": "draft", "reviewer": "", "images": {}} for name in modules
    }
    image_paths = [root / "images" / name for name in sorted(freeze["images"])]
    for image_number, path in enumerate(image_paths):
        annotation = json.loads((root / "annotations" / f"{path.stem}.json").read_text())
        image = Image.open(path).convert("RGB")
        source = source_image(path)
        image_report: dict[str, Any] = {
            "image": path.name,
            "labeled": len(annotation["cards"]),
            "versions": {},
        }
        order = list(modules)
        if image_number % 2:
            order.reverse()
        for name in order:
            detector = detectors[name]
            started = perf_counter()
            response = detector.detect(source)
            latency_ms = round((perf_counter() - started) * 1000, 3)
            quads = internal_quads(modules[name], detector, image, response, name)
            target = output / name / path.stem
            target.mkdir(parents=True)
            detections = []
            for detection, quad in zip(response.detections, quads, strict=True):
                crop_name = f"crop-{detection.index:02}.jpg"
                crop_bytes = base64.b64decode(detection.crop_image.split(",", 1)[1])
                (target / crop_name).write_bytes(crop_bytes)
                item = detection.model_dump(exclude={"crop_image"})
                item.update(quad)
                item["crop_path"] = f"{name}/{path.stem}/{crop_name}"
                item["crop_sha256"] = hashlib.sha256(crop_bytes).hexdigest()
                detections.append(item)
            matches = match_boxes(detections, annotation["cards"])
            for match in matches:
                card = annotation["cards"][match["label"]]
                score = polygon_iou(detections[match["prediction"]]["raw_quad"], card["corners"])
                match["raw_polygon_iou"] = round(score, 5) if score is not None else None
                crop_score = polygon_iou(
                    detections[match["prediction"]]["crop_quad"], card["corners"]
                )
                match["crop_polygon_iou"] = round(crop_score, 5) if crop_score is not None else None
                raw_error = corner_localization_error(
                    detections[match["prediction"]]["raw_quad"], card["corners"]
                )
                crop_error = corner_localization_error(
                    detections[match["prediction"]]["crop_quad"], card["corners"]
                )
                match["raw_corner_error_px"] = (
                    round(raw_error, 3) if raw_error is not None else None
                )
                match["crop_corner_error_px"] = (
                    round(crop_error, 3) if crop_error is not None else None
                )
                match["visibility"] = card["visibility"]
            draw_overlay(image, annotation["cards"], detections).save(
                target / "comparison.jpg", quality=92
            )
            image_report["versions"][name] = {
                "latency_ms": latency_ms,
                "detections": detections,
                "matches": matches,
                "batch_warnings": response.batch_warnings,
            }
            templates[name]["images"][path.name] = {
                str(match["prediction"]): {
                    "ground_truth_id": match["label"],
                    "visibility": match["visibility"],
                    **{field: "unscored" for field in REVIEW_FIELDS},
                    "notes": "",
                }
                for match in matches
            }
        report["images"].append(image_report)
    (output / "capture.json").write_text(json.dumps(report, indent=2) + "\n")
    for name, template in templates.items():
        (output / f"review-{name}.json").write_text(json.dumps(template, indent=2) + "\n")
    write_index(report, output)
    if sha256(root / "frozen_v1" / "manifest.json") != report["holdout_manifest_sha256"]:
        raise ValueError("Holdout manifest changed during capture")
    verify_freeze(root)
    return output / "index.html"


def reviewed_field(rows: list[str]) -> dict[str, Any]:
    passed = rows.count("pass")
    failed = rows.count("fail")
    return {
        "pass": passed,
        "fail": failed,
        "unscored": rows.count("unscored"),
        "scored_only_rate": round(passed / (passed + failed), 4) if passed + failed else None,
    }


def summarize_version(
    capture_data: dict[str, Any], root: Path, name: str, review: dict[str, Any]
) -> dict[str, Any]:
    tp = fp = fn = full_total = full_pass = full_fail = full_unscored = full_missed = 0
    incomplete_total = incomplete_flagged = incomplete_missed = negative_fp = 0
    unexpected_reposition = 0
    box_scores = []
    polygon_scores = []
    crop_polygon_scores = []
    raw_corner_errors = []
    crop_corner_errors = []
    latency = []
    field_rows: dict[str, list[str]] = {field: [] for field in REVIEW_FIELDS}
    per_image = []
    for image in capture_data["images"]:
        annotation = json.loads(
            (root / "annotations" / f"{Path(image['image']).stem}.json").read_text()
        )
        cards = annotation["cards"]
        data = image["versions"][name]
        detections = data["detections"]
        matches = data["matches"]
        matched_labels = {match["label"] for match in matches}
        current_tp = len(matches)
        current_fp = len(detections) - current_tp
        current_fn = len(cards) - current_tp
        tp += current_tp
        fp += current_fp
        fn += current_fn
        latency.append(data["latency_ms"])
        if not cards:
            negative_fp += len(detections)
        for label_id, card in enumerate(cards):
            if card["visibility"] == "fully_visible":
                full_total += 1
                if label_id not in matched_labels:
                    full_missed += 1
            if card["visibility"] != "fully_visible":
                incomplete_total += 1
                if label_id not in matched_labels:
                    incomplete_missed += 1
        image_review = review.get("images", {}).get(image["image"], {})
        for match in matches:
            box_scores.append(match["box_iou"])
            if match["raw_polygon_iou"] is not None:
                polygon_scores.append(match["raw_polygon_iou"])
            if match["crop_polygon_iou"] is not None:
                crop_polygon_scores.append(match["crop_polygon_iou"])
            if match.get("raw_corner_error_px") is not None:
                raw_corner_errors.append(match["raw_corner_error_px"])
            if match.get("crop_corner_error_px") is not None:
                crop_corner_errors.append(match["crop_corner_error_px"])
            card = cards[match["label"]]
            detection = detections[match["prediction"]]
            if card["visibility"] != "fully_visible" and detection["needs_reposition"]:
                incomplete_flagged += 1
            if not card["needs_reposition"] and detection["needs_reposition"]:
                unexpected_reposition += 1
            key = str(match["prediction"])
            judgment = image_review.get(key, {})
            if judgment and (
                judgment.get("ground_truth_id") != match["label"]
                or judgment.get("visibility") != card["visibility"]
            ):
                raise ValueError(f"Review mapping changed: {name} {image['image']} P{key}")
            for field in REVIEW_FIELDS:
                state = judgment.get(field, "unscored")
                if state not in STATES:
                    raise ValueError(f"Invalid {field} judgment: {name} {image['image']} P{key}")
                if field != "usable_crop" or card["visibility"] == "fully_visible":
                    field_rows[field].append(state)
            if card["visibility"] == "fully_visible":
                state = judgment.get("usable_crop", "unscored")
                full_pass += state == "pass"
                full_fail += state == "fail"
                full_unscored += state == "unscored"
        per_image.append(
            {
                "image": image["image"],
                "expected": len(cards),
                "detected": len(detections),
                "tp": current_tp,
                "fp": current_fp,
                "fn": current_fn,
                "mean_box_iou": round(mean(match["box_iou"] for match in matches), 4)
                if matches
                else None,
                "mean_raw_polygon_iou": round(
                    mean(
                        match["raw_polygon_iou"]
                        for match in matches
                        if match["raw_polygon_iou"] is not None
                    ),
                    4,
                )
                if any(match["raw_polygon_iou"] is not None for match in matches)
                else None,
                "mean_crop_polygon_iou": (
                    round(
                        mean(
                            match["crop_polygon_iou"]
                            for match in matches
                            if match["crop_polygon_iou"] is not None
                        ),
                        4,
                    )
                    if any(match["crop_polygon_iou"] is not None for match in matches)
                    else None
                ),
            }
        )
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
        "mean_matched_box_iou": round(mean(box_scores), 4) if box_scores else None,
        "mean_raw_polygon_iou": round(mean(polygon_scores), 4) if polygon_scores else None,
        "mean_crop_polygon_iou": (
            round(mean(crop_polygon_scores), 4) if crop_polygon_scores else None
        ),
        "polygon_iou_scored_pairs": len(polygon_scores),
        "mean_raw_corner_error_px": (
            round(mean(raw_corner_errors), 3) if raw_corner_errors else None
        ),
        "mean_crop_corner_error_px": (
            round(mean(crop_corner_errors), 3) if crop_corner_errors else None
        ),
        "corner_error_scored_pairs": len(raw_corner_errors),
        "corner_error_note": (
            "Mean Euclidean distance in original-image pixels, minimized over cyclic "
            "corner order; not an upright-orientation score."
        ),
        "polygon_iou_note": (
            "Raw detector and selected crop quads versus four verified physical corners; "
            "neither score proves visual crop usability."
        ),
        "fully_visible_usable": {
            "confirmed_pass": full_pass,
            "fail": full_fail,
            "unscored_matched": full_unscored,
            "missed": full_missed,
            "all_ground_truth_cards": full_total,
            "confirmed_rate": round(full_pass / full_total, 4) if full_total else None,
            "scored_only_rate": round(full_pass / (full_pass + full_fail), 4)
            if full_pass + full_fail
            else None,
            "scored_only_note": (
                "Among matched fully visible crops with a human pass/fail; "
                "misses and unscored excluded."
            ),
        },
        "manual_crop_fields": {
            field: reviewed_field(states) for field, states in field_rows.items()
        },
        "reposition_safety": {
            "incomplete_cards": incomplete_total,
            "correctly_flagged_matched": incomplete_flagged,
            "missed_reposition_cards": incomplete_missed,
            "unexpected_flags_on_cards_not_requiring_reposition": unexpected_reposition,
            "coverage_including_misses": round(incomplete_flagged / incomplete_total, 4)
            if incomplete_total
            else None,
        },
        "false_positives_on_empty_images": negative_fp,
        "latency_ms": {
            "median": round(median(latency), 2) if latency else None,
            "p95": round(float(np.percentile(latency, 95)), 2) if latency else None,
            "mean": round(mean(latency), 2) if latency else None,
            "note": (
                "Detector call including crop encoding; excludes image I/O and review rendering."
            ),
        },
        "per_image": per_image,
    }


def report(root: Path, output: Path) -> dict[str, Any]:
    verify_freeze(root)
    verify_versions()
    data = json.loads((output / "capture.json").read_text())
    if data["holdout_manifest_sha256"] != sha256(root / "frozen_v1" / "manifest.json"):
        raise ValueError("Capture and frozen holdout manifest differ")
    if data["detector_versions_manifest_sha256"] != sha256(VERSION_MANIFEST):
        raise ValueError("Capture and detector source versions differ")
    if data["comparison_script_sha256"] != sha256(Path(__file__)):
        raise ValueError("Comparison code changed after capture")
    for image in data["images"]:
        for name in ("final_v2", "joint_candidate"):
            for detection in image["versions"][name]["detections"]:
                crop = output / detection["crop_path"]
                if not crop.is_file() or sha256(crop) != detection["crop_sha256"]:
                    raise ValueError(f"Captured crop changed: {crop}")
    versions = {}
    pending = False
    for name in ("final_v2", "joint_candidate"):
        review = json.loads((output / f"review-{name}.json").read_text())
        if review.get("version") != 1:
            raise ValueError(f"Invalid manual review file: {name}")
        if set(review.get("images", {})) != {item["image"] for item in data["images"]}:
            raise ValueError(f"Manual review image set differs from capture: {name}")
        for image in data["images"]:
            expected = {str(match["prediction"]) for match in image["versions"][name]["matches"]}
            if set(review["images"][image["image"]]) != expected:
                raise ValueError(f"Manual review prediction set differs: {name} {image['image']}")
        if review.get("status") != "verified" or not review.get("reviewer"):
            pending = True
        versions[name] = summarize_version(data, root, name, review)
        if versions[name]["fully_visible_usable"]["unscored_matched"]:
            pending = True
    result = {
        "status": "provisional_manual_review_pending" if pending else "human_review_complete",
        "images": len(data["images"]),
        "labeled_cards": sum(item["labeled"] for item in data["images"]),
        "runtime": data["runtime"],
        "runtime_matches_recorded": data["runtime_matches_recorded"],
        "versions": versions,
        "recommendation": None,
        "recommendation_note": (
            "Compare independent performance, safety, complexity, and latency "
            "after human crop review; do not tune either version on this holdout."
        ),
    }
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def write_index(data: dict[str, Any], output: Path) -> None:
    parts = [
        "<!doctype html><meta charset='utf-8'><title>Holdout detector comparison</title>",
        "<style>body{font:16px system-ui;margin:24px;background:#171b21;color:#eee}"
        "a{color:#8ac7ff}section{border-top:2px solid #555;padding:20px 0}"
        "figure{display:inline-block;vertical-align:top;margin:10px}"
        "img{max-width:360px;max-height:650px;object-fit:contain}"
        "figcaption{max-width:360px}</style>",
        "<h1>Frozen holdout: final-v2 versus joint quadrilateral</h1>",
        "<p>Review every crop at native resolution. Green is human ground truth, "
        "red is the prediction box, cyan is its raw quad, and magenta is the selected crop quad. "
        "The review JSON files start unscored.</p>",
    ]
    for image in data["images"]:
        stem = Path(image["image"]).stem
        parts.append(f"<section><h2>{escape(image['image'])}</h2>")
        for name in ("final_v2", "joint_candidate"):
            block = image["versions"][name]
            overlay = f"{name}/{stem}/comparison.jpg"
            parts.append(f"<h3>{name} · {len(block['detections'])} detections</h3>")
            parts.append(
                f"<a href='{escape(overlay, quote=True)}'>"
                f"<img src='{escape(overlay, quote=True)}'></a>"
            )
            for detection in block["detections"]:
                path = detection["crop_path"]
                parts.append(
                    f"<figure><a href='{escape(path, quote=True)}'>"
                    f"<img src='{escape(path, quote=True)}'></a>"
                    f"<figcaption>P{detection['index']} · native crop · "
                    "review required</figcaption></figure>"
                )
        parts.append("</section>")
    (output / "index.html").write_text("\n".join(parts) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "report"))
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.command == "capture":
        print(capture(args.root, args.output))
    else:
        summary = report(args.root, args.output)
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
