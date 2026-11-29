"""Build native-pixel paired crop sheets from an existing frozen capture.

This script reads captured outputs only. It never invokes either detector or
assigns a crop-quality judgment.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from backend.scripts.holdout_dataset import DEFAULT_ROOT, sha256, verify_freeze
from PIL import Image, ImageDraw, ImageFont

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "test-artifacts/holdout-comparison-v1"


def font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = Path("/System/Library/Fonts/Supplemental/Arial.ttf")
    return ImageFont.truetype(str(path), 28) if path.exists() else ImageFont.load_default()


def pair_crop(
    output: Path, stem: str, key: str, first: dict[str, object], second: dict[str, object]
) -> str:
    files = [output / str(item["crop_path"]) for item in (first, second)]
    for path, item in zip(files, (first, second), strict=True):
        if sha256(path) != item["crop_sha256"]:
            raise ValueError(f"Capture crop hash changed: {path}")
    crops = [Image.open(path).convert("RGB") for path in files]
    sheet = Image.new(
        "RGB", (sum(crop.width for crop in crops), max(crop.height for crop in crops) + 70), "#eee"
    )
    draw = ImageDraw.Draw(sheet)
    cursor = 0
    for title, crop in zip(("Final-v2", "Joint candidate"), crops, strict=True):
        draw.text((cursor + 12, 15), title, fill="black", font=font())
        sheet.paste(crop, (cursor, 70))
        cursor += crop.width
    destination = output / "paired-crops" / f"{stem}-{key}.jpg"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise ValueError(f"Refusing to overwrite native crop sheet: {destination}")
    sheet.save(destination, quality=96)
    return destination.relative_to(output).as_posix()


def main() -> None:
    output = DEFAULT_OUTPUT
    freeze = verify_freeze(DEFAULT_ROOT)
    capture_path = output / "capture.json"
    capture = json.loads(capture_path.read_text())
    if capture["holdout_manifest_sha256"] != sha256(DEFAULT_ROOT / "frozen_v1/manifest.json"):
        raise ValueError("Capture does not match the frozen holdout")
    if set(freeze["images"]) != {image["image"] for image in capture["images"]}:
        raise ValueError("Capture image set differs from frozen holdout")
    index = output / "side-by-side-review.html"
    if index.exists():
        raise ValueError(f"Refusing to overwrite review index: {index}")
    parts = [
        "<!doctype html><meta charset='utf-8'><title>BulkMint holdout crop review</title>",
        "<style>body{font:16px system-ui;background:#16191e;color:#f1f1f1;margin:2rem}"
        "a{color:#8fd0ff}section{border-top:2px solid #666;margin-top:3rem;padding-top:1rem}"
        "img{max-width:100%;height:auto}figure{margin:1rem 0;padding:1rem;background:#262c34}"
        ".overlays{display:grid;grid-template-columns:1fr 1fr;gap:1rem}"
        ".overlays img{max-height:650px;object-fit:contain}"
        "details{margin:1rem 0}</style>",
        "<h1>Frozen holdout: paired native-resolution crop review</h1>",
        "<p>Click any image to inspect original pixels. Every crop-quality judgment remains "
        "unscored. Edit the capture's review-final_v2.json and review-joint_candidate.json "
        "after human inspection. Labels and misses remain in the denominator.</p>",
    ]
    identical = 0
    paired = 0
    for image in capture["images"]:
        stem = Path(image["image"]).stem
        annotation = json.loads((DEFAULT_ROOT / "annotations" / f"{stem}.json").read_text())
        blocks = image["versions"]
        first = blocks["final_v2"]
        second = blocks["joint_candidate"]
        lookup = {
            name: {
                match["label"]: block["detections"][match["prediction"]]
                for match in block["matches"]
            }
            for name, block in (("final_v2", first), ("joint_candidate", second))
        }
        parts.append(
            f"<section><h2>{escape(image['image'])} — {len(annotation['cards'])} cards</h2>"
        )
        original = f"../../tests/card_detection_dataset/holdout/images/{stem}.jpg"
        parts.append(f"<p><a href='{escape(original)}'>Original photograph</a></p>")
        parts.append("<div class='overlays'>")
        for name in ("final_v2", "joint_candidate"):
            overlay = f"{name}/{stem}/comparison.jpg"
            parts.append(
                f"<a href='{overlay}'><strong>{escape(name)} detection overlay</strong><br>"
                f"<img src='{overlay}'></a>"
            )
        parts.append("</div>")
        for label, card in enumerate(annotation["cards"]):
            a = lookup["final_v2"].get(label)
            b = lookup["joint_candidate"].get(label)
            heading = f"GT {card['id']} — {card['visibility']}"
            if a is None or b is None:
                parts.append(
                    f"<figure><h3>{escape(heading)}</h3><p>Missed: "
                    f"final-v2={a is None}, joint={b is None}</p></figure>"
                )
                continue
            paired += 1
            identical += a["crop_sha256"] == b["crop_sha256"]
            path = pair_crop(output, stem, f"gt-{card['id']}", a, b)
            parts.append(
                f"<figure><h3>{escape(heading)} · predictions {a['index']} / "
                f"{b['index']}</h3><a href='{path}'><img src='{path}'></a>"
                f"<p>Identical crop bytes: {a['crop_sha256'] == b['crop_sha256']}. "
                "Boundary, corners, purity, upright orientation, perspective, name/ID, "
                "contamination, and usable-crop verdict: unscored.</p></figure>"
            )
        matched_a = {match["prediction"] for match in first["matches"]}
        matched_b = {match["prediction"] for match in second["matches"]}
        extra_a = [item for i, item in enumerate(first["detections"]) if i not in matched_a]
        extra_b = [item for i, item in enumerate(second["detections"]) if i not in matched_b]
        for item_a, item_b in zip(extra_a, extra_b, strict=False):
            path = pair_crop(output, stem, f"false-positive-{item_a['index']}", item_a, item_b)
            parts.append(
                f"<figure><h3>Unmatched detection / false positive</h3>"
                f"<a href='{path}'><img src='{path}'></a></figure>"
            )
        parts.append("</section>")
    parts.insert(
        5,
        f"<p>Paired matched crops: {paired}; byte-identical pairs: {identical}. "
        "The paired JPEGs contain each original decoded crop at its native pixel size.</p>",
    )
    index.write_text("\n".join(parts) + "\n")
    print(index)


if __name__ == "__main__":
    main()
