"""Render annotation, detector comparison, and crop sheets for review."""

from __future__ import annotations

import argparse
import base64
import json
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from card_detector import OpenCVCardDetector  # noqa: E402
from image_validation import ImageObject, ValidatedImage  # noqa: E402

DATASET = Path(__file__).resolve().parents[1] / "tests" / "card_detection_dataset"


def source_image(path: Path) -> ValidatedImage:
    content = path.read_bytes()
    suffix = path.suffix.lower()
    content_type = "image/jpeg" if suffix in {".jpg", ".jpeg"} else f"image/{suffix[1:]}"
    source = ImageObject(
        content=content,
        content_type=content_type,
        extension=suffix[1:],
        byte_size=len(content),
        sha256="0" * 64,
    )
    return ValidatedImage(original=source, normalized=source)


def draw_box(
    draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], label: str, color: str
) -> None:
    x, y, width, height = box
    draw.rectangle((x, y, x + width, y + height), outline=color, width=5)
    label_y = y + 5 if y < 24 else y - 22
    draw.rectangle((x, label_y, x + max(65, len(label) * 8), label_y + 20), fill=color)
    draw.text((x + 3, label_y + 2), label, fill="black")


def render(path: Path, annotation: dict[str, object], output: Path) -> None:
    with Image.open(path) as original:
        ground_truth = original.convert("RGB")
    truth_draw = ImageDraw.Draw(ground_truth)
    cards = annotation["cards"]
    assert isinstance(cards, list)
    for index, card in enumerate(cards):
        status = str(card.get("visibility", "fully_visible"))
        draw_box(
            truth_draw,
            (int(card["x"]), int(card["y"]), int(card["width"]), int(card["height"])),
            f"GT {index} {status}",
            "#20e070" if status == "fully_visible" else "#ffd050",
        )
    ground_truth.save(output / f"{path.stem}-annotation.jpg", quality=90)

    result = OpenCVCardDetector().detect(source_image(path))
    comparison = ground_truth.copy()
    prediction_draw = ImageDraw.Draw(comparison)
    for detection in result.detections:
        draw_box(
            prediction_draw,
            (detection.x, detection.y, detection.width, detection.height),
            f"P {detection.index}",
            "#ff5555",
        )
    comparison.save(output / f"{path.stem}-comparison.jpg", quality=90)

    columns = 4
    cell_width, cell_height = 200, 260
    rows = max(1, (len(result.detections) + columns - 1) // columns)
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "#202020")
    sheet_draw = ImageDraw.Draw(sheet)
    for index, detection in enumerate(result.detections):
        crop = Image.open(BytesIO(base64.b64decode(detection.crop_image.split(",", 1)[1])))
        crop.thumbnail((cell_width - 16, cell_height - 32))
        x = (index % columns) * cell_width + (cell_width - crop.width) // 2
        y = (index // columns) * cell_height + 25
        sheet.paste(crop, (x, y))
        sheet_draw.text((x, y - 18), f"P {index}", fill="white")
    sheet.save(output / f"{path.stem}-crops.jpg", quality=90)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "regression"), required=True)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    root = DATASET / args.split
    output = args.output_dir or Path(__file__).resolve().parents[1] / "test-artifacts" / args.split
    output.mkdir(parents=True, exist_ok=True)
    names = []
    for path in sorted((root / "images").iterdir()):
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        annotation = json.loads((root / "annotations" / f"{path.stem}.json").read_text())
        render(path, annotation, output)
        names.append(path.stem)
        print(path.stem)
    links = "\n".join(
        f'<tr><td>{name}</td><td><a href="{name}-annotation.jpg">ground truth</a></td>'
        f'<td><a href="{name}-comparison.jpg">comparison</a></td>'
        f'<td><a href="{name}-crops.jpg">crops</a></td></tr>'
        for name in names
    )
    (output / "index.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Card detection previews</title>"
        "<h1>Card detection previews</h1><p>Green: fully visible ground truth; "
        "yellow: overlapping or frame clipped; red: detector prediction.</p>"
        f"<table border='1'><tr><th>Image</th><th>Annotation</th>"
        f"<th>Comparison</th><th>Crops</th></tr>{links}</table>"
    )
    print(f"Previews: {output}")


if __name__ == "__main__":
    main()
