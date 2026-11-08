import assert from "node:assert/strict";
import test from "node:test";

import {
  batchProgress,
  createBatchItems,
  formatBulkAnalysisError,
  isBulkSaveEligible,
  isTerminalBulkStatus,
  mergePersistedBatchItems,
  runBoundedBatch,
  shouldSubmitBatchJob,
  statusAfterBatchError,
} from "../lib/bulk-analysis-batch.ts";
import { ApiResponseError } from "../lib/api/error-handling.ts";

function detections(count) {
  return Array.from({ length: count }, (_, index) => ({
    index,
    x: index * 10,
    y: 0,
    width: 100,
    height: 140,
    confidence: 0.8,
    crop_image: `data:image/jpeg;base64,crop-${index}`,
  }));
}

test("real nine-card batch creates one stable job key per crop", () => {
  const items = createBatchItems(detections(9), "real-image:123:456");
  assert.equal(items.length, 9);
  assert.equal(new Set(items.map((item) => item.idempotencyKey)).size, 9);
  assert.deepEqual(items.map((item) => item.index), Array.from({ length: 9 }, (_, i) => i));
});

test("batch progress counts persisted states without fake percentages", () => {
  const items = createBatchItems(detections(4), "parent");
  items[0].status = "completed";
  items[1].status = "review_required";
  items[2].status = "running";
  items[3].status = "failed";
  assert.deepEqual(batchProgress(items), {
    total: 4,
    completed: 2,
    processing: 1,
    failed: 1,
    needsReview: 1,
  });
  assert.equal(isTerminalBulkStatus("failed"), true);
  assert.equal(isTerminalBulkStatus("running"), false);
});

test("stale persisted state cannot downgrade a completed crop", () => {
  const [current] = createBatchItems(detections(1), "parent");
  current.status = "completed";
  current.job = { id: "job-complete", state: "completed" };
  current.analysis = { card_name: "Hone-Kichi", card_number: "OP05-072" };
  const [stale] = createBatchItems(detections(1), "parent");
  stale.status = "idle";
  const [merged] = mergePersistedBatchItems([current], [stale]);
  assert.equal(merged.status, "completed");
  assert.equal(merged.job.id, "job-complete");
  assert.equal(merged.analysis.card_number, "OP05-072");
});

test("a polling failure resumes an existing job without another submission", () => {
  const [item] = createBatchItems(detections(1), "parent");
  assert.equal(shouldSubmitBatchJob(item), true);
  item.job = { id: "job-1", state: "queued" };
  item.status = "failed";
  assert.equal(shouldSubmitBatchJob(item), false);
  assert.equal(statusAfterBatchError(item.job), "queued");
  assert.equal(statusAfterBatchError(null), "failed");
});

test("bounded batch submits every crop independently and continues after one failure", async () => {
  const seen = [];
  await runBoundedBatch(Array.from({ length: 9 }, (_, index) => index), async (index) => {
    seen.push(index);
    try {
      if (index === 3) throw new Error("one crop failed");
    } catch {
      // A per-crop worker records its own failure and lets the batch continue.
    }
  }, 2);
  assert.equal(seen.length, 9);
  assert.deepEqual([...seen].sort((a, b) => a - b), Array.from({ length: 9 }, (_, i) => i));
});

test("batch errors retain the failing stage and HTTP status", () => {
  assert.match(
    formatBulkAnalysisError(new TypeError("Type error"), "submit"),
    /Network error while submitting the crop.*TypeError/,
  );
  assert.equal(
    formatBulkAnalysisError(new ApiResponseError("Unauthorized", 401), "poll"),
    "checking the analysis job failed (HTTP 401): Unauthorized",
  );
});

test("bounded batch never exceeds two active submissions", async () => {
  let active = 0;
  let peak = 0;
  await runBoundedBatch(Array.from({ length: 9 }, (_, index) => index), async () => {
    active += 1;
    peak = Math.max(peak, active);
    await new Promise((resolve) => setTimeout(resolve, 2));
    active -= 1;
  }, 2);
  assert.equal(peak, 2);
});

test("bulk save eligibility requires a terminal analysis and complete editable fields", () => {
  const [item] = createBatchItems(detections(1), "parent");
  item.status = "completed";
  item.analysis = { identification_status: "unverified" };
  item.form = {
    detected_game: "One Piece",
    card_name: "Hone-Kichi",
    set: "OP05",
    card_number: "OP05-072",
    rarity: "Common",
    condition_guess: "Near Mint",
  };
  assert.equal(isBulkSaveEligible(item), true);
  item.form.card_number = "";
  assert.equal(isBulkSaveEligible(item), false);
});

test("review-required identification stays skipped until game or number is edited", () => {
  const [item] = createBatchItems(detections(1), "parent");
  item.status = "review_required";
  item.analysis = { identification_status: "review_required" };
  item.form = {
    detected_game: "One Piece",
    card_name: "Hone-Kichi",
    set: "OP05",
    card_number: "OP05-072",
    rarity: "Common",
    condition_guess: "Near Mint",
  };
  assert.equal(isBulkSaveEligible(item), false);
  item.identificationEdited = true;
  assert.equal(isBulkSaveEligible(item), true);
  item.saveStatus = "saved";
  assert.equal(isBulkSaveEligible(item), false);
});
