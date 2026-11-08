import type { AnalysisJob, AnalysisJobState } from "./api/analysis-jobs";
import type { CardAnalysisResult } from "@/types/cards";
import type { CardDetection } from "@/types/detection";
import type { CardDetectionResponse } from "@/types/detection";

export type BulkAnalysisStage = "prepare" | "submit" | "poll" | "result";

export type BulkAnalysisStatus = AnalysisJobState | "idle";
export type BulkSaveStatus = "idle" | "saving" | "saved" | "failed" | "skipped";
export type BulkAnalysisForm = Pick<CardAnalysisResult, "detected_game" | "card_name" | "set" | "card_number" | "rarity" | "condition_guess">;

export type BulkAnalysisItem = {
  index: number;
  detection: CardDetection;
  cropImage: string;
  cropFileName: string;
  status: BulkAnalysisStatus;
  job: AnalysisJob | null;
  analysis: CardAnalysisResult | null;
  form: BulkAnalysisForm | null;
  identificationEdited: boolean;
  error: string | null;
  idempotencyKey: string;
  saveStatus: BulkSaveStatus;
  savedCardId: string | null;
  saveError: string | null;
};

export function parentFileKey(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

export function createBatchItems(
  detections: CardDetection[],
  parentKey: string,
): BulkAnalysisItem[] {
  return detections.map((detection) => ({
    index: detection.index,
    detection,
    cropImage: detection.crop_image,
    cropFileName: `detected-card-${detection.index}.jpg`,
    status: "idle",
    job: null,
    analysis: null,
    form: null,
    identificationEdited: false,
    error: null,
    idempotencyKey: `bulk-${parentKey}-${detection.index}`,
    saveStatus: "idle",
    savedCardId: null,
    saveError: null,
  }));
}

export function batchProgress(items: BulkAnalysisItem[]) {
  return {
    total: items.length,
    completed: items.filter((item) =>
      item.status === "completed" || item.status === "review_required"
    ).length,
    processing: items.filter((item) => item.status === "queued" || item.status === "running").length,
    failed: items.filter((item) => item.status === "failed").length,
    needsReview: items.filter((item) => item.status === "review_required").length,
  };
}

function statusRank(status: BulkAnalysisStatus): number {
  return {
    idle: 0,
    failed: 1,
    queued: 2,
    running: 3,
    review_required: 4,
    completed: 5,
  }[status];
}

export function mergePersistedBatchItems(
  current: BulkAnalysisItem[],
  persisted: BulkAnalysisItem[],
): BulkAnalysisItem[] {
  const currentByIndex = new Map(current.map((item) => [item.index, item]));
  return persisted.map((saved) => {
    const existing = currentByIndex.get(saved.index);
    if (!existing) return saved;
    if (statusRank(existing.status) >= statusRank(saved.status)) return existing;
    return saved;
  });
}

export function isTerminalBulkStatus(status: BulkAnalysisStatus): boolean {
  return status === "completed" || status === "review_required" || status === "failed";
}

export function shouldSubmitBatchJob(item: BulkAnalysisItem): boolean {
  return item.job === null;
}

export function isBulkSaveEligible(item: BulkAnalysisItem): boolean {
  if (
    !item.analysis ||
    !["completed", "review_required"].includes(item.status) ||
    item.saveStatus === "saved" ||
    item.saveStatus === "saving"
  ) return false;
  if (item.analysis.identification_status === "review_required" && !item.identificationEdited) return false;
  const form = item.form;
  return Boolean(form && Object.values(form).every((value) => value.trim().length > 0));
}

export function statusAfterBatchError(
  job: AnalysisJob | null,
): BulkAnalysisStatus {
  return job?.state ?? "failed";
}

export function bulkStatusLabel(status: BulkAnalysisStatus): string {
  if (status === "running") return "processing";
  if (status === "review_required") return "needs review";
  return status;
}

export function formatBulkAnalysisError(
  error: unknown,
  stage: BulkAnalysisStage,
): string {
  const stageLabel = {
    prepare: "preparing the crop",
    submit: "submitting the crop",
    poll: "checking the analysis job",
    result: "reading the analysis result",
  }[stage];

  if (
    error instanceof Error &&
    typeof error === "object" &&
    "status" in error &&
    typeof error.status === "number"
  ) {
    return `${stageLabel} failed (HTTP ${error.status}): ${error.message}`;
  }
  if (error instanceof TypeError) {
    const detail = error.message && error.message !== "Type error"
      ? ` (${error.message})`
      : " (browser reported TypeError)";
    return `Network error while ${stageLabel}${detail}. Check the local API connection and try again.`;
  }
  if (error instanceof Error && error.message) {
    return `${stageLabel} failed: ${error.message}`;
  }
  return `${stageLabel} failed. Try this crop again.`;
}

export async function runBoundedBatch<T>(
  items: T[],
  worker: (item: T) => Promise<void>,
  concurrency = 2,
): Promise<void> {
  let cursor = 0;
  const runWorker = async () => {
    while (cursor < items.length) {
      await worker(items[cursor++]);
    }
  };
  await Promise.all(
    Array.from({ length: Math.min(Math.max(concurrency, 1), items.length) }, runWorker),
  );
}

export type PersistedBulkAnalysis = {
  parentKey: string;
  result: CardDetectionResponse;
  items: BulkAnalysisItem[];
};
