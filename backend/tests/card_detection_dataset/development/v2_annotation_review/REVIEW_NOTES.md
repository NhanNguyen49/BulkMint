# Development benchmark v2: annotation review

This is a **draft development benchmark**, not an independent holdout. The 14 photographs are byte-identical to development/frozen_v1. The 77 user-drawn card annotations and all manually placed corner coordinates are preserved byte for byte in [source_backup](source_backup/) with hashes in [source_backup_manifest.json](source_backup_manifest.json). The original `holdout/annotations/` files remain untouched. `development/frozen_v1/` is unchanged. `development/frozen_v2/` does not exist yet.

## Review these proposals

Open the [annotation previews](previews/index.html) and [metadata correspondence report](metadata_proposals.json). Yellow boxes show frozen_v1, magenta boxes show the new manual rectangles, green boxes show polygon minimum/maximum bounds, and cyan points/lines show the **unchanged** manually placed corners. Proposals are in [proposed_annotations](proposed_annotations/); do not treat their metadata as approved ground truth yet.

Matching used the identical image SHA-256 and one-to-one box IoU, not card list position. All 77 matches were unique, with best IoU at least 0.734 and a clear gap to the next candidate. Card order changed in photo 04 (new cards 3/4 match frozen_v1 cards 4/3) and photo 06 (new cards 1/5 match frozen_v1 cards 5/1). Visibility from frozen_v1 filled previously empty fields only. Existing conflicting visibility values were kept for review.

| Photograph and new card | Current label | frozen_v1 match | Review question |
| --- | --- | --- | --- |
| Photo 02, card 1 | `fully_visible` | `frame_clipped` | The card touches the top image boundary. Confirm whether the physical border is clipped. |
| Photo 02, card 4 | `fully_visible` | `frame_clipped` | The card touches the bottom image boundary. Confirm whether the physical border is clipped. |
| Photo 04, card 4 | `overlapping` | `fully_visible` | The card appears separate from its neighbors. Confirm visibility and repositioning. |
| Photo 01, card 2 | frozen_v1 proposes `frame_clipped` | `frame_clipped` | One corner is explicitly absent; verify its `corner_note` and reposition reason. |

The proposed image tags come from descriptive filenames and require review. The proposal sets `overlapping=true` on all cards in the photo 06 overlap scene; a fully visible card may still be in an overlapping arrangement. Confirm the per-card arrangement flags, especially in photo 06.

## Geometry and orientation

There are 76 complete, distinct, convex, geometrically clockwise quadrilaterals and one incomplete quad. The physical points have **not** been reordered. Clockwise geometry describes the polygon perimeter; it does not identify which point is the card's semantic top-left when artwork is upright. The proposal records `corner_order_convention: "clockwise_cyclic"` and leaves `semantic_top_left_index: null` for human confirmation. Polygon IoU and cyclically aligned corner error can use the ring without changing the clicked start point. Upright orientation must be judged separately.

The proposal computes `polygon_bbox_proposal` for each valid complete quad. For 71 fully visible cards without a metadata conflict, `x`, `y`, `width`, and `height` are set to that proposed bound; the original rectangle is preserved as `historical_box`. Conflicted or incomplete cards retain their original rectangle pending review. Four retained rectangles do not enclose every visible corner under the strict validator: photo 01 card 2, photo 02 card 4, photo 04 card 4, and photo 06 card 4. Review their proposed polygon bounds before freezing; do not move physical corners merely to fit an older rectangle.

## Approval gate

Confirm the three visibility conflicts, the photo 01 missing-corner explanation, overlap and repositioning proposals, filename-derived tags, card-native orientation where needed, and the four retained-box containment issues. After review, a separate freeze step can validate every accepted annotation and create `development/frozen_v2/` with image/annotation hashes. Only then should both preserved detector candidates be evaluated on these **development** photographs. Their v2 metrics must be labeled development-set performance and cannot be directly compared with frozen_v1 metrics without accounting for changed boxes and corner ground truth. Fresh photographs and new annotations remain necessary for an independent holdout.
