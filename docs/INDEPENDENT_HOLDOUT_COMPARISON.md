# Independent holdout detector comparison — 2026-11-29

## Frozen inputs and method

The independent holdout contains ten photographs and 57 manually labeled cards, including one zero-card negative scene. Its manifest is `backend/tests/card_detection_dataset/holdout/frozen_v1/manifest.json` (SHA-256 `5188defeadb959ce7eac734a8ea2a499c57791c66695a75b7f3379899fe8f4f9`). The preserved detector source manifest is `backend/detector_versions/manifest.json` (SHA-256 `005d316e88fd1eef8d05b4093c91832381f4c51632fb3819952ed08450958e25`). Both source checkpoints and all ten versioned source files passed hash verification before capture. The recorded Python/OpenCV/NumPy/Pillow/Pydantic runtime versions matched this run.

`backend/scripts/compare_holdout_detectors.py capture` alternated detector order by image, used one-to-one box matching at IoU ≥ 0.5, and saved 51 native crop byte streams per detector plus original-resolution overlays. It did not tune either detector. Polygon and corner scores use 45 matched labels with four verified physical corners, out of 52 polygon-eligible ground-truth cards. The five incomplete labels with hidden or clipped corners remain detection labels but are excluded from polygon scoring; two other eligible cards were missed.

## Results

| Metric | Final-v2 | Joint quadrilateral candidate |
|---|---:|---:|
| True positives / false positives / false negatives | 48 / 3 / 9 | 48 / 3 / 9 |
| Precision | 94.12% | 94.12% |
| Recall | 84.21% | 84.21% |
| F1 | 88.89% | 88.89% |
| Fully visible recall | 44/50 (88.00%) | 44/50 (88.00%) |
| Mean matched box IoU, 48 pairs | 90.66% | 90.66% |
| Mean raw polygon IoU, 45 pairs | 90.14% | 90.14% |
| Mean selected-crop polygon IoU, 45 pairs | 93.58% | 93.58% |
| Raw corner error, mean / median | 14.94 / 15.91 px | 14.94 / 15.91 px |
| Selected-crop corner error, mean / median | 10.79 / 9.80 px | 10.79 / 9.80 px |
| Mean selected-crop corner error / GT box diagonal | 1.77% | 1.77% |
| Incomplete cards flagged, all seven GT cards | 2/7 | 2/7 |
| Negative-scene false positives | 1 | 1 |
| Median detector latency | 53.27 ms | 123.58 ms |
| P95 detector latency | 72.87 ms | 182.53 ms |

The incomplete-card denominator includes three missed cards. Among the four matched incomplete cards, the two frame-clipped cards were flagged; X. Drake and BB in photo 08 were detected without a repositioning flag. The negative-scene false positive was marked `requires_review=true` and `listing_ready=false`, but it remains a detection false positive. Latency measures the detector call including crop encoding and excludes image file I/O and review rendering. P95 is estimated from only ten images.

| Photo | Expected | Detected | TP | FP | FN | Main observed issue |
|---|---:|---:|---:|---:|---:|---|
| 01 | 4 | 4 | 4 | 0 | 0 | None at box-match level |
| 02 | 9 | 9 | 9 | 0 | 0 | Crop quality unscored |
| 03 | 10 | 8 | 7 | 1 | 3 | Basil Hawkins, Charlotte Smoothie, and Mushshuru missed; internal Mushshuru region detected |
| 04 | 5 | 5 | 5 | 0 | 0 | Crop quality unscored |
| 05 | 6 | 4 | 3 | 1 | 3 | Milky, Guernica, and Kalgara missed; keyboard region detected |
| 06 | 6 | 6 | 6 | 0 | 0 | Crop quality unscored |
| 07 | 6 | 6 | 6 | 0 | 0 | Crop quality unscored |
| 08 | 7 | 4 | 4 | 0 | 3 | Drum Kingdom, Namule, and Charlotte Angel missed amid overlap |
| 09 | 4 | 4 | 4 | 0 | 0 | Two clipped cards correctly flagged |
| 10 | 0 | 1 | 0 | 1 | 0 | Negative-scene background region detected; flagged for review |

## Crop review and decision

No human usable-crop verdict has been entered. All 44 matched fully visible crops per detector remain **unscored**, and six fully visible cards were missed. Do not report a confirmed usable-crop percentage from box or polygon IoU. The capture's review files are `backend/test-artifacts/holdout-comparison-v1/review-final_v2.json` and `review-joint_candidate.json`; each includes boundary, four corners, purity, upright orientation, perspective, name/number, contamination, and usable-crop fields. The consolidated `side-by-side-review.html` links original photographs, both overlays, all 48 matched native crop pairs, three false-positive pairs, and misses. All 51 paired crop byte streams are identical between implementations; the joint candidate accepted **zero** refinements on this holdout.

**Provisional default: final-v2.** Detection, corner geometry, incomplete-card flags, and crop bytes are identical, while final-v2 is about 2.3 times faster at the median and is simpler. This recommendation is provisional on human crop scoring. Neither implementation meets the target for fully visible recall, negative-scene precision, or incomplete-card safety. Do not tune on this independent holdout; any subsequent algorithm work requires a new development split and fresh holdout validation.

Run the read-only report verification with `backend/.venv/bin/python backend/scripts/compare_holdout_detectors.py report`. Open `backend/test-artifacts/holdout-comparison-v1/side-by-side-review.html` to review native crop pairs. The original 9-card and 10-card detector fixtures were not modified.
