"""Repeatable research capture for joint quadrilateral trials.

Run from backend/: .venv/bin/python scripts/experiment_joint_quad.py
  --trial joint-2 --output test-artifacts/development/joint-quad-repeat
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from html import escape
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from card_detector import (  # noqa: E402
    OpenCVCardDetector,
    _clip_candidate_to_image,
    _has_independent_visual_evidence,
    render_crop_preview,
)
from joint_quad_refinement import optimize, ordered_corners  # noqa: E402
from scripts.evaluate_card_detection import DATASET, evaluate_split  # noqa: E402
from scripts.preview_card_detection_dataset import source_image  # noqa: E402

ARTIFACTS = Path(__file__).resolve().parents[1] / "test-artifacts" / "development"
AUDIT = ARTIFACTS / "crop-refined-final-v2" / "crop-audit.json"


def render_quad_crop(image: Image.Image, quad: np.ndarray, settings: Any) -> bytes:
    # Reuse final-v2's perspective correction and orientation implementation.
    from card_detector import DetectionCandidate  # noqa: PLC0415

    candidate = DetectionCandidate(
        x=round(float(quad[:, 0].min())),
        y=round(float(quad[:, 1].min())),
        width=round(float(np.ptp(quad[:, 0]))),
        height=round(float(np.ptp(quad[:, 1]))),
        confidence=1.0,
        area=abs(float(cv2.contourArea(quad))),
        source="border_refined_recovery",
        corners=tuple((float(p[0]), float(p[1])) for p in quad),
    )
    import base64  # noqa: PLC0415

    uri = render_crop_preview(image, candidate, settings)
    return base64.b64decode(uri.split(",", 1)[1])


def draw_overlay(
    image: Image.Image, original: np.ndarray, proposed: np.ndarray, accepted: bool
) -> Image.Image:
    preview = image.copy()
    draw = ImageDraw.Draw(preview)
    draw.line(
        [tuple(map(float, p)) for p in np.vstack((original, original[0]))], fill="cyan", width=4
    )
    draw.line(
        [tuple(map(float, p)) for p in np.vstack((proposed, proposed[0]))],
        fill="lime" if accepted else "orange",
        width=4,
    )
    for point in proposed:
        x, y = map(float, point)
        draw.ellipse((x - 5, y - 5, x + 5, y + 5), outline="yellow", width=3)
    return preview


def run(trial: str, output: Path) -> None:
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Refusing to overwrite experiment: {output}")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(__file__, output / "experiment_joint_quad.py")
    detector = OpenCVCardDetector()
    audit = json.loads(AUDIT.read_text())
    reviewed = {(row["image"], row["prediction_id"]): row for row in audit["predictions"]}
    report: dict[str, Any] = {
        "trial": trial,
        "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "images": [],
    }
    for path in sorted((DATASET / "development" / "images").glob("*.jpg")):
        image = Image.open(path).convert("RGB")
        rgb = np.asarray(image)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        edges = cv2.Canny(gray, 40, 120)
        original_result = detector.detect(source_image(path))
        candidates = [
            clipped
            for candidate in detector._detect_candidates(rgb)
            if (
                clipped := _clip_candidate_to_image(
                    candidate, image_width=image.width, image_height=image.height
                )
            )
            is not None
            and _has_independent_visual_evidence(gray, clipped)
        ]
        assert len(candidates) == original_result.count
        quads = [
            ordered_corners(candidate.corners)
            for candidate in candidates
            if candidate.corners is not None
        ]
        assert len(quads) == len(candidates)
        image_report: dict[str, Any] = {"image": path.name, "detections": []}
        image_output = output / path.stem
        image_output.mkdir()
        for index, (candidate, original) in enumerate(zip(candidates, quads, strict=True)):
            proposed, details = optimize(gray, edges, original, index, quads, trial)
            old_path = ARTIFACTS / "crop-refined-final-v2" / path.stem / f"crop-{index:02}.jpg"
            shutil.copy2(old_path, image_output / f"before-{index:02}.jpg")
            if details["accepted"]:
                (image_output / f"after-{index:02}.jpg").write_bytes(
                    render_quad_crop(image, proposed, detector.settings)
                )
            else:
                shutil.copy2(old_path, image_output / f"after-{index:02}.jpg")
            visible_quad = (
                np.asarray(details["best"]["corners"], dtype=np.float32)
                if details["best"] is not None
                else original
            )
            overlay = draw_overlay(image, original, visible_quad, details["accepted"])
            overlay.thumbnail((1600, 1600))
            overlay.save(image_output / f"quad-{index:02}.jpg", quality=90)
            row = reviewed.get((path.name, index))
            details.update(
                {
                    "prediction_id": index,
                    "candidate_source": candidate.source,
                    "original_corners": original.round(2).tolist(),
                    "proposed_corners": proposed.round(2).tolist(),
                    "prior_manual_verdict": row["usable_crop"] if row else "unmatched",
                    "before_sha256": hashlib.sha256(old_path.read_bytes()).hexdigest(),
                    "after_sha256": hashlib.sha256(
                        (image_output / f"after-{index:02}.jpg").read_bytes()
                    ).hexdigest(),
                }
            )
            image_report["detections"].append(details)
        report["images"].append(image_report)
    report["detection_metrics"] = evaluate_split("development", 0.5)
    (output / "joint-scores.json").write_text(json.dumps(report, indent=2) + "\n")
    write_index(report, output)


def write_index(report: dict[str, Any], output: Path) -> None:
    """Link native crops, proposed corners, and all recorded edge evidence."""
    parts = [
        "<!doctype html><meta charset='utf-8'><title>Joint quad review</title>",
        "<style>body{font:16px system-ui;background:#171b21;color:#eee;margin:24px}"
        "a{color:#8ac7ff}section{border-top:2px solid #555;padding:20px 0}"
        "article{background:#252b33;margin:12px 0;padding:12px}"
        "img{max-width:30%;max-height:600px;object-fit:contain;margin:6px}"
        "pre{white-space:pre-wrap;overflow:auto}</style>",
        f"<h1>{escape(report['trial'])}: joint quadrilateral review</h1>",
        "<p>Cyan is the original quad; green is accepted; orange is the best rejected proposal. "
        "Native before and after crops are linked. Scores do not replace manual review.</p>",
    ]
    for item in report["images"]:
        original = DATASET / "development" / "images" / item["image"]
        original_link = escape(os.path.relpath(original, output), quote=True)
        parts.append(
            f"<section><h2>{escape(item['image'])}</h2>"
            f"<a href='{original_link}'>Original photograph</a>"
        )
        for row in item["detections"]:
            stem = Path(item["image"]).stem
            number = row["prediction_id"]
            links = [f"{stem}/{kind}-{number:02}.jpg" for kind in ("before", "after", "quad")]
            evidence = {
                "baseline": row["baseline"],
                "edge_candidates": row["edge_candidates"],
                "best": row["best"],
                "runner_up": row["runner_up"],
                "accepted": row["accepted"],
                "reason": row["reason"],
            }
            parts.append(
                f"<article><h3>Prediction {number} · prior {escape(row['prior_manual_verdict'])} "
                f"· {'accepted' if row['accepted'] else 'rejected'}</h3>"
                + "".join(
                    f"<a href='{escape(link, quote=True)}'>"
                    f"<img src='{escape(link, quote=True)}'></a>"
                    for link in links
                )
                + f"<details><summary>Edge evidence and joint scores</summary>"
                f"<pre>{escape(json.dumps(evidence, indent=2))}</pre></details></article>"
            )
        parts.append("</section>")
    (output / "index.html").write_text("\n".join(parts) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", choices=("joint-1", "joint-2", "joint-3"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.trial, args.output)


if __name__ == "__main__":
    main()
