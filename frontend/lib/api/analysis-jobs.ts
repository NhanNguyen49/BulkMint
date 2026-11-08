import type { CardAnalysisResult } from "@/types/cards";
import type { ListingDraft } from "@/types/listings";

import { authenticatedApiFetch } from "./authenticated-fetch";
import { apiError } from "./client";
import { pollJob } from "../analysis-job-polling";

export { isAbortError } from "../analysis-job-polling";

export type AnalysisJobState =
  | "queued"
  | "running"
  | "completed"
  | "review_required"
  | "failed";

export type AnalysisJob = {
  id: string;
  workflow: "identification" | "listing_draft";
  status: "pending" | "running" | "succeeded" | "failed" | "cancelled";
  state: AnalysisJobState;
  result: {
    step: "identification" | "listing_draft";
    analysis?: CardAnalysisResult;
    draft?: ListingDraft;
    card_id?: string;
    review_status?: "not_required" | "review_required";
  } | null;
  review_status: "not_required" | "review_required";
  error: { code: string; message: string; retryable: boolean } | null;
  attempt_count: number;
};

export function normalizeAnalysisJob(job: AnalysisJob): AnalysisJob {
  if (job.state) return job;
  const state: AnalysisJobState = job.status === "succeeded"
    ? job.review_status === "review_required" ? "review_required" : "completed"
    : job.status === "running" ? "running" : job.status === "pending" ? "queued" : "failed";
  return { ...job, state };
}

export class AnalysisJobError extends Error {
  readonly job: AnalysisJob;

  constructor(job: AnalysisJob) {
    super(job.error?.message || "The analysis job failed.");
    this.name = "AnalysisJobError";
    this.job = job;
  }
}

export function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `bulkmint-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function requestWithNetworkRetry(
  path: string,
  init: RequestInit,
): Promise<Response> {
  try {
    return await authenticatedApiFetch(path, init);
  } catch (error) {
    if (!(error instanceof TypeError) || init.signal?.aborted) throw error;
    await new Promise((resolve) => globalThis.setTimeout(resolve, 250));
    return authenticatedApiFetch(path, init);
  }
}

export async function createIdentificationJob(
  file: File,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<AnalysisJob> {
  const formData = new FormData();
  formData.append("file", file);
  const response = await requestWithNetworkRetry("/analysis-jobs", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: formData,
    signal,
  });
  if (!response.ok) {
    throw await apiError(response, "Unable to queue card analysis");
  }
  return response.json().then((job: AnalysisJob) => normalizeAnalysisJob(job));
}

export async function createListingAnalysisJob(
  cardId: string,
  idempotencyKey: string,
): Promise<AnalysisJob> {
  const response = await requestWithNetworkRetry(
    `/analysis-jobs/listing-drafts/${cardId}`,
    {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
    },
  );
  if (!response.ok) {
    throw await apiError(response, "Unable to queue listing draft generation");
  }
  return response.json().then((job: AnalysisJob) => normalizeAnalysisJob(job));
}

export async function fetchAnalysisJob(
  jobId: string,
  signal?: AbortSignal,
): Promise<AnalysisJob> {
  const response = await requestWithNetworkRetry(`/analysis-jobs/${jobId}`, { signal });
  if (!response.ok) {
    throw await apiError(response, "Unable to load analysis job");
  }
  return response.json().then((job: AnalysisJob) => normalizeAnalysisJob(job));
}

export async function pollAnalysisJob(
  initial: AnalysisJob,
  options: {
    signal: AbortSignal;
    onUpdate?: (job: AnalysisJob) => void;
    maxPolls?: number;
  },
): Promise<AnalysisJob> {
  const job = await pollJob(initial, fetchAnalysisJob, initial.id, options);
  if (job.state === "failed") throw new AnalysisJobError(job);
  return job;
}
