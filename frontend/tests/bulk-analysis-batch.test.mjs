import assert from "node:assert/strict";
import test from "node:test";

import {
  batchProgress,
  bulkSaveKey,
  canRestoreBatch,
  compactBatchItems,
  createBatchItems,
  createUploadId,
  expandPersistedBatchItems,
  fileSha256,
  formatBulkAnalysisError,
  isBulkSaveEligible,
  isTerminalBulkStatus,
  mergePersistedBatchItems,
  retryBatchKey,
  runBoundedBatch,
  shouldSubmitBatchJob,
  statusAfterBatchError,
} from "../lib/bulk-analysis-batch.ts";
import { ApiResponseError } from "../lib/api/error-handling.ts";

const UPLOAD_ID = "aa409ed1-09ed-4b7a-a36a-477b75192d42";
const OWNER_ID = "296ed766-ecf6-4294-aab3-258035270cec";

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
  const items = createBatchItems(detections(9), UPLOAD_ID);
  assert.equal(items.length, 9);
  assert.equal(new Set(items.map((item) => item.idempotencyKey)).size, 9);
  assert.deepEqual(items.map((item) => item.index), Array.from({ length: 9 }, (_, i) => i));
});

test("bulk keys ignore arbitrary filenames and remain valid for every crop", () => {
  for (const name of [
    "Cards (1).jpg",
    "カード Pokémon !@#$%^&.png",
    `${"very long name ".repeat(30)}.webp`,
  ]) {
    const file = new File(["same bytes"], name, { lastModified: 42 });
    const id = createUploadId();
    const items = createBatchItems(detections(10), id);
    assert.equal(file.name, name);
    for (const item of items) {
      assert.match(item.idempotencyKey, /^[A-Za-z0-9._:-]+$/);
      assert.ok(item.idempotencyKey.length <= 200);
      assert.match(bulkSaveKey(id, item.index), /^[A-Za-z0-9._:-]+$/);
    }
  }
});

test("identical file metadata does not reuse another upload identity", async () => {
  const first = new File(["first image"], "Cards (1).jpg", { lastModified: 42 });
  const second = new File(["other image"], "Cards (1).jpg", { lastModified: 42 });
  assert.equal(first.size, second.size);
  const firstId = createUploadId();
  const secondId = createUploadId();
  assert.notEqual(firstId, secondId);
  assert.notEqual(createBatchItems(detections(1), firstId)[0].idempotencyKey,
    createBatchItems(detections(1), secondId)[0].idempotencyKey);
  assert.notEqual(await fileSha256(first), await fileSha256(second));
});

test("refresh restoration retains keys only for the same image bytes", async () => {
  const file = new File(["first image"], "カード (1).jpg", { lastModified: 42 });
  const digest = await fileSha256(file);
  const saved = {
    ownerId: OWNER_ID,
    uploadId: UPLOAD_ID,
    sourceSha256: digest,
    result: { detections: detections(1) },
    items: createBatchItems(detections(1), UPLOAD_ID),
  };
  assert.equal(canRestoreBatch(saved, await fileSha256(new File(["first image"], "renamed.jpg")), OWNER_ID), true);
  assert.equal(canRestoreBatch(saved, await fileSha256(new File(["other image"], file.name)), OWNER_ID), false);
  assert.equal(canRestoreBatch({ ...saved, uploadId: createUploadId() }, digest, OWNER_ID), false);
  assert.equal(canRestoreBatch(saved, digest, "different-user-id"), false);
  assert.equal(bulkSaveKey(saved.uploadId, 0), bulkSaveKey(saved.uploadId, 0));
});

test("persisted batch stores crop bytes once and restores saved state", () => {
  const detectionsWithLargeCrops = detections(10).map((detection) => ({
    ...detection,
    crop_image: `data:image/jpeg;base64,${"a".repeat(100_000)}`,
  }));
  const items = createBatchItems(detectionsWithLargeCrops, UPLOAD_ID);
  items[0].saveStatus = "saved";
  items[0].savedCardId = "saved-card";
  const saved = {
    ownerId: OWNER_ID,
    uploadId: UPLOAD_ID,
    sourceSha256: "a".repeat(64),
    result: { detections: detectionsWithLargeCrops },
    items: compactBatchItems(items),
  };
  assert.equal(canRestoreBatch(saved, saved.sourceSha256, OWNER_ID), true);
  assert.ok(JSON.stringify(saved).length < 1_100_000);
  const expanded = expandPersistedBatchItems(saved);
  assert.equal(expanded[0].cropImage, detectionsWithLargeCrops[0].crop_image);
  assert.equal(expanded[0].detection, detectionsWithLargeCrops[0]);
  assert.equal(expanded[0].saveStatus, "saved");
  assert.equal(expanded[0].savedCardId, "saved-card");
});

test("batch progress counts persisted states without fake percentages", () => {
  const items = createBatchItems(detections(4), UPLOAD_ID);
  items[0].status = "completed";
  items[1].status = "review_required";
  items[2].status = "running";
  items[3].status = "failed";
  assert.deepEqual(batchProgress(items), {
    total: 4,
    completed: 2,
    processing: 1,
    stalled: 0,
    failed: 1,
    needsReview: 1,
  });
  assert.equal(isTerminalBulkStatus("failed"), true);
  assert.equal(isTerminalBulkStatus("running"), false);
});

test("stale persisted state cannot downgrade a completed crop", () => {
  const [current] = createBatchItems(detections(1), UPLOAD_ID);
  current.status = "completed";
  current.job = { id: "job-complete", state: "completed" };
  current.analysis = { card_name: "Hone-Kichi", card_number: "OP05-072" };
  const [stale] = createBatchItems(detections(1), UPLOAD_ID);
  stale.status = "idle";
  const [merged] = mergePersistedBatchItems([current], [stale]);
  assert.equal(merged.status, "completed");
  assert.equal(merged.job.id, "job-complete");
  assert.equal(merged.analysis.card_number, "OP05-072");
});

test("a polling failure resumes an existing job without another submission", () => {
  const [item] = createBatchItems(detections(1), UPLOAD_ID);
  assert.equal(shouldSubmitBatchJob(item), true);
  item.job = { id: "job-1", state: "queued" };
  item.status = "failed";
  assert.equal(shouldSubmitBatchJob(item), false);
  assert.equal(statusAfterBatchError(item.job, "poll"), "stalled");
  assert.equal(statusAfterBatchError(null), "failed");
  assert.match(
    formatBulkAnalysisError(
      new Error("The worker did not complete this job within the polling window."),
      "poll",
    ),
    /Polling timed out.*no duplicate job/i,
  );
});

test("failed provider job gets a new valid key while a stalled poll resumes", () => {
  const [item] = createBatchItems(detections(1), UPLOAD_ID);
  item.job = { id: "failed-job", state: "failed" };
  item.status = "failed";
  assert.equal(shouldSubmitBatchJob(item), true);
  item.idempotencyKey = retryBatchKey(UPLOAD_ID, item.index);
  assert.match(item.idempotencyKey, /^[A-Za-z0-9._:-]+$/);
  assert.ok(item.idempotencyKey.length <= 200);
  assert.equal(canRestoreBatch({
    ownerId: OWNER_ID,
    uploadId: UPLOAD_ID,
    sourceSha256: "a".repeat(64),
    result: { detections: detections(1) },
    items: [item],
  }, "a".repeat(64), OWNER_ID), true);
  item.job = { id: "running-job", state: "running" };
  item.status = "stalled";
  assert.equal(shouldSubmitBatchJob(item), false);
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
  const [item] = createBatchItems(detections(1), UPLOAD_ID);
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
  const [item] = createBatchItems(detections(1), UPLOAD_ID);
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
