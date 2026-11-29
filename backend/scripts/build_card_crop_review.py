"""Build a self-contained local index for manually audited detector crops."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any

FIELDS = (
    "boundary_complete",
    "four_corners_preserved",
    "single_card",
    "upright",
    "perspective_corrected",
    "name_and_id_preserved",
    "no_neighboring_card_content",
    "no_unrelated_object_content",
    "reposition_flag_result",
    "usable_crop",
)
STATUSES = {"pass", "fail", "unscored"}


def link(path: Path, output: Path) -> str:
    return escape(os.path.relpath(path, output.parent), quote=True)


def render(audit: dict[str, Any], metrics: dict[str, Any], previews: Path, output: Path) -> str:
    rows = audit["predictions"]
    by_key = {(row["image"], row["prediction_id"]): row for row in rows}
    expected = {
        (image["image"], match["prediction"])
        for image in metrics["images"]
        for match in image["matches"]
    }
    if set(by_key) != expected or len(by_key) != len(rows):
        raise ValueError("Audit entries do not match the benchmark predictions")
    for row in rows:
        if any(row[field] not in STATUSES for field in FIELDS):
            raise ValueError(f"Invalid review status: {row['image']} P{row['prediction_id']}")
        crop = output.parent / Path(row["image"]).stem / f"crop-{row['prediction_id']:02}.jpg"
        if hashlib.sha256(crop.read_bytes()).hexdigest() != row["crop_sha256"]:
            raise ValueError(f"Audited crop changed: {crop}")

    counts = Counter((row["visibility"], row["usable_crop"]) for row in rows)
    summary = "".join(
        f"<tr><td>{escape(visibility)}</td>"
        + "".join(
            f"<td>{counts[(visibility, status)]}</td>" for status in ("pass", "fail", "unscored")
        )
        + "</tr>"
        for visibility in ("fully_visible", "overlapping", "frame_clipped")
    )
    sections = []
    for image in metrics["images"]:
        image_name = image["image"]
        stem = Path(image_name).stem
        original = (
            output.parents[3]
            / "tests"
            / "card_detection_dataset"
            / "development"
            / "images"
            / image_name
        )
        references = "".join(
            f'<a href="{link(path, output)}"><img src="{link(path, output)}" '
            f'alt="{escape(title)} for {escape(stem)}"></a>'
            for title, path in (
                ("Original", original),
                ("Ground truth", previews / f"{stem}-annotation.jpg"),
                ("Prediction", previews / f"{stem}-comparison.jpg"),
            )
        )
        cards = []
        for match in sorted(image["matches"], key=lambda item: item["prediction"]):
            row = by_key[(image_name, match["prediction"])]
            crop = output.parent / stem / f"crop-{match['prediction']:02}.jpg"
            results = "".join(
                f"<tr><th>{escape(field.replace('_', ' '))}</th>"
                f'<td class="{row[field]}">{row[field]}</td></tr>'
                for field in FIELDS
            )
            cards.append(
                f"<article><h3>GT {row['ground_truth_id']} · P {row['prediction_id']} · "
                f'{escape(row["visibility"])}</h3><a href="{link(crop, output)}">'
                f'<img class="crop" src="{link(crop, output)}" alt="Full-resolution crop"></a>'
                f"<table>{results}<tr><th>Detector reposition flag</th>"
                f"<td>{str(row['reposition_flag']).lower()}</td></tr>"
                f"<tr><th>Requires review</th><td>{str(row['requires_review']).lower()}</td></tr>"
                f"<tr><th>Listing ready</th><td>{str(row['listing_ready']).lower()}</td></tr>"
                "</table>"
                f"<p>{escape(row['failure_reason'] or 'No visible failure recorded')}</p></article>"
            )
        sections.append(
            f"<section><h2>{escape(image_name)} · {image['tp']} matches</h2>"
            f'<div class="references">{references}</div><div class="cards">'
            + "".join(cards)
            + "</div></section>"
        )
    return (
        "<!doctype html><meta charset='utf-8'><title>Card crop audit</title>"
        "<style>body{font:16px system-ui;background:#171b21;color:#eee;margin:24px}"
        "a{color:#8ac7ff}section{border-top:2px solid #555;padding:20px 0}"
        ".references{display:flex;gap:12px;overflow:auto}.references img{height:300px}"
        ".cards{display:flex;gap:18px;overflow:auto;padding:12px 0}"
        "article{flex:none;width:420px;background:#252b33;padding:14px}"
        ".crop{max-width:none;width:auto;height:auto;max-height:768px}"
        "table{border-collapse:collapse}th,td{border:1px solid #555;padding:4px 8px}"
        ".pass{color:#6fdb9a}.fail{color:#ff9d91}.unscored{color:#ffd67e}"
        "</style><h1>Card crop audit</h1>"
        f"<p>{escape(audit['review_method'])}</p>"
        "<table><tr><th>Visibility</th><th>Usable pass</th><th>Fail</th><th>Unscored</th></tr>"
        f"{summary}</table>" + "".join(sections)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--metrics", type=Path, required=True)
    parser.add_argument("--previews", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    audit = json.loads(args.audit.read_text())
    metrics = json.loads(args.metrics.read_text())
    args.output.write_text(render(audit, metrics, args.previews, args.output))


if __name__ == "__main__":
    main()
