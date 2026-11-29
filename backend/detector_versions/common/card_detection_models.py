from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class CardDetection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    confidence: float = Field(ge=0, le=1)
    crop_image: str
    needs_reposition: bool = False
    reposition_reason: str | None = None
    requires_review: bool = False
    listing_ready: bool = False


class CardDetectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    count: int = Field(ge=0)
    detections: list[CardDetection]
    debug_image: str
    batch_warnings: list[str] = Field(default_factory=list)
    debug: CardDetectionDebug | None = None


class CardDetectionDiagnostic(BaseModel):
    model_config = ConfigDict(extra="forbid")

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


class CardDetectionDebugCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contours_found: int = Field(ge=0)
    plausible_candidates: int = Field(ge=0)
    accepted_candidates: int = Field(ge=0)
    suppressed_candidates: int = Field(ge=0)


class CardDetectionDebugStages(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edge_map: str
    adaptive_threshold: str
    morphology_result: str
    accepted_contours: str
    rejected_contours: str


class CardDetectionDebug(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counts: CardDetectionDebugCounts
    stages: CardDetectionDebugStages
    diagnostics: list[CardDetectionDiagnostic]
