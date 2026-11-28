# Card detection dataset

Keep real photographs in one of these splits:

- `development/images/`: images used while changing the detector.
- `regression/images/`: verified cases that must keep passing.
- `holdout/images/`: final evaluation images. Do not inspect or tune against these.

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
cover the complete physical card, including its outer edge; do not label partial
cards that cannot produce a usable crop.
