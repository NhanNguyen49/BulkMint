"""Compare immutable detector candidates on frozen development-v2 labels."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from html import escape
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Any

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.compare_holdout_detectors import (  # noqa: E402
    BACKEND,
    corner_localization_error,
    draw_overlay,
    internal_quads,
    match_boxes,
    polygon_iou,
    source_image,
    verify_versions,
)
from scripts.freeze_development_v2 import DATASET, REVIEW, validate_accepted  # noqa: E402
from scripts.prepare_development_v2 import match_cards, sha256  # noqa: E402

FREEZE = DATASET / "development/frozen_v2"
OUTPUT = BACKEND / "test-artifacts/development/frozen-v2-comparison"
FIELDS = (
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


def verify_freeze() -> dict[str, Any]:
    manifest = json.loads((FREEZE / "manifest.json").read_text())
    if manifest["version"] != 2 or manifest["split"] != "development":
        raise ValueError("Invalid frozen development-v2 manifest")
    if manifest["frozen_v1_manifest_sha256"] != sha256(
        DATASET / "development/frozen_v1/manifest.json"
    ):
        raise ValueError("Frozen-v1 hash changed")
    if manifest["source_backup_manifest_sha256"] != sha256(REVIEW / "source_backup_manifest.json"):
        raise ValueError("Manual source backup changed")
    if manifest["validation"] != validate_accepted(DATASET, REVIEW):
        raise ValueError("Accepted-label validation changed")
    if set(manifest["images"]) != {
        path.name for path in (DATASET / "development/images").glob("*.jpg")
    }:
        raise ValueError("Frozen image set changed")
    for name, item in manifest["images"].items():
        if sha256(DATASET / "development/images" / name) != item["image_sha256"]:
            raise ValueError(f"Frozen image changed: {name}")
        label = FREEZE / "annotations" / f"{Path(name).stem}.json"
        if sha256(label) != item["annotation_sha256"]:
            raise ValueError(f"Frozen annotation changed: {name}")
    return manifest


def audit_index(name: str) -> dict[tuple[str, int, str, str], dict[str, Any]]:
    file_name = (
        "final-v2-crop-audit.json" if name == "final_v2" else "joint-candidate-crop-audit.json"
    )
    audit_path = DATASET / "development/evidence" / file_name
    audit = json.loads(audit_path.read_text())
    return {
        (row["image"], row["ground_truth_id"], row["visibility"], row["crop_sha256"]): row
        for row in audit["predictions"]
    }


def evaluate() -> dict[str, Any]:
    manifest = verify_freeze()
    verify_versions()
    if OUTPUT.exists() and any(OUTPUT.iterdir()):
        raise ValueError(f"Refusing to overwrite existing comparison: {OUTPUT}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    import detector_versions.final_v2.card_detector as final_module  # noqa: PLC0415
    import detector_versions.joint_candidate.card_detector as joint_module  # noqa: PLC0415

    modules = {"final_v2": final_module, "joint_candidate": joint_module}
    detectors = {name: module.OpenCVCardDetector() for name, module in modules.items()}
    audits = {name: audit_index(name) for name in modules}
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in modules}
    html = [
        "<!doctype html><meta charset='utf-8'><title>Development v2 comparison</title>",
        "<style>body{font:16px system-ui;background:#171b21;color:#eee;margin:25px}"
        "a{color:#8ac7ff}section{border-top:1px solid #555;padding:15px 0}"
        "img{max-width:420px;max-height:660px;object-fit:contain}"
        "figure{display:inline-block;vertical-align:top;margin:10px}</style>",
        "<h1>Frozen development v2: final-v2 and joint candidate</h1>",
        "<p>Development images previously used for tuning. Green: verified ground truth; "
        "red: detection; cyan: raw quad; magenta: crop quad. Open crops for native resolution. "
        "A polygon score is not a visual usability verdict.</p>",
    ]
    for image_number, image_name in enumerate(sorted(manifest["images"])):
        path = DATASET / "development/images" / image_name
        annotation = json.loads((FREEZE / "annotations" / f"{path.stem}.json").read_text())
        old_annotation = json.loads(
            (DATASET / "development/frozen_v1/annotations" / f"{path.stem}.json").read_text()
        )
        historical_ids = [
            index
            for index, _, _ in match_cards(
                old_annotation["cards"],
                [card["historical_box"] for card in annotation["cards"]],
            )
        ]
        image = Image.open(path).convert("RGB")
        source = source_image(path)
        html.append(f"<section><h2>{escape(image_name)}</h2>")
        order = list(modules)
        if image_number % 2:
            order.reverse()
        for name in order:
            detector = detectors[name]
            start = perf_counter()
            response = detector.detect(source)
            latency = (perf_counter() - start) * 1000
            quads = internal_quads(modules[name], detector, image, response, name)
            target = OUTPUT / name / path.stem
            target.mkdir(parents=True)
            detections = []
            for detection, quad in zip(response.detections, quads, strict=True):
                crop_bytes = base64.b64decode(detection.crop_image.split(",", 1)[1])
                crop_path = target / f"crop-{detection.index:02}.jpg"
                crop_path.write_bytes(crop_bytes)
                item = detection.model_dump(exclude={"crop_image"})
                item.update(quad)
                item["crop_sha256"] = hashlib.sha256(crop_bytes).hexdigest()
                item["crop_path"] = str(crop_path.relative_to(OUTPUT))
                detections.append(item)
            matches = match_boxes(detections, annotation["cards"])
            for match in matches:
                card = annotation["cards"][match["label"]]
                prediction = detections[match["prediction"]]
                allowed = card["polygon_scored"]
                labeled_quad = card["corners"] if allowed else None
                raw_quad = prediction["raw_quad"]
                crop_quad = prediction["crop_quad"]
                match["raw_polygon_iou"] = polygon_iou(raw_quad, labeled_quad)
                match["crop_polygon_iou"] = polygon_iou(crop_quad, labeled_quad)
                match["raw_corner_error_px"] = corner_localization_error(raw_quad, labeled_quad)
                match["crop_corner_error_px"] = corner_localization_error(crop_quad, labeled_quad)
                gt_size = float(np.hypot(card["width"], card["height"]))
                match["raw_corner_error_normalized"] = (
                    match["raw_corner_error_px"] / gt_size
                    if match["raw_corner_error_px"] is not None
                    else None
                )
                match["crop_corner_error_normalized"] = (
                    match["crop_corner_error_px"] / gt_size
                    if match["crop_corner_error_px"] is not None
                    else None
                )
                match["polygon_scored"] = allowed
                prior = audits[name].get(
                    (
                        image_name,
                        historical_ids[match["label"]],
                        card["visibility"],
                        prediction["crop_sha256"],
                    )
                )
                match["crop_review"] = (
                    {field: prior.get(field, "unscored") for field in FIELDS}
                    if prior is not None
                    else {field: "unscored" for field in FIELDS}
                )
                match["crop_review_source"] = (
                    "hash_and_classification_matched" if prior else "unscored"
                )
            overlay = target / "comparison.jpg"
            draw_overlay(image, annotation["cards"], detections).save(overlay, quality=92)
            rows[name].append(
                {
                    "image": image_name,
                    "latency_ms": latency,
                    "cards": annotation["cards"],
                    "detections": detections,
                    "matches": matches,
                    "batch_warnings": response.batch_warnings,
                }
            )
            html.append(
                f"<figure><a href='{name}/{path.stem}/comparison.jpg'>"
                f"<img src='{name}/{path.stem}/comparison.jpg'></a>"
                f"<figcaption>{escape(name)} · {len(detections)} detections</figcaption></figure>"
            )
            for detection in detections:
                crop_path = escape(detection["crop_path"])
                html.append(
                    f"<figure><a href='{crop_path}'><img src='{crop_path}'></a>"
                    f"<figcaption>{escape(name)} P{detection['index']}</figcaption></figure>"
                )
        html.append("</section>")
    (OUTPUT / "index.html").write_text("\n".join(html))
    capture = {
        "freeze_manifest_sha256": sha256(FREEZE / "manifest.json"),
        "detector_manifest_sha256": sha256(BACKEND / "detector_versions/manifest.json"),
        "versions": rows,
    }
    (OUTPUT / "capture.json").write_text(json.dumps(capture, indent=2) + "\n")
    summary = {
        "benchmark": "development/frozen_v2",
        "independent_holdout": False,
        "images": len(manifest["images"]),
        "cards": 77,
        "excluded_polygons": manifest["validation"]["excluded_polygons"],
        "versions": {name: summarize(data) for name, data in rows.items()},
    }
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    verify_freeze()
    verify_versions()
    return summary


def summarize(images: list[dict[str, Any]]) -> dict[str, Any]:
    tp = fp = fn = full_total = full_detected = incomplete = flagged = 0
    usable = failed = unscored = missed_full = reused = 0
    boxes: list[float] = []
    polys: list[float] = []
    crop_polys: list[float] = []
    corners: list[float] = []
    crop_corners: list[float] = []
    normalized: list[float] = []
    crop_normalized: list[float] = []
    latencies: list[float] = []
    per_image = []
    for image in images:
        cards, detections, matches = image["cards"], image["detections"], image["matches"]
        tp += len(matches)
        fp += len(detections) - len(matches)
        fn += len(cards) - len(matches)
        latencies.append(image["latency_ms"])
        matched = {row["label"] for row in matches}
        for index, card in enumerate(cards):
            if card["visibility"] == "fully_visible":
                full_total += 1
                full_detected += index in matched
                missed_full += index not in matched
            else:
                incomplete += 1
        for match in matches:
            card = cards[match["label"]]
            prediction = detections[match["prediction"]]
            boxes.append(match["box_iou"])
            for field, target in (
                ("raw_polygon_iou", polys),
                ("crop_polygon_iou", crop_polys),
                ("raw_corner_error_px", corners),
                ("crop_corner_error_px", crop_corners),
                ("raw_corner_error_normalized", normalized),
                ("crop_corner_error_normalized", crop_normalized),
            ):
                if match[field] is not None:
                    target.append(match[field])
            if card["visibility"] != "fully_visible" and prediction["needs_reposition"]:
                flagged += 1
            if match["crop_review_source"] == "hash_and_classification_matched":
                reused += 1
            if card["visibility"] == "fully_visible":
                verdict = match["crop_review"]["usable_crop"]
                usable += verdict == "pass"
                failed += verdict == "fail"
                unscored += verdict == "unscored"
        per_image.append(
            {
                "image": image["image"],
                "expected": len(cards),
                "detected": len(detections),
                "tp": len(matches),
                "fp": len(detections) - len(matches),
                "fn": len(cards) - len(matches),
            }
        )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "fully_visible_recall": {
            "detected": full_detected,
            "denominator": full_total,
            "rate": full_detected / full_total if full_total else None,
        },
        "box_iou": {"mean": mean(boxes) if boxes else None, "denominator": len(boxes)},
        "raw_polygon_iou": {"mean": mean(polys) if polys else None, "denominator": len(polys)},
        "crop_polygon_iou": {
            "mean": mean(crop_polys) if crop_polys else None,
            "denominator": len(crop_polys),
        },
        "raw_corner_error_px": {
            "mean": mean(corners) if corners else None,
            "median": median(corners) if corners else None,
            "denominator": len(corners),
        },
        "crop_corner_error_px": {
            "mean": mean(crop_corners) if crop_corners else None,
            "median": median(crop_corners) if crop_corners else None,
            "denominator": len(crop_corners),
        },
        "normalized_raw_corner_error": {
            "mean": mean(normalized) if normalized else None,
            "median": median(normalized) if normalized else None,
            "denominator": len(normalized),
            "definition": (
                "Mean cyclic-aligned corner distance divided by ground-truth box diagonal"
            ),
        },
        "normalized_crop_corner_error": {
            "mean": mean(crop_normalized) if crop_normalized else None,
            "median": median(crop_normalized) if crop_normalized else None,
            "denominator": len(crop_normalized),
            "definition": (
                "Mean cyclic-aligned selected-crop corner distance divided by "
                "ground-truth box diagonal"
            ),
        },
        "incomplete_flagging": {
            "flagged": flagged,
            "denominator": incomplete,
            "rate_including_misses": flagged / incomplete if incomplete else None,
        },
        "usable_crop": {
            "confirmed_pass": usable,
            "fail": failed,
            "unscored": unscored,
            "missed": missed_full,
            "all_fully_visible": full_total,
            "confirmed_rate": usable / full_total if full_total else None,
            "scored_only_rate": usable / (usable + failed) if usable + failed else None,
            "reused_hash_verified_judgments": reused,
        },
        "latency_ms": {
            "median": median(latencies),
            "p95": float(np.percentile(latencies, 95)),
            "denominator_images": len(latencies),
        },
        "per_image": per_image,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
