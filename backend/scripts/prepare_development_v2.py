"""Prepare reviewable polygon-label proposals without changing source annotations."""

from __future__ import annotations

import argparse
import hashlib
import json
from copy import deepcopy
from html import escape
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

DATASET = Path(__file__).resolve().parents[1] / "tests" / "card_detection_dataset"
REVIEW = DATASET / "development" / "v2_annotation_review"
BOX_KEYS = ("x", "y", "width", "height")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def box_iou(first: dict[str, Any], second: dict[str, Any]) -> float:
    ax, ay, aw, ah = (first[key] for key in BOX_KEYS)
    bx, by, bw, bh = (second[key] for key in BOX_KEYS)
    overlap = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(
        0, min(ay + ah, by + bh) - max(ay, by)
    )
    union = aw * ah + bw * bh - overlap
    return overlap / union if union else 0.0


def match_cards(
    old: list[dict[str, Any]], new: list[dict[str, Any]]
) -> list[tuple[int, float, float]]:
    """Match each newly drawn box to a unique frozen-v1 box; never use list position."""
    if len(old) != len(new):
        raise ValueError(f"Card counts differ: frozen_v1={len(old)}, new={len(new)}")
    if not new:
        return []
    result = []
    for card in new:
        ranked = sorted(
            ((box_iou(previous, card), index) for index, previous in enumerate(old)), reverse=True
        )
        best, index = ranked[0]
        runner_up = ranked[1][0] if len(ranked) > 1 else 0.0
        if best < 0.7 or best - runner_up < 0.15:
            raise ValueError(
                f"Ambiguous card correspondence: best IoU={best:.3f}, next={runner_up:.3f}"
            )
        result.append((index, best, runner_up))
    if len({index for index, _, _ in result}) != len(old):
        raise ValueError("Two new boxes match the same frozen_v1 card")
    return result


def polygon_bbox(corners: Any) -> dict[str, int] | None:
    if not isinstance(corners, list) or len(corners) != 4 or any(p is None for p in corners):
        return None
    points = np.asarray(corners, dtype=np.float32)
    if points.shape != (4, 2) or len({tuple(p) for p in corners}) != 4:
        return None
    crosses = []
    for i in range(4):
        first = points[(i + 1) % 4] - points[i]
        second = points[(i + 2) % 4] - points[(i + 1) % 4]
        crosses.append(float(first[0] * second[1] - first[1] * second[0]))
    if not all(value > 1 for value in crosses) or not cv2.isContourConvex(points):
        return None
    low = np.floor(points.min(axis=0)).astype(int)
    high = np.ceil(points.max(axis=0)).astype(int)
    return {
        "x": int(low[0]),
        "y": int(low[1]),
        "width": int(high[0] - low[0]),
        "height": int(high[1] - low[1]),
    }


def proposed_tags(stem: str) -> list[str]:
    tokens = set(stem.split("-"))
    tags = []
    for token, tag in (
        ("empty", "negative"),
        ("dark", "dark_background"),
        ("white", "white_background"),
        ("sideways", "sideways"),
        ("rotated", "rotation"),
        ("overlapping", "overlap"),
        ("mouse", "non_card_object"),
        ("pokemon", "pokemon"),
    ):
        if token in tokens:
            tags.append(tag)
    if "one" in tokens and "piece" in tokens:
        tags.append("one_piece")
    return tags


def verify_sources(dataset: Path, review: Path) -> dict[str, Any]:
    backup_manifest = json.loads((review / "source_backup_manifest.json").read_text())
    v1_manifest = json.loads((dataset / "development/frozen_v1/manifest.json").read_text())
    if (
        sha256(dataset / "development/frozen_v1/manifest.json")
        != backup_manifest["frozen_v1_manifest_sha256"]
    ):
        raise ValueError("Frozen_v1 manifest changed after the manual-label backup")
    if set(v1_manifest["images"]) != {
        path.name
        for path in (dataset / "development/images").iterdir()
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    }:
        raise ValueError("Frozen_v1 image set changed")
    if set(backup_manifest["files"]) != {
        path.name for path in (review / "source_backup").glob("*.json")
    }:
        raise ValueError("Manual annotation backup file set changed")
    for name, entry in backup_manifest["files"].items():
        copy = review / "source_backup" / name
        if not copy.is_file() or sha256(copy) != entry["sha256"]:
            raise ValueError(f"Manual annotation backup changed: {name}")
    for name, entry in v1_manifest["images"].items():
        stem = Path(name).stem
        for path, digest in (
            (dataset / "development/images" / name, entry["image_sha256"]),
            (dataset / "development/annotations" / f"{stem}.json", entry["annotation_sha256"]),
            (
                dataset / "development/frozen_v1/annotations" / f"{stem}.json",
                entry["annotation_sha256"],
            ),
        ):
            if not path.is_file() or sha256(path) != digest:
                raise ValueError(f"Frozen_v1 source mismatch: {path}")
    return v1_manifest


def prepare(dataset: Path = DATASET, review: Path = REVIEW) -> dict[str, Any]:
    manifest = verify_sources(dataset, review)
    proposed_dir = review / "proposed_annotations"
    preview_dir = review / "previews"
    if (
        proposed_dir.exists()
        or preview_dir.exists()
        or (review / "metadata_proposals.json").exists()
    ):
        raise ValueError("V2 proposals already exist; refusing to overwrite review work")
    proposed_dir.mkdir(parents=True)
    preview_dir.mkdir()
    details: dict[str, Any] = {
        "status": "draft_requires_human_review",
        "source_backup_manifest_sha256": sha256(review / "source_backup_manifest.json"),
        "frozen_v1_manifest_sha256": sha256(dataset / "development/frozen_v1/manifest.json"),
        "images": {},
    }
    rows = []
    for name in sorted(manifest["images"]):
        stem = Path(name).stem
        original = json.loads((review / "source_backup" / f"{stem}.json").read_text())
        old = json.loads(
            (dataset / "development/frozen_v1/annotations" / f"{stem}.json").read_text()
        )
        matches = match_cards(old["cards"], original["cards"])
        proposal = deepcopy(original)
        proposal["version"] = 2
        proposal["tags"] = proposed_tags(stem)
        proposal["review"] = {"status": "draft", "reviewer": "", "verified_at": None}
        proposal["annotation_basis"] = "human_drawn_corners_with_frozen_v1_metadata_proposals"
        image_details: dict[str, Any] = {
            "image_sha256": manifest["images"][name]["image_sha256"],
            "source_annotation_sha256": sha256(review / "source_backup" / f"{stem}.json"),
            "cards": [],
            "issues_for_review": [],
        }
        for index, (card, (old_index, score, runner_up)) in enumerate(
            zip(proposal["cards"], matches, strict=True), 1
        ):
            v1 = old["cards"][old_index]
            source_card = original["cards"][index - 1]
            old_box = {key: source_card[key] for key in BOX_KEYS}
            old_visibility = v1["visibility"]
            existing_visibility = card.get("visibility")
            conflicts = []
            if existing_visibility is not None and existing_visibility != old_visibility:
                conflicts.append(
                    f"Current visibility {existing_visibility!r} conflicts with "
                    f"frozen_v1 {old_visibility!r}"
                )
            visibility = existing_visibility or old_visibility
            card["visibility"] = visibility
            card["historical_box"] = old_box
            card["polygon_bbox_proposal"] = polygon_bbox(card.get("corners"))
            card["corner_order_convention"] = "clockwise_cyclic"
            card["semantic_top_left_index"] = None
            statuses = card.get("corner_status", [])
            frame_clipped = visibility == "frame_clipped" or "frame_clipped" in statuses
            if "frame_clipped" not in card:
                card["frame_clipped"] = frame_clipped
            elif card["frame_clipped"] != frame_clipped:
                conflicts.append(
                    "Existing frame_clipped flag differs from proposed visibility/corner status"
                )
            overlapping = visibility == "overlapping" or "overlap" in proposal["tags"]
            if "overlapping" not in card:
                card["overlapping"] = overlapping
            elif card["overlapping"] != overlapping:
                conflicts.append("Existing overlapping flag differs from proposed scene/visibility")
            needs_reposition = visibility != "fully_visible" or card["frame_clipped"]
            if "needs_reposition" not in card:
                card["needs_reposition"] = needs_reposition
            elif card["needs_reposition"] != needs_reposition:
                conflicts.append("Existing reposition decision differs from proposed visibility")
            if card["needs_reposition"] and not card.get("reposition_reason"):
                card["reposition_reason"] = (
                    "Frame-clipped physical card; reposition and retake"
                    if card["frame_clipped"]
                    else "Card may be occluded; reposition and retake"
                )
            elif not card["needs_reposition"] and "reposition_reason" not in card:
                card["reposition_reason"] = None
            if any(point is None for point in card.get("corners", [])) and not card.get(
                "corner_note"
            ):
                card["corner_note"] = (
                    "Physical corner marked missing in source annotation; verify reason"
                )
                conflicts.append("Missing physical corner explanation needs human verification")
            elif "corner_note" not in card:
                card["corner_note"] = ""
            if (
                visibility == "fully_visible"
                and card["polygon_bbox_proposal"] is not None
                and not conflicts
            ):
                card.update(card["polygon_bbox_proposal"])
                card["bbox_source"] = "polygon_minmax_proposed"
            else:
                card["bbox_source"] = "historical_manual_box_pending_review"
            if conflicts:
                image_details["issues_for_review"].append({"card": index, "issues": conflicts})
            image_details["cards"].append(
                {
                    "card": index,
                    "frozen_v1_card": old_index + 1,
                    "correspondence_box_iou": round(score, 4),
                    "next_best_box_iou": round(runner_up, 4),
                    "source_visibility": existing_visibility,
                    "frozen_v1_visibility": old_visibility,
                    "proposed_visibility": visibility,
                    "historical_box": old_box,
                    "polygon_bbox_proposal": card["polygon_bbox_proposal"],
                    "proposed_box": {key: card[key] for key in BOX_KEYS},
                    "conflicts": conflicts,
                }
            )
        output = proposed_dir / f"{stem}.json"
        output.write_text(json.dumps(proposal, indent=2) + "\n")
        # Verify that no human-drawn corner or original box was changed in the proposal.
        saved = json.loads(output.read_text())
        for new_card, source_card in zip(saved["cards"], original["cards"], strict=True):
            if new_card.get("corners") != source_card.get("corners"):
                raise ValueError(f"Manual corners changed in proposal: {name}")
            if new_card["historical_box"] != {key: source_card[key] for key in BOX_KEYS}:
                raise ValueError(f"Historical box changed in proposal: {name}")
        matched_old_cards = [old["cards"][old_index] for old_index, _, _ in matches]
        render_preview(
            dataset / "development/images" / name,
            matched_old_cards,
            saved["cards"],
            preview_dir / f"{stem}.jpg",
        )
        details["images"][name] = image_details
        issue_count = len(image_details["issues_for_review"])
        rows.append(
            f"<li><a href='{escape(stem)}.jpg'>{escape(name)}</a> — "
            f"{len(saved['cards'])} cards, {issue_count} metadata conflicts</li>"
        )
    (review / "metadata_proposals.json").write_text(json.dumps(details, indent=2) + "\n")
    (preview_dir / "index.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Development v2 annotation review</title>"
        "<h1>Development v2 draft annotations</h1><p>Yellow: frozen_v1 box; magenta: "
        "new manually drawn box; green: proposed polygon-derived box; cyan: unchanged "
        "manual corner polygon. No detector predictions are shown. Review all tags, "
        "classifications, and conflicts before approving frozen_v2.</p><ul>"
        + "".join(rows)
        + "</ul>"
    )
    return details


def render_preview(
    image_path: Path, old_cards: list[dict[str, Any]], cards: list[dict[str, Any]], output: Path
) -> None:
    image = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(image)
    for index, card in enumerate(cards, 1):
        for box, color in (
            (old_cards[index - 1], "#ffd166"),
            (card["historical_box"], "#ff53be"),
            (card["polygon_bbox_proposal"], "#35e890"),
        ):
            if box is not None:
                x, y, width, height = (box[key] for key in BOX_KEYS)
                draw.rectangle((x, y, x + width, y + height), outline=color, width=3)
        corners = card.get("corners", [])
        for i, point in enumerate(corners):
            if point is None:
                continue
            px, py = point
            draw.ellipse((px - 5, py - 5, px + 5, py + 5), fill="#00dfff")
            draw.text((px + 6, py), str(i + 1), fill="#00dfff")
            nxt = corners[(i + 1) % 4]
            if nxt is not None:
                draw.line((px, py, nxt[0], nxt[1]), fill="#00dfff", width=3)
        draw.text(
            (card["historical_box"]["x"] + 3, card["historical_box"]["y"] + 3),
            f"{index} {card['visibility']}",
            fill="white",
            stroke_width=2,
            stroke_fill="#151515",
        )
    image.save(output, quality=92)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--review", type=Path, default=REVIEW)
    args = parser.parse_args()
    details = prepare(args.dataset, args.review)
    print(f"Prepared {len(details['images'])} development images for human v2 review")
    print(args.review / "previews/index.html")


if __name__ == "__main__":
    main()
