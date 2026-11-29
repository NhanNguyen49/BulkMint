import base64
from dataclasses import dataclass, replace
from io import BytesIO
from typing import Any, cast

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from detector_versions.common.card_detection_models import (
    CardDetection,
    CardDetectionDebug,
    CardDetectionDebugCounts,
    CardDetectionDebugStages,
    CardDetectionDiagnostic,
    CardDetectionResponse,
)
from detector_versions.common.image_validation import ValidatedImage
from detector_versions.joint_candidate.joint_quad_refinement import optimize, ordered_corners

BOUNDARY_MARGIN_RATIO = 0.01
MAX_BOUNDARY_SPAN_RATIO = 0.92
DEBUG_JPEG_QUALITY = 88
MAX_DEBUG_PREVIEW_DIMENSION = 1600
MIN_RECTANGULARITY = 0.42
ADAPTIVE_THRESHOLD_BLOCK_SIZE = 41
ADAPTIVE_THRESHOLD_C = 7
MAX_DEBUG_DIAGNOSTICS = 300
GRID_RECOVERY_MIN_CANDIDATES = 6
GRID_RECOVERY_MAX_CELLS = 12
GRID_RECOVERY_CLUSTER_TOLERANCE = 0.35
TILED_RECOVERY_SIZE_TOLERANCE = 0.25
TILED_RECOVERY_ALIGNMENT_TOLERANCE = 0.30
TILED_RECOVERY_MIN_IMAGE_COVERAGE = 0.65
TILED_RECOVERY_MIN_EDGE_DENSITY = 0.03
MIN_CANDIDATE_LUMA_STD = 24.0
PERSPECTIVE_BORDER_MARGIN = 0.04


class CardDetectionError(RuntimeError):
    """Raised when an already-validated image cannot be processed for detection."""


@dataclass(frozen=True)
class CardDetectionSettings:
    min_card_area_ratio: float = 0.015
    portrait_aspect_ratio_range: tuple[float, float] = (0.55, 0.85)
    landscape_aspect_ratio_range: tuple[float, float] = (1.15, 1.85)
    max_detection_count: int = 20
    overlap_iou_threshold: float = 0.35
    crop_padding_ratio: float = 0.04
    crop_jpeg_quality: int = 88
    max_crop_dimension: int = 768


@dataclass(frozen=True)
class CandidateDiagnostic:
    candidate_id: int
    source: str
    status: str
    reason: str
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None
    area: float | None = None
    aspect_ratio: float | None = None
    rectangularity: float | None = None
    confidence: float | None = None
    polygon_points: int | None = None


@dataclass
class DetectionDebugCapture:
    diagnostics: list[CandidateDiagnostic]
    contours_found: int = 0
    plausible_candidates: int = 0
    accepted_candidates: int = 0
    suppressed_candidates: int = 0
    next_candidate_id: int = 0

    def allocate_candidate_id(self) -> int:
        candidate_id = self.next_candidate_id
        self.next_candidate_id += 1
        return candidate_id


@dataclass(frozen=True)
class DetectionPass:
    source: str
    mask: Any
    allow_min_area_rect: bool
    debug_stage: str


@dataclass(frozen=True)
class DetectionCandidate:
    x: int
    y: int
    width: int
    height: int
    confidence: float
    area: float
    candidate_id: int = -1
    source: str = "unknown"
    rectangularity: float = 0.0
    aspect_ratio: float = 0.0
    corners: tuple[tuple[float, float], ...] | None = None


@dataclass(frozen=True)
class CandidateShape:
    x: int
    y: int
    width: int
    height: int
    shape_area: float
    polygon_points: int
    used_fallback: bool
    corners: tuple[tuple[float, float], ...]


class OpenCVCardDetector:
    def __init__(
        self,
        settings: CardDetectionSettings = CardDetectionSettings(),
    ) -> None:
        self.settings = settings

    def detect(self, image: ValidatedImage, *, debug: bool = False) -> CardDetectionResponse:
        pil_image = self._decode_image(image.content)
        rgb_image = np.array(pil_image)
        image_height, image_width = rgb_image.shape[:2]

        debug_capture = DetectionDebugCapture(diagnostics=[]) if debug else None
        candidates = self._detect_candidates(rgb_image, debug_capture)
        gray_image = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2GRAY)
        bounded_candidates: list[DetectionCandidate] = []
        for candidate in candidates:
            bounded_candidate = _clip_candidate_to_image(
                candidate,
                image_width=image_width,
                image_height=image_height,
            )
            if bounded_candidate is None:
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate.candidate_id,
                        source=candidate.source,
                        status="rejected",
                        reason="outside image after clipping",
                        x=candidate.x,
                        y=candidate.y,
                        width=candidate.width,
                        height=candidate.height,
                        area=candidate.area,
                        aspect_ratio=candidate.aspect_ratio,
                        rectangularity=candidate.rectangularity,
                        confidence=candidate.confidence,
                    ),
                )
                continue
            if not _has_independent_visual_evidence(gray_image, bounded_candidate):
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate.candidate_id,
                        source=candidate.source,
                        status="rejected",
                        reason="insufficient visual content",
                        x=candidate.x,
                        y=candidate.y,
                        width=candidate.width,
                        height=candidate.height,
                    ),
                )
                continue
            bounded_candidates.append(bounded_candidate)
        if debug_capture is not None:
            debug_capture.accepted_candidates = len(bounded_candidates)
        reposition_reasons = _reposition_reasons(
            bounded_candidates, image_width=image_width, image_height=image_height
        )
        batch_warnings = []
        if any(reason is not None and "overlap" in reason for reason in reposition_reasons):
            batch_warnings.append(
                "Overlapping card outlines detected; hidden cards may be missed. "
                "Separate the cards and retake the photo."
            )
        if any(reason is not None and "image frame" in reason for reason in reposition_reasons):
            batch_warnings.append(
                "A card may extend beyond the image frame. Reposition it to show all borders."
            )
        edges = cv2.Canny(gray_image, 40, 120)
        original_quads = (
            [
                ordered_corners(cast(tuple[tuple[float, float], ...], candidate.corners))
                for candidate in bounded_candidates
            ]
            if all(candidate.corners is not None for candidate in bounded_candidates)
            else []
        )
        detections = []
        for index, candidate in enumerate(bounded_candidates):
            crop_candidate = candidate
            if original_quads:
                refined_quad, refinement = optimize(
                    gray_image, edges, original_quads[index], index, original_quads, "joint-2"
                )
                if refinement["accepted"]:
                    crop_candidate = replace(
                        candidate,
                        source="border_refined_recovery",
                        corners=tuple((float(point[0]), float(point[1])) for point in refined_quad),
                    )
            detections.append(
                CardDetection(
                    index=index,
                    x=candidate.x,
                    y=candidate.y,
                    width=candidate.width,
                    height=candidate.height,
                    confidence=candidate.confidence,
                    crop_image=render_crop_preview(pil_image, crop_candidate, self.settings),
                    needs_reposition=reposition_reasons[index] is not None,
                    reposition_reason=reposition_reasons[index],
                    # Boundary quality is not certified automatically, even
                    # when the joint proposal wins its geometric comparison.
                    requires_review=True,
                )
            )

        return CardDetectionResponse(
            image_width=image_width,
            image_height=image_height,
            count=len(detections),
            detections=detections,
            debug_image=render_debug_preview(pil_image, detections),
            batch_warnings=batch_warnings,
            debug=(
                _build_debug_payload(rgb_image, bounded_candidates, debug_capture)
                if debug
                else None
            ),
        )

    @staticmethod
    def _decode_image(content: bytes) -> Image.Image:
        try:
            with Image.open(BytesIO(content)) as image:
                return image.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError) as error:
            raise CardDetectionError("Validated image could not be decoded") from error

    def _detect_candidates(
        self,
        rgb_image: Any,
        debug_capture: DetectionDebugCapture | None = None,
    ) -> list[DetectionCandidate]:
        image_height, image_width = rgb_image.shape[:2]

        gray = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        pass_masks = _build_detection_passes(blurred)

        candidates: list[DetectionCandidate] = []
        for detection_pass in pass_masks:
            contours = _find_contours(detection_pass.mask)
            candidates.extend(
                self._candidates_from_contours(
                    contours=contours,
                    image_width=image_width,
                    image_height=image_height,
                    source=detection_pass.source,
                    allow_min_area_rect=detection_pass.allow_min_area_rect,
                    debug_capture=debug_capture,
                )
            )

        selected = self._suppress_and_sort(candidates, self.settings, debug_capture)
        tiled_recovered = _recover_tiled_layout_candidates(
            selected,
            image_width=image_width,
            image_height=image_height,
            gray_image=gray,
            settings=self.settings,
        )
        tiled_recovered = _refine_recovered_borders(
            tiled_recovered, pass_masks, image_width=image_width, image_height=image_height
        )
        if tiled_recovered:
            retained: list[DetectionCandidate] = []
            for candidate in selected:
                if _candidate_spans_multiple_cells(candidate, tiled_recovered):
                    if debug_capture is not None:
                        debug_capture.suppressed_candidates += 1
                    _record_lifecycle_diagnostic(
                        debug_capture,
                        CandidateDiagnostic(
                            candidate_id=candidate.candidate_id,
                            source=candidate.source,
                            status="rejected",
                            reason="merged multi-card candidate",
                            x=candidate.x,
                            y=candidate.y,
                            width=candidate.width,
                            height=candidate.height,
                            area=candidate.area,
                            aspect_ratio=candidate.aspect_ratio,
                            rectangularity=candidate.rectangularity,
                            confidence=candidate.confidence,
                        ),
                    )
                    continue
                retained.append(candidate)
            selected = retained
            selected = self._suppress_and_sort(
                selected + tiled_recovered,
                self.settings,
                debug_capture,
            )
        recovered = _recover_regular_grid_candidates(
            selected,
            image_width=image_width,
            image_height=image_height,
            settings=self.settings,
        )
        if not recovered:
            return selected

        recovery_candidates: list[DetectionCandidate] = []
        for candidate in selected:
            if _looks_like_boundary_partial(
                candidate,
                recovered,
                image_width=image_width,
                image_height=image_height,
            ):
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate.candidate_id,
                        source=candidate.source,
                        status="rejected",
                        reason="partial boundary candidate",
                        x=candidate.x,
                        y=candidate.y,
                        width=candidate.width,
                        height=candidate.height,
                        area=candidate.area,
                        aspect_ratio=candidate.aspect_ratio,
                        rectangularity=candidate.rectangularity,
                        confidence=candidate.confidence,
                    ),
                )
                continue
            recovery_candidates.append(candidate)

        return self._suppress_and_sort(
            recovery_candidates + recovered,
            self.settings,
            debug_capture,
        )

    def _candidates_from_contours(
        self,
        *,
        contours: list[Any],
        image_width: int,
        image_height: int,
        source: str,
        allow_min_area_rect: bool,
        debug_capture: DetectionDebugCapture | None,
    ) -> list[DetectionCandidate]:
        image_area = image_width * image_height
        minimum_area = image_area * self.settings.min_card_area_ratio
        margin = int(min(image_width, image_height) * BOUNDARY_MARGIN_RATIO)
        candidates: list[DetectionCandidate] = []
        if debug_capture is not None:
            debug_capture.contours_found += len(contours)

        for contour in contours:
            contour_area = float(cv2.contourArea(contour))
            if contour_area < minimum_area:
                continue

            candidate_id = _allocate_debug_candidate_id(debug_capture)
            if debug_capture is not None:
                debug_capture.plausible_candidates += 1

            perimeter = cv2.arcLength(contour, True)
            if perimeter <= 0:
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=source,
                        status="rejected",
                        reason="area too small",
                        area=contour_area,
                    ),
                )
                continue

            (
                candidate_shape,
                shape_rejection_reason,
                polygon_points,
            ) = self._candidate_shape_from_contour(
                contour=contour,
                perimeter=perimeter,
                allow_min_area_rect=allow_min_area_rect,
            )
            if candidate_shape is None:
                contour_x, contour_y, contour_width, contour_height = cv2.boundingRect(contour)
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=source,
                        status="rejected",
                        reason=shape_rejection_reason,
                        x=contour_x,
                        y=contour_y,
                        width=contour_width,
                        height=contour_height,
                        area=contour_area,
                        polygon_points=polygon_points,
                    ),
                )
                continue

            x = candidate_shape.x
            y = candidate_shape.y
            width = candidate_shape.width
            height = candidate_shape.height
            if width <= 0 or height <= 0:
                continue
            boundary_rejection_reason = _boundary_rejection_reason(
                x=x,
                y=y,
                width=width,
                height=height,
                image_width=image_width,
                image_height=image_height,
                margin=margin,
            )
            if boundary_rejection_reason is not None:
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=_candidate_source(source, candidate_shape.used_fallback),
                        status="rejected",
                        reason=boundary_rejection_reason,
                        x=x,
                        y=y,
                        width=width,
                        height=height,
                        area=contour_area,
                        polygon_points=candidate_shape.polygon_points,
                    ),
                )
                continue

            box_area = width * height
            if box_area < minimum_area:
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=_candidate_source(source, candidate_shape.used_fallback),
                        status="rejected",
                        reason="area too small",
                        x=x,
                        y=y,
                        width=width,
                        height=height,
                        area=float(box_area),
                        polygon_points=candidate_shape.polygon_points,
                    ),
                )
                continue

            aspect_ratio = width / height
            geometry_aspect = _short_to_long_side_ratio(candidate_shape.corners)
            if not self._aspect_ratio_allowed(geometry_aspect):
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=_candidate_source(source, candidate_shape.used_fallback),
                        status="rejected",
                        reason="aspect ratio rejected",
                        x=x,
                        y=y,
                        width=width,
                        height=height,
                        area=contour_area,
                        aspect_ratio=geometry_aspect,
                        polygon_points=candidate_shape.polygon_points,
                    ),
                )
                continue

            rectangularity = (
                min(1.0, contour_area / candidate_shape.shape_area)
                if candidate_shape.shape_area > 0
                else 0.0
            )
            if rectangularity < MIN_RECTANGULARITY:
                confidence = _calculate_confidence(
                    aspect_ratio=geometry_aspect,
                    rectangularity=rectangularity,
                    perimeter=perimeter,
                    width=width,
                    height=height,
                    settings=self.settings,
                    used_min_area_rect_fallback=candidate_shape.used_fallback,
                )
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate_id,
                        source=_candidate_source(source, candidate_shape.used_fallback),
                        status="rejected",
                        reason="rectangularity too low",
                        x=x,
                        y=y,
                        width=width,
                        height=height,
                        area=contour_area,
                        aspect_ratio=aspect_ratio,
                        rectangularity=rectangularity,
                        confidence=confidence,
                        polygon_points=candidate_shape.polygon_points,
                    ),
                )
                continue

            confidence = _calculate_confidence(
                aspect_ratio=geometry_aspect,
                rectangularity=rectangularity,
                perimeter=perimeter,
                width=width,
                height=height,
                settings=self.settings,
                used_min_area_rect_fallback=candidate_shape.used_fallback,
            )
            candidates.append(
                DetectionCandidate(
                    x=x,
                    y=y,
                    width=width,
                    height=height,
                    confidence=confidence,
                    area=contour_area,
                    candidate_id=candidate_id,
                    source=_candidate_source(source, candidate_shape.used_fallback),
                    rectangularity=rectangularity,
                    aspect_ratio=aspect_ratio,
                    corners=candidate_shape.corners,
                )
            )

        return candidates

    def _candidate_shape_from_contour(
        self,
        *,
        contour: Any,
        perimeter: float,
        allow_min_area_rect: bool,
    ) -> tuple[CandidateShape | None, str, int | None]:
        polygon = _best_quadrilateral(contour, perimeter)
        if polygon is not None:
            if cv2.isContourConvex(polygon):
                x, y, width, height = cv2.boundingRect(polygon)
                return (
                    CandidateShape(
                        x=x,
                        y=y,
                        width=width,
                        height=height,
                        shape_area=float(cv2.contourArea(polygon)),
                        polygon_points=len(polygon),
                        used_fallback=False,
                        corners=tuple(
                            (float(point[0][0]), float(point[0][1])) for point in polygon
                        ),
                    ),
                    "",
                    len(polygon),
                )

            if not allow_min_area_rect:
                return None, "contour not convex", len(polygon)

        approx = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if not allow_min_area_rect:
            return None, "polygon not four-sided", len(approx)

        rect = cv2.minAreaRect(contour)
        (_center_x, _center_y), (rect_width, rect_height), _angle = rect
        if rect_width <= 0 or rect_height <= 0:
            return None, "polygon not four-sided", len(approx)

        box = cv2.boxPoints(rect)
        box = box.astype(np.int32)
        box_points = cast(list[list[float]], box.tolist())
        x, y, width, height = cv2.boundingRect(box)
        return (
            CandidateShape(
                x=x,
                y=y,
                width=width,
                height=height,
                shape_area=float(rect_width * rect_height),
                polygon_points=len(approx),
                used_fallback=True,
                corners=tuple((float(point[0]), float(point[1])) for point in box_points),
            ),
            "",
            len(approx),
        )

    def _aspect_ratio_allowed(self, aspect_ratio: float) -> bool:
        return (
            self.settings.portrait_aspect_ratio_range[0]
            <= aspect_ratio
            <= self.settings.portrait_aspect_ratio_range[1]
        ) or (
            self.settings.landscape_aspect_ratio_range[0]
            <= aspect_ratio
            <= self.settings.landscape_aspect_ratio_range[1]
        )

    @staticmethod
    def _suppress_and_sort(
        candidates: list[DetectionCandidate],
        settings: CardDetectionSettings = CardDetectionSettings(),
        debug_capture: DetectionDebugCapture | None = None,
    ) -> list[DetectionCandidate]:
        selected: list[DetectionCandidate] = []
        sorted_candidates = sorted(
            candidates,
            key=lambda item: (item.confidence, item.area),
            reverse=True,
        )
        for candidate_index, candidate in enumerate(sorted_candidates):
            duplicate = next(
                (
                    existing
                    for existing in selected
                    if _is_duplicate(candidate, existing, settings.overlap_iou_threshold)
                ),
                None,
            )
            if duplicate is not None:
                if debug_capture is not None:
                    debug_capture.suppressed_candidates += 1
                _record_lifecycle_diagnostic(
                    debug_capture,
                    CandidateDiagnostic(
                        candidate_id=candidate.candidate_id,
                        source=candidate.source,
                        status="rejected",
                        reason="replaced_by_better_candidate",
                        x=candidate.x,
                        y=candidate.y,
                        width=candidate.width,
                        height=candidate.height,
                        area=candidate.area,
                        aspect_ratio=candidate.aspect_ratio,
                        rectangularity=candidate.rectangularity,
                        confidence=candidate.confidence,
                    ),
                )
                continue

            selected.append(candidate)
            _record_lifecycle_diagnostic(
                debug_capture,
                CandidateDiagnostic(
                    candidate_id=candidate.candidate_id,
                    source=candidate.source,
                    status="accepted",
                    reason="accepted",
                    x=candidate.x,
                    y=candidate.y,
                    width=candidate.width,
                    height=candidate.height,
                    area=candidate.area,
                    aspect_ratio=candidate.aspect_ratio,
                    rectangularity=candidate.rectangularity,
                    confidence=candidate.confidence,
                ),
            )
            if len(selected) >= settings.max_detection_count:
                for rejected in sorted_candidates[candidate_index + 1 :]:
                    if debug_capture is not None:
                        debug_capture.suppressed_candidates += 1
                    _record_lifecycle_diagnostic(
                        debug_capture,
                        CandidateDiagnostic(
                            candidate_id=rejected.candidate_id,
                            source=rejected.source,
                            status="rejected",
                            reason="maximum count",
                            x=rejected.x,
                            y=rejected.y,
                            width=rejected.width,
                            height=rejected.height,
                            area=rejected.area,
                            aspect_ratio=rejected.aspect_ratio,
                            rectangularity=rejected.rectangularity,
                            confidence=rejected.confidence,
                        ),
                    )
                break

        if debug_capture is not None:
            debug_capture.accepted_candidates = len(selected)
        return sorted(selected, key=lambda item: (item.y, item.x))


def _build_detection_passes(blurred_gray: Any) -> list[DetectionPass]:
    edges = cv2.Canny(blurred_gray, 50, 150)
    edge_dilated = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)

    adaptive = cv2.adaptiveThreshold(
        blurred_gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        ADAPTIVE_THRESHOLD_BLOCK_SIZE,
        ADAPTIVE_THRESHOLD_C,
    )
    adaptive_closed = cv2.morphologyEx(
        adaptive,
        cv2.MORPH_CLOSE,
        np.ones((5, 5), np.uint8),
        iterations=1,
    )

    morph_closed = cv2.morphologyEx(
        edges,
        cv2.MORPH_CLOSE,
        np.ones((11, 11), np.uint8),
        iterations=2,
    )
    morph_dilated = cv2.dilate(morph_closed, np.ones((3, 3), np.uint8), iterations=1)

    return [
        DetectionPass("edge_contour", edge_dilated, True, "edge_map"),
        DetectionPass("adaptive_threshold", adaptive_closed, True, "adaptive_threshold"),
        DetectionPass("morphological_close", morph_dilated, True, "morphology_result"),
    ]


def _build_debug_payload(
    rgb_image: Any,
    accepted_candidates: list[DetectionCandidate],
    debug_capture: DetectionDebugCapture | None,
) -> CardDetectionDebug:
    gray = cv2.cvtColor(rgb_image, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    detection_passes = _build_detection_passes(blurred)
    stage_images = {
        detection_pass.debug_stage: detection_pass.mask for detection_pass in detection_passes
    }
    if debug_capture is None:
        debug_capture = DetectionDebugCapture(diagnostics=[])
    safe_diagnostics = list(debug_capture.diagnostics)[:MAX_DEBUG_DIAGNOSTICS]

    return CardDetectionDebug(
        counts=CardDetectionDebugCounts(
            contours_found=debug_capture.contours_found,
            plausible_candidates=debug_capture.plausible_candidates,
            accepted_candidates=debug_capture.accepted_candidates,
            suppressed_candidates=debug_capture.suppressed_candidates,
        ),
        stages=CardDetectionDebugStages(
            edge_map=_mask_to_data_uri(stage_images["edge_map"]),
            adaptive_threshold=_mask_to_data_uri(stage_images["adaptive_threshold"]),
            morphology_result=_mask_to_data_uri(stage_images["morphology_result"]),
            accepted_contours=_render_candidate_overlay(
                rgb_image,
                accepted_candidates,
                color=(34, 197, 94),
            ),
            rejected_contours=_render_rejection_overlay(rgb_image, safe_diagnostics),
        ),
        diagnostics=[
            CardDetectionDiagnostic(
                candidate_id=diagnostic.candidate_id,
                source=diagnostic.source,
                status=diagnostic.status,
                reason=diagnostic.reason,
                x=diagnostic.x,
                y=diagnostic.y,
                width=diagnostic.width,
                height=diagnostic.height,
                area=diagnostic.area,
                aspect_ratio=diagnostic.aspect_ratio,
                rectangularity=diagnostic.rectangularity,
                confidence=diagnostic.confidence,
                polygon_points=diagnostic.polygon_points,
            )
            for diagnostic in safe_diagnostics
        ],
    )


def _mask_to_data_uri(mask: Any) -> str:
    image = Image.fromarray(mask).convert("RGB")
    return _pil_to_jpeg_data_uri(image, quality=DEBUG_JPEG_QUALITY)


def _render_candidate_overlay(
    rgb_image: Any,
    candidates: list[DetectionCandidate],
    *,
    color: tuple[int, int, int],
) -> str:
    preview = Image.fromarray(rgb_image).convert("RGB")
    draw = ImageDraw.Draw(preview)
    font = ImageFont.load_default()
    for candidate in candidates:
        x1 = candidate.x
        y1 = candidate.y
        x2 = candidate.x + candidate.width
        y2 = candidate.y + candidate.height
        draw.rectangle((x1, y1, x2, y2), outline=color, width=5)
        label = str(candidate.candidate_id if candidate.candidate_id >= 0 else "?")
        draw.text((x1 + 6, y1 + 6), label, fill=color, font=font)
    return _pil_to_jpeg_data_uri(preview, quality=DEBUG_JPEG_QUALITY)


def _render_rejection_overlay(
    rgb_image: Any,
    diagnostics: list[CandidateDiagnostic],
) -> str:
    preview = Image.fromarray(rgb_image).convert("RGB")
    draw = ImageDraw.Draw(preview)
    font = ImageFont.load_default()
    for diagnostic in diagnostics:
        if diagnostic.status != "rejected":
            continue
        if (
            diagnostic.x is None
            or diagnostic.y is None
            or diagnostic.width is None
            or diagnostic.height is None
        ):
            continue
        x1 = diagnostic.x
        y1 = diagnostic.y
        x2 = diagnostic.x + diagnostic.width
        y2 = diagnostic.y + diagnostic.height
        draw.rectangle((x1, y1, x2, y2), outline=(239, 68, 68), width=3)
        draw.text(
            (x1 + 4, y1 + 4),
            f"{diagnostic.candidate_id}:{_short_rejection_reason(diagnostic.reason)}",
            fill=(239, 68, 68),
            font=font,
        )
    return _pil_to_jpeg_data_uri(preview, quality=DEBUG_JPEG_QUALITY)


def _short_rejection_reason(reason: str) -> str:
    return {
        "area too small": "area",
        "aspect ratio rejected": "aspect",
        "polygon not four-sided": "poly",
        "contour not convex": "convex",
        "rectangularity too low": "rect",
        "duplicate/IoU suppression": "dup",
        "replaced_by_better_candidate": "best",
        "maximum count": "max",
        "outside image boundary": "bound",
        "spans image boundary": "frame",
        "outside image after clipping": "clip",
        "partial boundary candidate": "partial",
        "merged multi-card candidate": "merged",
    }.get(reason, "reject")


def _clip_candidate_to_image(
    candidate: DetectionCandidate,
    *,
    image_width: int,
    image_height: int,
) -> DetectionCandidate | None:
    x1 = max(0, candidate.x)
    y1 = max(0, candidate.y)
    x2 = min(image_width, candidate.x + candidate.width)
    y2 = min(image_height, candidate.y + candidate.height)
    width = x2 - x1
    height = y2 - y1
    if width <= 0 or height <= 0:
        return None
    return replace(candidate, x=x1, y=y1, width=width, height=height)


def _boundary_rejection_reason(
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    image_width: int,
    image_height: int,
    margin: int,
) -> str | None:
    """Reject frame-sized contours without discarding cards beside one image edge."""
    touches_left = x < margin
    touches_top = y < margin
    touches_right = x + width > image_width - margin
    touches_bottom = y + height > image_height - margin
    spans_width = touches_left and touches_right
    spans_height = touches_top and touches_bottom
    covers_most_of_width = width / image_width >= MAX_BOUNDARY_SPAN_RATIO
    covers_most_of_height = height / image_height >= MAX_BOUNDARY_SPAN_RATIO

    if (spans_width and covers_most_of_width) or (spans_height and covers_most_of_height):
        return "spans image boundary"
    return None


def _find_contours(mask: Any) -> list[Any]:
    contours, _hierarchy = cv2.findContours(
        mask,
        cv2.RETR_LIST,
        cv2.CHAIN_APPROX_SIMPLE,
    )
    return list(contours)


def _best_quadrilateral(contour: Any, perimeter: float) -> Any | None:
    for epsilon_ratio in (0.012, 0.018, 0.025, 0.035):
        polygon = cv2.approxPolyDP(contour, epsilon_ratio * perimeter, True)
        if len(polygon) == 4:
            return polygon
    return None


def _short_to_long_side_ratio(corners: tuple[tuple[float, float], ...]) -> float:
    if len(corners) != 4:
        return 0.0
    points = np.asarray(corners, dtype=np.float32)
    edges = np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1)
    sides = sorted((float((edges[0] + edges[2]) / 2), float((edges[1] + edges[3]) / 2)))
    return sides[0] / sides[1] if sides[1] else 0.0


def _reposition_reasons(
    candidates: list[DetectionCandidate], *, image_width: int, image_height: int
) -> list[str | None]:
    reasons: list[str | None] = [None] * len(candidates)
    margin = 0.015 * min(image_width, image_height)
    for index, candidate in enumerate(candidates):
        if (
            candidate.x <= margin
            or candidate.y <= margin
            or image_width - candidate.x - candidate.width <= margin
            or image_height - candidate.y - candidate.height <= margin
        ):
            reasons[index] = "card touches image frame; reposition to show all borders"
    for index, candidate in enumerate(candidates):
        if candidate.corners is None:
            continue
        polygon = np.asarray(candidate.corners, dtype=np.float32)
        area = cv2.contourArea(polygon)
        if area <= 0:
            continue
        for other in candidates:
            if (
                other is candidate
                or other.corners is None
                or other.confidence < candidate.confidence
            ):
                continue
            other_polygon = np.asarray(other.corners, dtype=np.float32)
            other_area = cv2.contourArea(other_polygon)
            if other_area <= 0:
                continue
            intersection, _ = cv2.intersectConvexConvex(polygon, other_polygon)
            if intersection / min(area, other_area) > 0.005:
                reasons[index] = "card outlines overlap; reposition to expose hidden border"
                break
    return reasons


def _calculate_confidence(
    *,
    aspect_ratio: float,
    rectangularity: float,
    perimeter: float,
    width: int,
    height: int,
    settings: CardDetectionSettings,
    used_min_area_rect_fallback: bool,
) -> float:
    if (
        settings.portrait_aspect_ratio_range[0]
        <= aspect_ratio
        <= settings.portrait_aspect_ratio_range[1]
    ):
        target_aspect = sum(settings.portrait_aspect_ratio_range) / 2
        aspect_span = (
            settings.portrait_aspect_ratio_range[1] - settings.portrait_aspect_ratio_range[0]
        ) / 2
    else:
        target_aspect = sum(settings.landscape_aspect_ratio_range) / 2
        aspect_span = (
            settings.landscape_aspect_ratio_range[1] - settings.landscape_aspect_ratio_range[0]
        ) / 2

    aspect_score = max(0.0, 1.0 - abs(aspect_ratio - target_aspect) / aspect_span)
    contour_quality = min(1.0, perimeter / (2 * (width + height)))
    fallback_penalty = 0.92 if used_min_area_rect_fallback else 1.0
    # Heuristic geometry score only; this is not machine-learning confidence.
    return round(
        max(
            0.0,
            min(
                1.0,
                (0.5 * rectangularity + 0.35 * aspect_score + 0.15 * contour_quality)
                * fallback_penalty,
            ),
        ),
        2,
    )


def _allocate_debug_candidate_id(debug_capture: DetectionDebugCapture | None) -> int:
    if debug_capture is None:
        return -1
    return debug_capture.allocate_candidate_id()


def _candidate_source(source: str, used_min_area_rect_fallback: bool) -> str:
    return f"{source}/minAreaRect" if used_min_area_rect_fallback else source


def _record_lifecycle_diagnostic(
    debug_capture: DetectionDebugCapture | None,
    diagnostic: CandidateDiagnostic,
) -> None:
    if debug_capture is not None and len(debug_capture.diagnostics) < MAX_DEBUG_DIAGNOSTICS:
        debug_capture.diagnostics.append(diagnostic)


def _is_duplicate(
    first: DetectionCandidate,
    second: DetectionCandidate,
    overlap_iou_threshold: float,
) -> bool:
    return (
        _iou(first, second) > overlap_iou_threshold
        or _contained_overlap(first, second) > 0.82
        or _contained_overlap(second, first) > 0.82
    )


def _recover_regular_grid_candidates(
    candidates: list[DetectionCandidate],
    *,
    image_width: int,
    image_height: int,
    settings: CardDetectionSettings,
) -> list[DetectionCandidate]:
    """Recover only missing cells in a strongly regular, already-detected grid.

    This is deliberately not a 3x3 assumption: the dimensions and spacing are
    inferred from at least six portrait candidates. It is disabled unless at
    least three rows and columns can be clustered with consistent spacing.
    """
    portrait = [
        candidate
        for candidate in candidates
        if settings.portrait_aspect_ratio_range[0]
        <= candidate.aspect_ratio
        <= settings.portrait_aspect_ratio_range[1]
    ]
    if len(portrait) < GRID_RECOVERY_MIN_CANDIDATES:
        return []

    median_width = float(np.median([candidate.width for candidate in portrait]))
    median_height = float(np.median([candidate.height for candidate in portrait]))
    if median_width <= 0 or median_height <= 0:
        return []

    x_centers = _cluster_grid_centers(
        [candidate.x + candidate.width / 2 for candidate in portrait],
        median_width * GRID_RECOVERY_CLUSTER_TOLERANCE,
    )
    y_centers = _cluster_grid_centers(
        [candidate.y + candidate.height / 2 for candidate in portrait],
        median_height * GRID_RECOVERY_CLUSTER_TOLERANCE,
    )
    if len(x_centers) < 3 or len(y_centers) < 3:
        return []
    if len(x_centers) * len(y_centers) > GRID_RECOVERY_MAX_CELLS:
        return []
    if not _regular_spacing(x_centers) or not _regular_spacing(y_centers):
        return []

    median_confidence = float(np.median([candidate.confidence for candidate in portrait]))
    recovered: list[DetectionCandidate] = []
    candidate_id = -100000
    for center_y in y_centers:
        for center_x in x_centers:
            x = round(center_x - median_width / 2)
            y = round(center_y - median_height / 2)
            proposal = _clip_candidate_to_image(
                DetectionCandidate(
                    x=x,
                    y=y,
                    width=round(median_width),
                    height=round(median_height),
                    confidence=round(min(0.64, median_confidence * 0.8), 2),
                    area=median_width * median_height,
                    candidate_id=candidate_id,
                    source="grid_recovery",
                    rectangularity=0.65,
                    aspect_ratio=median_width / median_height,
                ),
                image_width=image_width,
                image_height=image_height,
            )
            candidate_id -= 1
            if proposal is None:
                continue
            if any(
                _iou(proposal, existing) > 0.2
                and not _is_boundary_landscape(
                    existing,
                    image_width=image_width,
                    image_height=image_height,
                )
                for existing in candidates
            ):
                continue
            recovered.append(proposal)
    return recovered


def _recover_tiled_layout_candidates(
    candidates: list[DetectionCandidate],
    *,
    image_width: int,
    image_height: int,
    gray_image: Any,
    settings: CardDetectionSettings,
) -> list[DetectionCandidate]:
    """Recover a card-dominated tiled layout from repeated, aligned card evidence.

    This fallback is intentionally evidence-gated. It derives cell size, spacing,
    phase, row count, and column count from accepted portrait candidates and the
    image extent. It does not run for isolated or irregular cards.
    """
    portrait = [
        candidate
        for candidate in candidates
        if settings.portrait_aspect_ratio_range[0]
        <= candidate.aspect_ratio
        <= settings.portrait_aspect_ratio_range[1]
    ]
    if len(portrait) < 2:
        return []

    median_width = float(np.median([candidate.width for candidate in portrait]))
    median_height = float(np.median([candidate.height for candidate in portrait]))
    consistent = [
        candidate
        for candidate in portrait
        if abs(candidate.width - median_width) / median_width <= TILED_RECOVERY_SIZE_TOLERANCE
        and abs(candidate.height - median_height) / median_height <= TILED_RECOVERY_SIZE_TOLERANCE
    ]
    if len(consistent) < 2:
        return []
    if len(consistent) >= GRID_RECOVERY_MIN_CANDIDATES:
        return []
    detected_coverage = sum(candidate.width * candidate.height for candidate in consistent) / (
        image_width * image_height
    )
    if detected_coverage >= TILED_RECOVERY_MIN_IMAGE_COVERAGE:
        return []

    x_centers = [candidate.x + candidate.width / 2 for candidate in consistent]
    y_centers = [candidate.y + candidate.height / 2 for candidate in consistent]
    x_step = _aligned_center_step(
        x_centers,
        y_centers,
        primary_size=median_width,
        orthogonal_size=median_height,
    )
    y_step = _aligned_center_step(
        y_centers,
        x_centers,
        primary_size=median_height,
        orthogonal_size=median_width,
    )
    if x_step is None and y_step is None:
        return []

    x_step = x_step or median_width
    y_step = y_step or median_height
    x_lattice = _lattice_centers(x_centers[0], x_step, image_width, median_width)
    y_lattice = _lattice_centers(y_centers[0], y_step, image_height, median_height)
    cell_count = len(x_lattice) * len(y_lattice)
    if cell_count <= len(consistent) or cell_count > settings.max_detection_count:
        return []

    coverage = cell_count * median_width * median_height / (image_width * image_height)
    if coverage < TILED_RECOVERY_MIN_IMAGE_COVERAGE:
        return []

    recovered: list[DetectionCandidate] = []
    edge_map = cv2.Canny(gray_image, 50, 150)
    candidate_id = -200000
    for center_y in y_lattice:
        for center_x in x_lattice:
            proposal = _clip_candidate_to_image(
                DetectionCandidate(
                    x=round(center_x - median_width / 2),
                    y=round(center_y - median_height / 2),
                    width=round(median_width),
                    height=round(median_height),
                    confidence=0.55,
                    area=median_width * median_height,
                    candidate_id=candidate_id,
                    source="adaptive_tiled_recovery",
                    rectangularity=0.65,
                    aspect_ratio=median_width / median_height,
                ),
                image_width=image_width,
                image_height=image_height,
            )
            candidate_id -= 1
            if (
                proposal is not None
                and proposal.width >= median_width * 0.65
                and proposal.height >= median_height * 0.65
                and _candidate_edge_density(edge_map, proposal) >= TILED_RECOVERY_MIN_EDGE_DENSITY
            ):
                recovered.append(proposal)
    return recovered


def _candidate_edge_density(edge_map: Any, candidate: DetectionCandidate) -> float:
    region = edge_map[
        candidate.y : candidate.y + candidate.height,
        candidate.x : candidate.x + candidate.width,
    ]
    return float(np.count_nonzero(region) / region.size) if region.size else 0.0


def _refine_recovered_borders(
    recovered: list[DetectionCandidate],
    passes: list[DetectionPass],
    *,
    image_width: int,
    image_height: int,
) -> list[DetectionCandidate]:
    """Replace an inferred cell when a nearby contour traces physical edges."""
    if not recovered:
        return recovered
    adaptive = next(item for item in passes if item.source == "adaptive_threshold")
    minimum_area = image_width * image_height * CardDetectionSettings().min_card_area_ratio
    contours = [
        contour
        for contour in _find_contours(adaptive.mask)
        if cv2.contourArea(contour) >= minimum_area
    ]
    refined = []
    for cell in recovered:
        best: tuple[float, DetectionCandidate] | None = None
        for contour in contours:
            rect = cv2.minAreaRect(contour)
            width, height = rect[1]
            if min(width, height) <= 0:
                continue
            aspect = min(width, height) / max(width, height)
            if not 0.55 <= aspect <= 0.85:
                continue
            corners = cv2.boxPoints(rect)
            x, y, box_width, box_height = cv2.boundingRect(corners.astype(np.int32))
            corner_points = cast(list[list[float]], corners.tolist())
            proposal = DetectionCandidate(
                x=x,
                y=y,
                width=box_width,
                height=box_height,
                confidence=cell.confidence,
                area=float(width * height),
                candidate_id=cell.candidate_id,
                source="border_refined_recovery",
                aspect_ratio=box_width / box_height,
                corners=tuple((float(point[0]), float(point[1])) for point in corner_points),
            )
            overlap = _iou(cell, proposal)
            if overlap < 0.70 or _supported_rectangle_sides(contour, rect) < 3:
                continue
            if best is None or overlap > best[0]:
                best = (overlap, proposal)
        refined.append(best[1] if best else cell)
    return refined


def _supported_rectangle_sides(contour: Any, rect: Any) -> int:
    """Count sides traced over most of their length by real contour pixels."""
    (center_x, center_y), (width, height), angle_degrees = rect
    angle = np.deg2rad(angle_degrees)
    points = contour.reshape(-1, 2) - np.asarray([center_x, center_y])
    along_width = points[:, 0] * np.cos(angle) + points[:, 1] * np.sin(angle)
    along_height = -points[:, 0] * np.sin(angle) + points[:, 1] * np.cos(angle)
    tolerance = min(width, height) * 0.04
    supported = 0
    for distance, target, orthogonal, extent in (
        (along_width, width / 2, along_height, height),
        (along_width, -width / 2, along_height, height),
        (along_height, height / 2, along_width, width),
        (along_height, -height / 2, along_width, width),
    ):
        side_points = orthogonal[np.abs(distance - target) < tolerance]
        if len(side_points) >= 3 and float(np.ptp(side_points)) / extent >= 0.60:
            supported += 1
    return supported


def _has_independent_visual_evidence(gray_image: Any, candidate: DetectionCandidate) -> bool:
    x, y = candidate.x, candidate.y
    x2, y2 = x + candidate.width, y + candidate.height
    region = gray_image[y:y2, x:x2]
    if region.size == 0:
        return False
    if float(np.std(region)) >= MIN_CANDIDATE_LUMA_STD:
        return True
    pad = max(3, round(min(candidate.width, candidate.height) * 0.05))
    left = max(0, x - pad)
    top = max(0, y - pad)
    right = min(gray_image.shape[1], x2 + pad)
    bottom = min(gray_image.shape[0], y2 + pad)
    ring_parts = (
        gray_image[top:y, left:right].ravel(),
        gray_image[y2:bottom, left:right].ravel(),
        gray_image[y:y2, left:x].ravel(),
        gray_image[y:y2, x2:right].ravel(),
    )
    ring = np.concatenate(ring_parts)
    return bool(ring.size and abs(float(np.mean(region)) - float(np.mean(ring))) >= 12)


def _aligned_center_step(
    primary_centers: list[float],
    orthogonal_centers: list[float],
    *,
    primary_size: float,
    orthogonal_size: float,
) -> float | None:
    steps = [
        abs(primary_centers[first] - primary_centers[second])
        for first in range(len(primary_centers))
        for second in range(first + 1, len(primary_centers))
        if abs(orthogonal_centers[first] - orthogonal_centers[second])
        <= orthogonal_size * TILED_RECOVERY_ALIGNMENT_TOLERANCE
        and primary_size * (1 - TILED_RECOVERY_SIZE_TOLERANCE)
        <= abs(primary_centers[first] - primary_centers[second])
        <= primary_size * (1 + TILED_RECOVERY_SIZE_TOLERANCE)
    ]
    return float(np.median(steps)) if steps else None


def _lattice_centers(
    anchor: float,
    step: float,
    image_extent: int,
    cell_extent: float,
) -> list[float]:
    if step <= 0:
        return []
    while anchor - step >= 0:
        anchor -= step
    centers: list[float] = []
    center = anchor
    while center - cell_extent / 2 < image_extent:
        if center + cell_extent / 2 > 0:
            centers.append(center)
        center += step
    return centers


def _candidate_spans_multiple_cells(
    candidate: DetectionCandidate,
    cells: list[DetectionCandidate],
) -> bool:
    overlapped_cells = sum(_contained_overlap(cell, candidate) > 0.65 for cell in cells)
    return overlapped_cells > 1


def _cluster_grid_centers(values: list[float], tolerance: float) -> list[float]:
    clusters: list[list[float]] = []
    for value in sorted(values):
        if not clusters or value - float(np.mean(clusters[-1])) > tolerance:
            clusters.append([value])
        else:
            clusters[-1].append(value)
    return [float(np.mean(cluster)) for cluster in clusters]


def _regular_spacing(centers: list[float]) -> bool:
    spacings = np.diff(centers)
    if len(spacings) < 2 or np.min(spacings) <= 0:
        return False
    return float(np.max(spacings) / np.min(spacings)) <= 1.35


def _looks_like_boundary_partial(
    candidate: DetectionCandidate,
    recovered: list[DetectionCandidate],
    *,
    image_width: int,
    image_height: int,
) -> bool:
    if not recovered or candidate.aspect_ratio < 1.0:
        return False
    if not _is_boundary_landscape(candidate, image_width=image_width, image_height=image_height):
        return False
    return any(
        candidate.x <= proposal.x + proposal.width
        and candidate.x + candidate.width >= proposal.x
        and candidate.y <= proposal.y + proposal.height
        and candidate.y + candidate.height >= proposal.y
        for proposal in recovered
    )


def _is_boundary_landscape(
    candidate: DetectionCandidate,
    *,
    image_width: int,
    image_height: int,
) -> bool:
    return candidate.aspect_ratio >= 1.0 and (
        candidate.x <= 1
        or candidate.y <= 1
        or candidate.x + candidate.width >= image_width - 1
        or candidate.y + candidate.height >= image_height - 1
    )


def _iou(first: DetectionCandidate, second: DetectionCandidate) -> float:
    first_x2 = first.x + first.width
    first_y2 = first.y + first.height
    second_x2 = second.x + second.width
    second_y2 = second.y + second.height

    intersection_x1 = max(first.x, second.x)
    intersection_y1 = max(first.y, second.y)
    intersection_x2 = min(first_x2, second_x2)
    intersection_y2 = min(first_y2, second_y2)

    intersection_width = max(0, intersection_x2 - intersection_x1)
    intersection_height = max(0, intersection_y2 - intersection_y1)
    intersection_area = intersection_width * intersection_height
    if intersection_area == 0:
        return 0.0

    first_area = first.width * first.height
    second_area = second.width * second.height
    union_area = first_area + second_area - intersection_area
    return intersection_area / union_area if union_area > 0 else 0.0


def _contained_overlap(first: DetectionCandidate, second: DetectionCandidate) -> float:
    first_x2 = first.x + first.width
    first_y2 = first.y + first.height
    second_x2 = second.x + second.width
    second_y2 = second.y + second.height

    intersection_x1 = max(first.x, second.x)
    intersection_y1 = max(first.y, second.y)
    intersection_x2 = min(first_x2, second_x2)
    intersection_y2 = min(first_y2, second_y2)

    intersection_width = max(0, intersection_x2 - intersection_x1)
    intersection_height = max(0, intersection_y2 - intersection_y1)
    intersection_area = intersection_width * intersection_height
    first_area = first.width * first.height
    return intersection_area / first_area if first_area > 0 else 0.0


def render_debug_preview(
    image: Image.Image,
    detections: list[CardDetection],
) -> str:
    preview = image.copy()
    preview.thumbnail(
        (MAX_DEBUG_PREVIEW_DIMENSION, MAX_DEBUG_PREVIEW_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    scale_x = preview.width / image.width
    scale_y = preview.height / image.height
    draw = ImageDraw.Draw(preview)
    font = ImageFont.load_default()

    for detection in detections:
        x1 = round(detection.x * scale_x)
        y1 = round(detection.y * scale_y)
        x2 = round((detection.x + detection.width) * scale_x)
        y2 = round((detection.y + detection.height) * scale_y)
        draw.rectangle((x1, y1, x2, y2), outline=(34, 197, 94), width=4)
        label = str(detection.index)
        text_bbox = draw.textbbox((x1, y1), label, font=font)
        text_width = text_bbox[2] - text_bbox[0]
        text_height = text_bbox[3] - text_bbox[1]
        draw.rectangle(
            (x1, max(0, y1 - text_height - 10), x1 + text_width + 14, y1),
            fill=(34, 197, 94),
        )
        draw.text(
            (x1 + 6, max(0, y1 - text_height - 8)),
            label,
            fill=(0, 0, 0),
            font=font,
        )

    return _pil_to_jpeg_data_uri(preview, quality=DEBUG_JPEG_QUALITY)


def render_crop_preview(
    image: Image.Image,
    candidate: DetectionCandidate,
    settings: CardDetectionSettings,
) -> str:
    crop = _perspective_crop(image, candidate)
    if crop is None:
        x1, y1, x2, y2 = _padded_crop_bounds(image, candidate, settings)
        crop = image.crop((x1, y1, x2, y2))

    if crop.width > crop.height:
        crop = _normalize_landscape_card(crop)

    crop.thumbnail(
        (settings.max_crop_dimension, settings.max_crop_dimension),
        Image.Resampling.LANCZOS,
    )
    output = BytesIO()
    crop.save(
        output,
        format="JPEG",
        quality=settings.crop_jpeg_quality,
        optimize=True,
        progressive=True,
    )
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _normalize_landscape_card(crop: Image.Image) -> Image.Image:
    """Place the less textured short-side band at the bottom of a portrait crop."""
    gray = np.asarray(crop.convert("L"))
    edges = cv2.Canny(gray, 50, 150)
    width = crop.width
    left = edges[:, round(width * 0.05) : round(width * 0.20)]
    right = edges[:, round(width * 0.80) : round(width * 0.95)]
    left_density = float(np.count_nonzero(left) / left.size) if left.size else 0.0
    right_density = float(np.count_nonzero(right) / right.size) if right.size else 0.0
    return crop.rotate(90 if left_density <= right_density else -90, expand=True)


def _perspective_crop(
    image: Image.Image,
    candidate: DetectionCandidate,
) -> Image.Image | None:
    if candidate.corners is None or len(candidate.corners) != 4:
        return None
    points = np.asarray(candidate.corners, dtype=np.float32)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    ordered = points[np.argsort(angles)]
    top_left_index = int(np.argmin(ordered.sum(axis=1)))
    ordered = np.roll(ordered, -top_left_index, axis=0)
    quad_center = ordered.mean(axis=0)
    margin = 0.0 if candidate.source == "border_refined_recovery" else PERSPECTIVE_BORDER_MARGIN
    ordered = quad_center + (ordered - quad_center) * (1 + margin)
    ordered[:, 0] = np.clip(ordered[:, 0], 0, image.width - 1)
    ordered[:, 1] = np.clip(ordered[:, 1], 0, image.height - 1)
    top_left, top_right, bottom_right, bottom_left = ordered
    width = round(
        max(
            np.linalg.norm(bottom_right - bottom_left),
            np.linalg.norm(top_right - top_left),
        )
    )
    height = round(
        max(
            np.linalg.norm(top_right - bottom_right),
            np.linalg.norm(top_left - bottom_left),
        )
    )
    if width <= 1 or height <= 1:
        return None
    destination = np.asarray(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]],
        dtype=np.float32,
    )
    transform = cv2.getPerspectiveTransform(ordered, destination)
    warped = cv2.warpPerspective(np.asarray(image.convert("RGB")), transform, (width, height))
    return Image.fromarray(warped)


def _pil_to_jpeg_data_uri(image: Image.Image, *, quality: int) -> str:
    output = BytesIO()
    image.save(output, format="JPEG", quality=quality, optimize=True)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _padded_crop_bounds(
    image: Image.Image,
    candidate: DetectionCandidate,
    settings: CardDetectionSettings,
) -> tuple[int, int, int, int]:
    # Tiled cards share boundaries. Padding a recovered cell pulls neighboring
    # cards into its preview and saved inventory image.
    padding = (
        0
        if candidate.source == "adaptive_tiled_recovery"
        else round(max(candidate.width, candidate.height) * settings.crop_padding_ratio)
    )
    x1 = max(0, candidate.x - padding)
    y1 = max(0, candidate.y - padding)
    x2 = min(image.width, candidate.x + candidate.width + padding)
    y2 = min(image.height, candidate.y + candidate.height + padding)
    return x1, y1, x2, y2
