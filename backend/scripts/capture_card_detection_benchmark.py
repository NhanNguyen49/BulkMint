"""Capture repeatable detector outputs and diagnostics for one dataset split.

Run from backend/: .venv/bin/python scripts/capture_card_detection_benchmark.py
  --split development --output-dir test-artifacts/development/baseline-v1
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from card_detector import OpenCVCardDetector  # noqa: E402
from scripts.evaluate_card_detection import DATASET, SUFFIXES, evaluate_split  # noqa: E402
from scripts.preview_card_detection_dataset import source_image  # noqa: E402


def write_data_uri(uri: str, path: Path) -> None:
    path.write_bytes(base64.b64decode(uri.split(",", 1)[1]))


def capture(split: str, output: Path) -> None:
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Refusing to overwrite benchmark capture: {output}")
    output.mkdir(parents=True, exist_ok=True)
    folder = DATASET / split
    manifest: dict[str, Any] = {"version": 1, "split": split, "images": {}}
    latency_ms = []
    for image_path in sorted((folder / "images").iterdir()):
        if image_path.suffix.lower() not in SUFFIXES:
            continue
        annotation_path = folder / "annotations" / f"{image_path.stem}.json"
        image_dir = output / image_path.stem
        image_dir.mkdir()
        start = perf_counter()
        result = OpenCVCardDetector().detect(source_image(image_path), debug=True)
        duration = round((perf_counter() - start) * 1000, 2)
        latency_ms.append(duration)
        detections = []
        for detection in result.detections:
            write_data_uri(detection.crop_image, image_dir / f"crop-{detection.index:02}.jpg")
            detections.append(detection.model_dump(exclude={"crop_image"}))
        write_data_uri(result.debug_image, image_dir / "predictions.jpg")
        assert result.debug is not None
        for stage, uri in result.debug.stages.model_dump().items():
            write_data_uri(uri, image_dir / f"{stage}.jpg")
        (image_dir / "diagnostics.json").write_text(
            json.dumps(
                {
                    "latency_ms_with_debug": duration,
                    "detections": detections,
                    "batch_warnings": result.batch_warnings,
                    "counts": result.debug.counts.model_dump(),
                    "diagnostics": [item.model_dump() for item in result.debug.diagnostics],
                },
                indent=2,
            )
            + "\n"
        )
        manifest["images"][image_path.name] = {
            "image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
            "annotation_sha256": hashlib.sha256(annotation_path.read_bytes()).hexdigest(),
            "latency_ms_with_debug": duration,
        }
    report = evaluate_split(split, 0.5)
    report["diagnostic_capture_latency_ms"] = {
        "median": round(median(latency_ms), 2) if latency_ms else None,
        "per_image": latency_ms,
        "note": "Includes debug stages and crop encoding; not production inference latency.",
    }
    (output / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "regression"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    capture(args.split, args.output_dir)


if __name__ == "__main__":
    main()
