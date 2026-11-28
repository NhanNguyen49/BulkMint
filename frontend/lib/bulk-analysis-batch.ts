import type { AnalysisJob, AnalysisJobState } from "./api/analysis-jobs";
import type { CardAnalysisResult } from "@/types/cards";
import type { CardDetection } from "@/types/detection";
import type { CardDetectionResponse } from "@/types/detection";

export type BulkAnalysisStage = "prepare" | "submit" | "poll" | "result";

export type BulkAnalysisStatus = AnalysisJobState | "idle" | "stalled";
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

const UPLOAD_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function createUploadId(): string {
  return crypto.randomUUID();
}

export async function fileSha256(file: File): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function canRestoreBatch(
  saved: PersistedBulkAnalysis | null,
  digest: string,
  ownerId: string | null,
): saved is PersistedBulkAnalysis {
  return Boolean(
    saved &&
    ownerId &&
    saved.ownerId === ownerId &&
    UPLOAD_ID_PATTERN.test(saved.uploadId) &&
    saved.sourceSha256 === digest &&
    saved.result &&
    Array.isArray(saved.result.detections) &&
    Array.isArray(saved.items) &&
    saved.items.length === saved.result.detections.length &&
    saved.items.length > 0 &&
    saved.items.every((item) => {
      if (!Number.isSafeInteger(item.index) || item.index < 0 ||
        typeof item.idempotencyKey !== "string" ||
        !saved.result.detections.some((detection) => detection.index === item.index)) return false;
      const base = `bulk-${saved.uploadId}-${item.index}`;
      const suffix = item.idempotencyKey.slice(base.length);
      return item.idempotencyKey.startsWith(base) &&
        (suffix === "" || (suffix.startsWith("-r-") && UPLOAD_ID_PATTERN.test(suffix.slice(3))));
    })
  );
}

export function bulkSaveKey(uploadId: string, index: number): string {
  if (!UPLOAD_ID_PATTERN.test(uploadId) || !Number.isSafeInteger(index) || index < 0) {
    throw new Error("Invalid bulk upload identity");
  }
  return `bulk-save-${uploadId}-${index}`;
}

export function retryBatchKey(uploadId: string, index: number): string {
  return `${bulkSaveKey(uploadId, index).replace("bulk-save-", "bulk-")}-r-${createUploadId()}`;
}

export function createBatchItems(
  detections: CardDetection[],
  uploadId: string,
): BulkAnalysisItem[] {
  if (!UPLOAD_ID_PATTERN.test(uploadId)) throw new Error("Invalid bulk upload identity");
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
    idempotencyKey: `bulk-${uploadId}-${detection.index}`,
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
    stalled: items.filter((item) => item.status === "stalled").length,
    failed: items.filter((item) => item.status === "failed").length,
    needsReview: items.filter((item) => item.status === "review_required").length,
  };
}

function statusRank(status: BulkAnalysisStatus): number {
  return {
    idle: 0,
    stalled: 1,
    failed: 2,
    queued: 3,
    running: 4,
    review_required: 5,
    completed: 6,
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
  return item.job === null || item.job.state === "failed";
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
  stage?: BulkAnalysisStage,
): BulkAnalysisStatus {
  if (job && stage === "poll" && ["queued", "running"].includes(job.state)) {
    return "stalled";
  }
  return job?.state ?? "failed";
}

export function bulkStatusLabel(status: BulkAnalysisStatus): string {
  if (status === "running") return "processing";
  if (status === "review_required") return "needs review";
  if (status === "stalled") return "polling stalled";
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
  if (
    stage === "poll" &&
    error instanceof Error &&
    error.message === "The worker did not complete this job within the polling window."
  ) {
    return "Polling timed out. The job may still be queued or running. Resume to check the existing job; no duplicate job will be created.";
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
  ownerId: string;
  uploadId: string;
  sourceSha256: string;
  result: CardDetectionResponse;
  items: PersistedBulkAnalysisItem[];
};

export type PersistedBulkAnalysisItem = Omit<BulkAnalysisItem, "detection" | "cropImage">;

export function compactBatchItems(items: BulkAnalysisItem[]): PersistedBulkAnalysisItem[] {
  return items.map(({ detection, cropImage, ...state }) => {
    void detection;
    void cropImage;
    return state;
  });
}

export function expandPersistedBatchItems(saved: PersistedBulkAnalysis): BulkAnalysisItem[] {
  const byIndex = new Map(saved.items.map((item) => [item.index, item]));
  return createBatchItems(saved.result.detections, saved.uploadId).map((item) => ({
    ...item,
    ...byIndex.get(item.index),
  }));
}
