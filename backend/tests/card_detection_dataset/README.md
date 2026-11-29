# Card detection dataset

Keep real photographs in one of these splits:

- `development/images/`: images used while changing the detector.
- `regression/images/`: verified cases that must keep passing.
- `holdout/images/`: final evaluation images. Do not inspect or tune against these.

The independent holdout collection, four-corner annotation, human verification,
freeze, and two-version comparison steps are documented in
`holdout/README.md`. The holdout evaluator now requires a frozen manifest;
`--final-evaluation` alone cannot bypass that gate.

Each image gets a same-stem JSON file in the split's `annotations/` directory.
Do not write coordinates manually. From `backend/`, run:

```bash
python scripts/annotate_card_dataset.py --split development
```

Open the printed local URL, choose an image, drag one tight rectangle around each
complete card, and select **Save annotation**. Click a rectangle and press Delete
to remove it. Re-draw a box when it needs adjustment.

## Adding photos

1. Put original JPEG, PNG, or WebP files directly in `<split>/images/`.
2. Keep the original resolution and avoid screenshots of another preview.
3. Use the annotator to create the JSON label.
4. For holdout images, label them but do not run detector evaluation until final
   evaluation. Holdout results must not guide thresholds or implementation.

The JSON format stores pixel boxes as `{x, y, width, height}` plus the source image
dimensions. `expected_count` is generated from the number of boxes. Boxes should
cover the complete visible physical card, including its outer edge. Label visible
partial cards and set `visibility` to `overlapping` or `frame_clipped`; these are
counted for detection but are not considered listing-ready crops.

## Evaluation

From `backend/`, run `python scripts/evaluate_card_detection.py --split development`
for tuning feedback or `--split regression` to check known cases. The evaluator
uses one-to-one box matches at IoU 0.5 and reports detection precision, recall,
F1, mean matched box IoU, false positives, missed labels, merged predictions,
and crop flags. A detection match does not establish crop usability. Crop flags
use box overlap, decoded size, and aspect as prompts for visual inspection.
Polygon IoU remains unavailable until verified ground-truth corners and
prediction polygons are exposed. The evaluator reports repositioning flags
against incomplete labels separately; an unmatched card cannot receive a
per-detection flag.

The reviewed development labels are frozen in `development/frozen_v1/` with
SHA-256 hashes for every original image and annotation. Evaluation fails if a
source file or the frozen copy changes. Add new photographs to a new benchmark
version instead of changing these labels to improve a detector score.

Capture a local run, including crop files, predictions, intermediate stage
images, candidate diagnostics, latency, and metrics, with:

```bash
.venv/bin/python scripts/capture_card_detection_benchmark.py \
  --split development --output-dir test-artifacts/development/run-name
```

The capture command refuses to overwrite an existing run. Baseline `v1` was
captured before detector changes in `test-artifacts/development/baseline-v1/`.
Local captures are ignored by Git; retain the directory when comparing runs.

After reviewing every saved crop at native resolution, store the individual
pass/fail/unscored judgments in a checkpoint-specific `crop-audit.json`. Build
the consolidated local review index with:

```bash
.venv/bin/python scripts/build_card_crop_review.py \
  --audit test-artifacts/development/crop-refined-final-v2/crop-audit.json \
  --metrics test-artifacts/development/crop-refined-final-v2/metrics.json \
  --previews test-artifacts/development/crop-refined-final-previews \
  --output test-artifacts/development/crop-refined-final-v2/index.html
```

The index verifies saved crop hashes and shows originals, overlays, native
crop files, and every individual judgment. Never carry an old crop verdict
forward to a new detector run without visual review of the new crop.
Detector responses set `listing_ready=false` for every unverified crop and
provide `needs_reposition`, `requires_review`, and `batch_warnings`. Consumers
must honor these fields; the crop JPEG is a preview, not a verified listing
image. This benchmark does not test downstream listing enforcement.

To score crop quality after visual review, write a version 1 JSON file such as:

```json
{
  "version": 1,
  "images": {
    "05-single-card-dark.jpg": {
      "0": {
        "boundary_complete": true,
        "single_card": true,
        "upright": true,
        "usable": true
      }
    }
  }
}
```

Keys under each image are detector prediction indices shown on crop sheets.
`boundary_complete` means the entire card edge is present, `single_card` means
no neighboring card is included, and `upright` means text is right-side up.
`usable` is a separate visual judgment and is allowed only for predictions
matched to fully visible cards. Omit judgments that have not been visually
verified; the report gives reviewed denominators and null rates for unreviewed
metrics. Run `python scripts/evaluate_card_detection.py --split development
--crop-review /path/to/review.json` to include these metrics. A review file is
specific to a detector version because prediction indices can change.

Only run `--split holdout --final-evaluation` after detector changes are frozen.
Never use holdout findings to select detector thresholds. The split directories
must contain independent original photos, each with a same-stem annotation.
Optional image-level `tags` in the JSON can describe conditions such as
`low_light`, `rotation`, or `partial_occlusion`; they do not change matching.
Each card can also have `visibility` set to `fully_visible`, `overlapping`, or
`frame_clipped`; a sideways card can have `orientation` set to `sideways`.
These fields preserve review context without changing the box match rule.

Generate ground-truth overlays, prediction comparisons, and crop sheets with:

```bash
python scripts/preview_card_detection_dataset.py --split development
```

Open `backend/test-artifacts/development/index.html`. Generated previews and
evaluation reports stay outside version control.

For a useful unseen evaluation, provide separate development and holdout photos
for each of these cases: zero cards on a card-like background, one card, two to
four spaced cards, five or more tightly spaced cards, cluttered background,
camera perspective, in-plane rotation, dim or uneven light, glare, and partial
occlusion. Use different photos and card arrangements in the two splits. Label
every visible card, classify incomplete cards, and require manual repositioning
when the missing border or artwork prevents a complete crop.

## Independent holdout collection

Capture fresh original photographs after the detector and crop rules are frozen.
Do not include any development or regression photograph, a crop of one, an
augmented copy, or another frame of the same card arrangement. Use new scenes
and arrangements with zero cards, isolated cards, crowded rows, rotated and
sideways cards, white and dark backgrounds, glare, low contrast, varied camera
angles, and deliberate overlapping and frame-clipped cases. Keep original
resolution and orientation metadata. Include enough examples of each condition
to report them separately; do not choose only easy photographs.

Annotate every visible card independently before running the detector. Record
`fully_visible`, `overlapping`, or `frame_clipped` for each instance, and add
verified four-corner polygons where the physical corners are actually visible.
Do not infer hidden corners. Review the annotations and crop-quality rubric
before revealing detector results. Keep image and label checksums and reserve
the split for one final evaluation with `--split holdout --final-evaluation`.
Do not select thresholds or code changes from holdout results. If a failure
must guide development, move that image and all related frames to development,
retire that holdout version, and collect a new independent holdout set.

## Frozen development v2

`development/frozen_v2/` contains the owner-approved 77-card benchmark with
physical-corner labels. `development/v2_annotation_review/source_backup/`
preserves the original manual coordinates; the proposal and accepted JSONs
document the metadata decisions. Neither benchmark is an independent holdout.
The 14 development photographs are stored once in `development/images/`.

`development/evidence/` keeps the two native-crop manual audit JSON files,
baseline and checkpoint metrics, and the final v2 capture and summary. From
`backend/`, verify both freeze manifests and detector source versions, then
regenerate the ignored HTML overlays and native crops with:

```bash
.venv/bin/python scripts/evaluate_development_v2.py
```

The command refuses to overwrite an existing capture at
`test-artifacts/development/frozen-v2-comparison/`. Preserve or move that local
directory before a repeat run. Crop judgments are reused only when each newly
generated crop hash and its ground-truth visibility match the tracked audit.
See `docs/DEVELOPMENT_V2_COMPARISON.md` for metric denominators and exclusions.
