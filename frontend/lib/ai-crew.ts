export type CrewState = "idle" | "active" | "completed" | "failed" | "unavailable";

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
  if (jobState === "completed" || jobState === "review_required") return "completed";
  if (jobState === "failed") return "failed";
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
    case "unavailable":
      return "Coming soon";
    default:
      return "Standing by";
  }
}
