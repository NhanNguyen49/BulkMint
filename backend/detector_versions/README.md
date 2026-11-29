# Pinned detector implementations for independent comparison

These two detector packages preserve the pre-holdout algorithms:

- `final_v2/card_detector.py`: crop-refined-final-v2.
- `joint_candidate/card_detector.py` and `joint_candidate/joint_quad_refinement.py`: the conservative joint quadrilateral candidate.

`original_sources/` contains byte-identical copies of each checkpoint's detector source. The runnable copies change only imports so both use the pinned classes in `common/`. `manifest.json` records SHA-256 hashes of all copies, `backend/pyproject.toml`, and `backend/uv.lock`, plus the runtime observed when the versions were prepared. The holdout comparator verifies these hashes before invoking either detector and records the actual runtime in its capture.

Both versions are independently importable:

```python
from detector_versions.final_v2.card_detector import OpenCVCardDetector as FinalV2
from detector_versions.joint_candidate.card_detector import OpenCVCardDetector as JointCandidate
```

Use `scripts/compare_holdout_detectors.py` for the holdout, since it verifies the human annotation freeze and applies identical matching and timing to both versions. The mutable `backend/card_detector.py` is not used in that comparison. The versioned source was exercised against the 9-card and 10-card regression fixtures and returned 9/9 and 10/10 for both implementations.
