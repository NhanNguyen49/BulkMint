export type CardDetection = {
  index: number;
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
  crop_image: string;
};

export type CardDetectionResponse = {
  image_width: number;
  image_height: number;
  count: number;
  detections: CardDetection[];
  debug_image: string;
  debug?: CardDetectionDebug;
};

export type CardDetectionDiagnostic = {
  candidate_id: number;
  source: string;
  status: string;
  reason: string;
  x?: number | null;
  y?: number | null;
  width?: number | null;
  height?: number | null;
  area?: number | null;
  aspect_ratio?: number | null;
  rectangularity?: number | null;
  confidence?: number | null;
  polygon_points?: number | null;
};

export type CardDetectionDebugCounts = {
  contours_found: number;
  plausible_candidates: number;
  accepted_candidates: number;
  suppressed_candidates: number;
};

export type CardDetectionDebugStages = {
  edge_map: string;
  adaptive_threshold: string;
  morphology_result: string;
  accepted_contours: string;
  rejected_contours: string;
};

export type CardDetectionDebug = {
  counts: CardDetectionDebugCounts;
  stages: CardDetectionDebugStages;
  diagnostics: CardDetectionDiagnostic[];
};
