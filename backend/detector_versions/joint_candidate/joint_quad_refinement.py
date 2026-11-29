"""Joint four-edge card quadrilateral candidate scoring.

This module does not alter detector candidate generation or labeled data.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class Line:
    point: np.ndarray
    direction: np.ndarray
    source: str
    offset: float
    span: float
    continuity: float
    contrast: float

    def report(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "point": self.point.round(2).tolist(),
            "direction": self.direction.round(5).tolist(),
            "offset_px": round(self.offset, 2),
            "span": round(self.span, 3),
            "continuity": round(self.continuity, 3),
            "contrast": round(self.contrast, 3),
        }


def ordered_corners(corners: tuple[tuple[float, float], ...]) -> np.ndarray:
    points = np.asarray(corners, dtype=np.float32)
    center = points.mean(axis=0)
    points = points[np.argsort(np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0]))]
    return np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)


def sample(gray: np.ndarray, points: np.ndarray) -> np.ndarray:
    xs = np.clip(points[:, 0], 0, gray.shape[1] - 1).astype(np.float32)
    ys = np.clip(points[:, 1], 0, gray.shape[0] - 1).astype(np.float32)
    return cv2.remap(gray, xs.reshape(1, -1), ys.reshape(1, -1), cv2.INTER_LINEAR)[0]


def edge_evidence(gray: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    length = float(np.linalg.norm(b - a))
    if length < 20:
        return 0.0, 0.0
    direction = (b - a) / length
    normal = np.asarray([-direction[1], direction[0]], dtype=np.float32)
    fractions = np.linspace(0.08, 0.92, 85, dtype=np.float32)[:, None]
    centers = a + fractions * (b - a)
    inner = sample(gray, centers + normal * 4)
    outer = sample(gray, centers - normal * 4)
    near_inner = sample(gray, centers + normal * 1.5)
    near_outer = sample(gray, centers - normal * 1.5)
    gradient = np.abs(near_inner.astype(float) - near_outer.astype(float))
    contrast = np.abs(inner.astype(float) - outer.astype(float))
    return float(np.mean(gradient > 13)), float(np.mean(np.minimum(contrast / 45, 1)))


def side_lines(gray: np.ndarray, edges: np.ndarray, quad: np.ndarray, side: int) -> list[Line]:
    a, b = quad[side], quad[(side + 1) % 4]
    length = float(np.linalg.norm(b - a))
    direction = (b - a) / length
    inward = np.asarray([-direction[1], direction[0]], dtype=np.float32)
    short_side = min(
        float(np.linalg.norm(quad[1] - quad[0])), float(np.linalg.norm(quad[2] - quad[1]))
    )
    band = short_side * 0.13
    old_continuity, old_contrast = edge_evidence(gray, a, b)
    original = Line(a, direction, "original", 0.0, 1.0, old_continuity, old_contrast)
    x0 = max(0, int(min(a[0], b[0]) - band))
    y0 = max(0, int(min(a[1], b[1]) - band))
    x1 = min(gray.shape[1], int(max(a[0], b[0]) + band) + 1)
    y1 = min(gray.shape[0], int(max(a[1], b[1]) + band) + 1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return [original]
    found = cv2.HoughLinesP(
        edges[y0:y1, x0:x1],
        1,
        np.pi / 360,
        threshold=max(35, round(length * 0.13)),
        minLineLength=max(35, round(length * 0.48)),
        maxLineGap=18,
    )
    alternatives: list[Line] = []
    for raw in [] if found is None else found.reshape(-1, 4):
        first = np.asarray([raw[0] + x0, raw[1] + y0], dtype=np.float32)
        last = np.asarray([raw[2] + x0, raw[3] + y0], dtype=np.float32)
        segment = last - first
        segment_length = float(np.linalg.norm(segment))
        if segment_length < length * 0.56:
            continue
        line_direction = segment / segment_length
        if float(np.dot(line_direction, direction)) < 0:
            first, last = last, first
            line_direction = -line_direction
        if float(np.dot(line_direction, direction)) < 0.90:
            continue
        projections = sorted(float(np.dot(p - a, direction) / length) for p in (first, last))
        span = max(0.0, min(1.0, projections[1]) - max(0.0, projections[0]))
        if span < 0.56 or projections[0] > 0.23 or projections[1] < 0.77:
            continue
        offset = float(np.dot((first + last) / 2 - (a + b) / 2, inward))
        if abs(offset) > band or abs(offset) < short_side * 0.012:
            continue
        continuity, contrast = edge_evidence(gray, first, last)
        alternatives.append(
            Line(first, line_direction, "hough", offset, span, continuity, contrast)
        )
    # Keep multiple distinct hypotheses per side; selection occurs at quad level.
    alternatives.sort(
        key=lambda line: line.span * (line.continuity + line.contrast + 0.2), reverse=True
    )
    distinct = [original]
    for line in alternatives:
        if all(abs(line.offset - kept.offset) > short_side * 0.018 for kept in distinct):
            distinct.append(line)
        if len(distinct) == 4:
            break
    return distinct


def intersect(first: Line, second: Line) -> np.ndarray | None:
    matrix = np.column_stack((first.direction, -second.direction))
    determinant = float(np.linalg.det(matrix))
    if abs(determinant) < 0.08:
        return None
    parameters = np.linalg.solve(matrix, second.point - first.point)
    return first.point + parameters[0] * first.direction


def construct_quad(lines: Sequence[Line]) -> np.ndarray | None:
    corners = []
    for i in range(4):
        corner = intersect(lines[(i - 1) % 4], lines[i])
        if corner is None or not np.all(np.isfinite(corner)):
            return None
        corners.append(corner)
    return np.asarray(corners, dtype=np.float32)


def overlap_with_neighbors(quad: np.ndarray, own_index: int, neighbors: list[np.ndarray]) -> float:
    area = abs(float(cv2.contourArea(quad)))
    if area <= 1:
        return 1.0
    overlap = 0.0
    for index, neighbor in enumerate(neighbors):
        if index == own_index:
            continue
        shared, _ = cv2.intersectConvexConvex(quad, neighbor)
        overlap += max(0.0, float(shared))
    return overlap / area


def exterior_evidence(gray: np.ndarray, quad: np.ndarray) -> float:
    """Measure whether a consistent scene surrounds all four proposed sides."""
    medians = []
    deviations = []
    for side in range(4):
        a, b = quad[side], quad[(side + 1) % 4]
        direction = (b - a) / np.linalg.norm(b - a)
        inward = np.asarray([-direction[1], direction[0]], dtype=np.float32)
        fraction = np.linspace(0.10, 0.90, 65, dtype=np.float32)[:, None]
        outside = sample(gray, a + fraction * (b - a) - inward * 9).astype(float)
        middle = float(np.median(outside))
        medians.append(middle)
        deviations.append(float(np.median(np.abs(outside - middle))))
    shared = float(np.median(medians))
    disagreement = float(np.mean(np.abs(np.asarray(medians) - shared)))
    return float(np.exp(-np.mean(deviations) / 32 - disagreement / 65))


def score_quad(
    gray: np.ndarray,
    quad: np.ndarray,
    original: np.ndarray,
    lines: Sequence[Line],
    own_index: int,
    neighbors: list[np.ndarray],
    trial: str,
) -> dict[str, float] | None:
    if not cv2.isContourConvex(quad) or not np.all(np.isfinite(quad)):
        return None
    if (
        (quad[:, 0] < 0).any()
        or (quad[:, 1] < 0).any()
        or (quad[:, 0] >= gray.shape[1]).any()
        or (quad[:, 1] >= gray.shape[0]).any()
    ):
        return None
    old_area = abs(float(cv2.contourArea(original)))
    area = abs(float(cv2.contourArea(quad)))
    if old_area <= 1 or not 0.78 <= area / old_area <= 1.27:
        return None
    sides = np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
    short, long = (
        min(float((sides[0] + sides[2]) / 2), float((sides[1] + sides[3]) / 2)),
        max(float((sides[0] + sides[2]) / 2), float((sides[1] + sides[3]) / 2)),
    )
    ratio = short / long if long else 0.0
    if not 0.48 <= ratio <= 0.90:
        return None
    old_sides = np.linalg.norm(np.roll(original, -1, axis=0) - original, axis=1)
    unit = min(float(old_sides.min()), float(sides.min()))
    corner_shift = float(np.mean(np.linalg.norm(quad - original, axis=1)) / unit)
    if corner_shift > 0.17 or float(np.max(np.linalg.norm(quad - original, axis=1))) > unit * 0.24:
        return None
    evidence = [edge_evidence(gray, quad[i], quad[(i + 1) % 4]) for i in range(4)]
    continuity = float(np.mean([pair[0] for pair in evidence]))
    contrast = float(np.mean([pair[1] for pair in evidence]))
    weakest = min(pair[0] * 0.6 + pair[1] * 0.4 for pair in evidence)
    exterior = exterior_evidence(gray, quad)
    span = float(np.mean([line.span for line in lines]))
    neighbor_overlap = overlap_with_neighbors(quad, own_index, neighbors)
    old_neighbor_overlap = overlap_with_neighbors(original, own_index, neighbors)
    added_overlap = max(0.0, neighbor_overlap - old_neighbor_overlap)
    shared_with_original, _ = cv2.intersectConvexConvex(quad, original)
    original_coverage = max(0.0, float(shared_with_original)) / old_area
    # Soft perspective-aware geometry. No parallel or right-angle requirement.
    aspect_penalty = abs(ratio - 0.70)
    area_penalty = abs(np.log(area / old_area))
    if trial == "joint-1":
        score = (
            0.4 * continuity
            + 0.3 * contrast
            + 0.15 * weakest
            + 0.15 * span
            - 0.35 * corner_shift
            - 0.25 * aspect_penalty
            - 0.25 * area_penalty
            - 3.0 * added_overlap
        )
    elif trial == "joint-2":
        score = (
            0.25 * continuity
            + 0.22 * contrast
            + 0.18 * weakest
            + 0.10 * span
            + 0.25 * exterior
            - 0.50 * corner_shift
            - 0.25 * aspect_penalty
            - 0.25 * area_penalty
            - 5.0 * added_overlap
        )
    else:
        score = (
            0.15 * continuity
            + 0.15 * contrast
            + 0.30 * weakest
            + 0.10 * span
            + 0.30 * exterior
            - 0.40 * corner_shift
            - 0.25 * aspect_penalty
            - 0.25 * area_penalty
            - 8.0 * added_overlap
            - 1.5 * max(0.0, 0.96 - original_coverage)
        )
    return {
        "score": round(score, 5),
        "continuity": round(continuity, 4),
        "contrast": round(contrast, 4),
        "weakest_edge": round(weakest, 4),
        "exterior_consistency": round(exterior, 4),
        "span": round(span, 4),
        "corner_shift": round(corner_shift, 4),
        "area_ratio": round(area / old_area, 4),
        "aspect_ratio": round(ratio, 4),
        "neighbor_overlap": round(neighbor_overlap, 4),
        "added_neighbor_overlap": round(added_overlap, 4),
        "original_coverage": round(original_coverage, 4),
    }


def optimize(
    gray: np.ndarray,
    edges: np.ndarray,
    original: np.ndarray,
    own_index: int,
    neighbors: list[np.ndarray],
    trial: str,
) -> tuple[np.ndarray, dict[str, Any]]:
    if (
        not cv2.isContourConvex(original)
        or (original[:, 0] < 0).any()
        or (original[:, 1] < 0).any()
        or (original[:, 0] >= gray.shape[1]).any()
        or (original[:, 1] >= gray.shape[0]).any()
    ):
        return original, {
            "baseline": None,
            "edge_candidates": [],
            "valid_joint_candidates": 0,
            "best": None,
            "runner_up": None,
            "improvement": 0.0,
            "accepted": False,
            "reason": "original crop retained: starting quad extends outside the image",
        }
    options = [side_lines(gray, edges, original, side) for side in range(4)]
    baseline_lines = tuple(item[0] for item in options)
    assert len(baseline_lines) == 4
    baseline = score_quad(gray, original, original, baseline_lines, own_index, neighbors, trial)
    assert baseline is not None
    ranked = []
    for picked in product(*options):
        if all(line.source == "original" for line in picked):
            continue
        quad = construct_quad(picked)
        if quad is None:
            continue
        score = score_quad(gray, quad, original, picked, own_index, neighbors, trial)
        if score is not None:
            ranked.append((score["score"], quad, picked, score))
    ranked.sort(key=lambda item: item[0], reverse=True)
    best = ranked[0] if ranked else None
    improvement = best[0] - baseline["score"] if best else 0.0
    changed_sides = sum(line.source != "original" for line in best[2]) if best else 0
    margin = {"joint-1": 0.06, "joint-2": 0.10, "joint-3": 0.10}[trial]
    multi_side_accept = bool(
        best
        and improvement > margin
        and best[3]["weakest_edge"] >= 0.18
        and best[3]["added_neighbor_overlap"] <= 0.001
        and changed_sides >= 2
        and (
            trial == "joint-1"
            or (
                best[3]["area_ratio"] >= 1.025
                and best[3]["exterior_consistency"]
                >= max(0.45, baseline["exterior_consistency"] - 0.03)
            )
        )
    )
    single_side_repair = bool(
        trial == "joint-3"
        and best
        and changed_sides == 1
        and improvement > 0.035
        and best[3]["weakest_edge"] - baseline["weakest_edge"] > 0.12
        and best[3]["exterior_consistency"] - baseline["exterior_consistency"] > 0.02
        and best[3]["area_ratio"] >= 1.04
        and best[3]["original_coverage"] >= 0.96
        and best[3]["added_neighbor_overlap"] <= 0.001
    )
    accepted = multi_side_accept or single_side_repair
    report = {
        "baseline": baseline,
        "edge_candidates": [[line.report() for line in side] for side in options],
        "valid_joint_candidates": len(ranked),
        "best": (
            {
                "corners": best[1].round(2).tolist(),
                "score": best[3],
                "line_sources": [line.source for line in best[2]],
            }
            if best
            else None
        ),
        "runner_up": (
            {"corners": ranked[1][1].round(2).tolist(), "score": ranked[1][3]}
            if len(ranked) > 1
            else None
        ),
        "improvement": round(improvement, 5),
        "accepted": accepted,
        "reason": "joint score and safety gates passed"
        if accepted
        else "original crop retained: ambiguous or insufficient joint evidence",
    }
    return (best[1] if accepted and best else original), report
