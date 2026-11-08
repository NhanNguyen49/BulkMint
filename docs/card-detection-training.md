# Card Detection YOLO Training Scaffold

BulkMint can run a YOLO card detector behind the existing `/detect-cards`
interface, but production remains on the OpenCV detector by default until a
trained model is evaluated.

Do not use generic COCO weights as a card detector. COCO does not contain a
trading-card class. Train and validate a project-specific model first.

## Runtime configuration

```bash
CARD_DETECTOR_BACKEND=opencv  # default, production-safe
CARD_DETECTOR_BACKEND=yolo    # require model path and fail if unavailable
CARD_DETECTOR_BACKEND=auto    # use YOLO if configured, otherwise OpenCV

CARD_DETECTION_MODEL_PATH=/absolute/path/to/best.pt
```

Install the optional YOLO dependency only in environments that need training or
YOLO inference:

```bash
cd backend
uv sync --extra yolo
```

Ultralytics materially increases package size and may increase Railway image
size and cold-start time. Do not enable YOLO in production until this is
measured and accepted.

## Dataset layout

Recommended local-only path:

```text
datasets/card-detection/
  images/
    train/
    val/
    test/
  labels/
    train/
    val/
    test/
  card-detection.yaml
```

`datasets/card-detection/` is intentionally gitignored. Store datasets and
trained weights outside Git or in a dedicated artifact store.

## YOLO dataset YAML example

```yaml
path: /absolute/path/to/datasets/card-detection
train: images/train
val: images/val
test: images/test

names:
  0: card
```

## Annotation format

Each image has a matching `.txt` file in `labels/...` using YOLO normalized
bounding boxes:

```text
class_id x_center y_center width height
```

Example:

```text
0 0.5123 0.4810 0.2134 0.3367
```

All coordinates are normalized from `0.0` to `1.0`.

## Labeling rules

- Label the full visible card rectangle when most of the card is visible.
- For partial cards, label only if enough of the visible card is useful for
  downstream cropping; otherwise skip.
- For overlaps, label each visible card separately if the visible region is
  clear enough.
- For sleeves, label the card/sleeve boundary that best matches the crop users
  expect to analyze.
- For glare, still label if the card boundary is visible.
- For landscape cards, label the visible landscape rectangle normally.
- For multiple TCGs, use the same `card` class. Game identification remains a
  downstream AI-analysis task.
- For stacked cards, label each distinct top card; do not label hidden cards.

## Training

```bash
cd backend
uv run python scripts/card_detection_yolo.py train \
  --data ../datasets/card-detection/card-detection.yaml \
  --model yolo11n.pt \
  --epochs 100 \
  --imgsz 1024 \
  --project ../models/card-detection
```

This command may download base YOLO weights for training. Runtime inference
must use `CARD_DETECTION_MODEL_PATH`; the BulkMint backend does not silently
download weights.

## Validation

```bash
cd backend
uv run python scripts/card_detection_yolo.py validate \
  --model ../models/card-detection/train/weights/best.pt \
  --data ../datasets/card-detection/card-detection.yaml \
  --imgsz 1024
```

Track at minimum:

- precision
- recall
- mAP50
- mAP50-95
- performance by layout: single card, 3×3 grids, glare, sleeves, landscape,
  partial cards, and stacked cards

## Local inference smoke test

```bash
cd backend
uv run python scripts/card_detection_yolo.py infer \
  --model ../models/card-detection/train/weights/best.pt \
  --source ../datasets/card-detection/images/test/example.jpg \
  --imgsz 1024
```

## Export

```bash
cd backend
uv run python scripts/card_detection_yolo.py export \
  --model ../models/card-detection/train/weights/best.pt \
  --format onnx
```

Only deploy a model after validating it against real BulkMint QA images. Do not
claim production detection accuracy until the evaluation set and metrics are
versioned.
