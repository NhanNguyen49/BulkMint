# Independent card-detection holdout

## Current intake (2026-11-29)

Ten working photographs are named `holdout_01.jpg` through `holdout_10.jpg` in
`images/`. `intake_manifest.json` records the chronological original filename,
working filename, dimensions, user-provided expected count, SHA-256 hash, and
development-image independence checks for each photograph. The original
`ChatGPT Image…jpg` files are preserved byte for byte in
`~/Desktop/BulkMint_Holdout/`. The expected counts total 57; they are an intake
check, **not** completed ground-truth annotations. The old duplicate holdout
photos, draft annotations, and edit history were moved to the dated Desktop
archive recorded in the intake manifest. No holdout labels have been frozen or
scored.

Place **new original photographs** in [images](images/). Use JPEG, PNG, or WebP with the actual pixels exported upright (EXIF orientation 1). Aim for about 20 photos and 100–150 visible card instances; this is a collection goal, not a detector threshold. Include several empty or non-card photos. Use different card arrangements and scenes from development and regression; do not use crops, augmentations, or another frame of an existing arrangement.

Vary card counts, spacing, near-touching and overlapping cards, frame clipping, in-plane rotation, sideways orientation, perspective, white and dark backgrounds, low contrast, glare, shadow, and mixed trading-card designs. Keep original resolution. Check for personal information before sharing the photographs.

## Human annotation, with no detector predictions

From `backend/`, open the local editor:

```bash
.venv/bin/python scripts/annotate_card_dataset.py --split holdout
```

For these new photographs, first click **Draw boxes** in the corner editor (or
open `http://127.0.0.1:8765/boxes`). Draw and save every visible card box by
hand; save the empty negative image with zero boxes. Then reload the main
`http://127.0.0.1:8765/` page to place physical corners and enter visibility
and repositioning metadata. Box saves start a draft with unanswered corner
fields and do not use detector output. Once any corner or visibility annotation
is saved, the box setup route refuses to overwrite that work.

The holdout editor loads all previously saved same-stem JSON in [annotations](annotations/). Select an existing box, choose **Place corners**, then click the physical outer corners clockwise, beginning at the card's own top-left: top-left, top-right, bottom-right, bottom-left. Four visible points form a closed polygon. Drag any point to refine it. Use the corner buttons to mark an occluded, frame-clipped, or uncertain corner without inventing a location. The saved rectangle, card ID, and other annotation fields stay intact. Each changed save keeps a pre-edit copy under `annotation_history/`; a previously verified review becomes a draft after an edit.

Use the mouse wheel to zoom at the pointer, Space or middle-button drag to pan, and **Fit** to see the whole photograph. The sidebar displays selected corner coordinates and the pointer position in original-image pixels. Shortcuts: `1`–`4` select a corner; `O`, `C`, or `U` mark it occluded, clipped, or uncertain; `Delete` clears the selected point; `Ctrl/Cmd+Z` and `Ctrl/Cmd+Y` undo and redo; `Ctrl/Cmd+S` saves; `F` fits the image. The editor validates a complete four-point polygon as distinct, convex, clockwise, and non-self-intersecting before saving. The server repeats these checks. An incomplete polygon remains unscored for polygon metrics.

The rectangles remain useful for detection matching, but a rotated or perspective-distorted card cannot be described accurately by an axis-aligned box alone. Physical-corner labels allow polygon IoU and corner localization error while preserving the original box-based evaluation. No detector output supplies annotation points.

For older box-only annotations, add unanswered review fields without generating labels from predictions:

```bash
.venv/bin/python scripts/holdout_dataset.py scaffold
```

Open each annotation JSON and fill any remaining `null` fields by inspecting the **original full-resolution photograph**. `scaffold` intentionally leaves visibility, corners, and reposition decisions unanswered. Do not run `scaffold` on a file that already contains human metadata; it refuses to overwrite that work.

Each card uses the existing `x`, `y`, `width`, `height` box fields and these additional fields:

```json
{
  "x": 70,
  "y": 60,
  "width": 280,
  "height": 440,
  "visibility": "fully_visible",
  "overlapping": false,
  "frame_clipped": false,
  "needs_reposition": false,
  "reposition_reason": null,
  "corners": [[70, 60], [350, 60], [350, 500], [70, 500]],
  "corner_status": ["visible", "visible", "visible", "visible"],
  "corner_note": ""
}
```

`corners` are the **physical outer corners**, ordered in card-native orientation: top-left, top-right, bottom-right, bottom-left, even if the photograph is rotated. Use `null` for a hidden or visually unreliable corner, mark that slot `occluded`, `frame_clipped`, or `uncertain` in `corner_status`, and explain it in `corner_note`; never infer hidden pixels. Four valid corners allow polygon IoU and corner localization error. Boxes surround the visible card pixels and remain within the image, including for incomplete cards. `visibility` is `fully_visible`, `overlapping`, or `frame_clipped`. Set `overlapping` and `frame_clipped` independently, since a card can have both conditions. A fully visible card can still be in an overlapping arrangement if it is on top. Incomplete cards require `needs_reposition: true` and a reason.

Set image-level `tags` to observed collection conditions, such as `sideways`, `glare`, `white_background`, `overlap`, or `negative`. For a negative image, use `"expected_count": 0` and `"cards": []`. Do not add a placeholder card. Confirm `expected_count` equals the number of visible card instances.

After checking the original and overlay, record independent human sign-off at the top of each JSON:

```json
"review": {
  "status": "verified",
  "reviewer": "Reviewer name",
  "verified_at": "2026-12-01T15:00:00Z"
}
```

Use these detector-free commands to check labels and generate ground-truth overlays:

```bash
.venv/bin/python scripts/holdout_dataset.py validate
.venv/bin/python scripts/holdout_dataset.py preview
```

Inspect every [ground-truth preview](../../../test-artifacts/holdout-annotation-previews/index.html) against its full-resolution original. Correct boxes, corner locations, visibility, and reposition requirements before the freeze. A second person should review the overlays where available. Record the actual verifier in each annotation; the scripts do not claim that a machine has visually verified the labels.

## Freeze before either detector runs

After **all** annotations are human verified, run:

```bash
.venv/bin/python scripts/holdout_dataset.py freeze --reviewer "Your name"
.venv/bin/python scripts/holdout_dataset.py verify
```

The freeze copies annotations to `frozen_v1/annotations/` and records SHA-256 hashes of every image and annotation in `frozen_v1/manifest.json`. It refuses an empty set, unreviewed labels, duplicate files, and overwrite of an existing freeze. Both comparison implementations refuse to run if the freeze is absent or a checksum changes. Preserve this first freeze; if a label error is discovered later, retire the evaluation version and document a new holdout protocol rather than editing the scored labels in place.

## Independent comparison after freeze

From `backend/`:

```bash
.venv/bin/python scripts/compare_holdout_detectors.py capture
```

The capture verifies both versioned source hashes in `backend/detector_versions/manifest.json`, then runs **final-v2** and the **joint candidate** once on the same frozen images. Results, native crops, overlays, and two unscored human-review templates go to `backend/test-artifacts/holdout-comparison-v1/`. Fill `review-final_v2.json` and `review-joint_candidate.json` by inspecting each native crop. Set each field to `pass`, `fail`, or `unscored`; record reviewer and change top-level status to `verified` only after review. The templates are crop judgments, never ground-truth annotations.

```bash
.venv/bin/python scripts/compare_holdout_detectors.py report
```

The report uses one-to-one box matching at IoU ≥ 0.5 and includes detection precision/recall/F1, matched box IoU, raw detector and selected-crop polygon IoU and mean corner error for verified four-corner labels, manual crop findings, incomplete-card flags, negative-image false positives, per-image results, and latency. Corner error is measured in original-image pixels after cyclic alignment of the clockwise corners; it does not score upright orientation. Detector order alternates by photograph to reduce warm-cache bias; latency includes crop encoding and excludes image file I/O and manual review rendering. **Confirmed usable crop rate divides human passes by all fully visible labeled cards**, including misses and unscored matches. The scored-only rate divides passes by manually scored matched crops and is reported separately. No usable-crop result is inferred from box or polygon IoU.

Recommend a default only after human review, considering confirmed usable rate, missed and contaminated cards, incomplete-card safety, empty-image false positives, reliability, source complexity, and latency. Do not tune either detector on this holdout. If holdout failures guide a new implementation, retire this holdout version as development data and collect a replacement independent holdout.
