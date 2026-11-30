import type { CardAnalysisResult } from "@/types/cards";

export type CrewState = "idle" | "active" | "completed" | "review" | "failed" | "unavailable";

export type CrewJobState =
  | "queued"
  | "running"
  | "completed"
  | "review_required"
  | "failed"
  | null
  | undefined;

export function mapJobStateToCrewState(
  jobState: CrewJobState,
  available = true,
): CrewState {
  if (!available) return "unavailable";
  if (jobState === "queued" || jobState === "running") return "active";
  if (jobState === "completed") return "completed";
  if (jobState === "review_required") return "review";
  if (jobState === "failed") return "failed";
  return "idle";
}

export function hasValidFelixAssessment(result: CardAnalysisResult | null): boolean {
  const assessment = result?.condition_assessment;
  return Boolean(
    assessment &&
    assessment.category.trim() &&
    assessment.category.trim().toLowerCase() !== "unknown" &&
    assessment.confidence !== "unscored" &&
    assessment.evidence.trim() &&
    assessment.model_version.trim() &&
    !Number.isNaN(Date.parse(assessment.assessed_at)),
  );
}

export function identificationCrewState(
  jobState: CrewJobState,
  result: CardAnalysisResult | null,
): CrewState {
  const state = mapJobStateToCrewState(jobState);
  if (state === "active" || state === "failed" || state === "idle") return state;
  if (!result?.card_name?.trim() || !result.card_number?.trim()) return "failed";
  if (state === "review" || result.identification_status === "review_required" || result.validation_warnings?.length) {
    return "review";
  }
  return "completed";
}

export function felixCrewState(
  jobState: CrewJobState,
  result: CardAnalysisResult | null,
): CrewState {
  const state = mapJobStateToCrewState(jobState);
  if (state === "active" || state === "failed" || state === "idle") return state;
  return hasValidFelixAssessment(result) ? "completed" : "review";
}

export function rocketCrewState(
  status: string | null,
  busy = false,
): CrewState {
  if (busy) return "active";
  if (status === "available") return "completed";
  if (status === "ambiguous" || status === "unmatched") return "review";
  if (status === "provider_error") return "failed";
  if (status === "unconfigured" || status === "unsupported" || status === "rate_limited") return "unavailable";
  return "idle";
}

export function crewStateLabel(state: CrewState): string {
  switch (state) {
    case "active":
      return "Working";
    case "completed":
      return "Complete";
    case "failed":
      return "Needs attention";
    case "review":
      return "Review needed";
    case "unavailable":
      return "Unavailable";
    default:
      return "Standing by";
  }
}
