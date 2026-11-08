import assert from "node:assert/strict";
import test from "node:test";

import { BulkCropSession } from "../lib/bulk-crop-session.ts";

function file(name, content) {
  return new File([content], name, { type: "image/jpeg", lastModified: 1 });
}

function analyzed(session, parent, index, crop, result = `result-${index}`) {
  session.selectParent(parent);
  assert.equal(session.selectCrop(parent, index, crop), true);
  const request = session.beginAnalysis();
  assert.ok(request);
  assert.equal(session.completeAnalysis(request, result), true);
  return request;
}

test("save request keeps the exact parent, crop, index, and reviewed result", () => {
  const session = new BulkCropSession();
  const parent = file("sheet.jpg", "parent");
  const crop = file("crop-2.jpg", "crop-two");
  analyzed(session, parent, 2, crop, "ai-result");
  const save = session.beginSave("reviewed-result");
  assert.equal(save.parentFile, parent);
  assert.equal(save.cropFile, crop);
  assert.equal(save.cropIndex, 2);
  assert.equal(save.result, "reviewed-result");
});

test("changing crop rejects late analysis and prevents stale saving", () => {
  const session = new BulkCropSession();
  const parent = file("sheet.jpg", "parent");
  const firstCrop = file("crop-0.jpg", "zero");
  const secondCrop = file("crop-1.jpg", "one");
  session.selectParent(parent);
  session.selectCrop(parent, 0, firstCrop);
  const first = session.beginAnalysis();
  session.selectCrop(parent, 1, secondCrop);
  assert.equal(session.completeAnalysis(first, "stale"), false);
  assert.equal(session.beginSave("stale"), null);
});

test("changing the parent image rejects late analysis even with matching metadata", () => {
  const session = new BulkCropSession();
  const firstParent = file("sheet.jpg", "first");
  const secondParent = file("sheet.jpg", "other");
  const crop = file("crop.jpg", "crop");
  session.selectParent(firstParent);
  session.selectCrop(firstParent, 0, crop);
  const request = session.beginAnalysis();
  session.selectParent(secondParent);
  assert.equal(session.completeAnalysis(request, "stale"), false);
  assert.equal(session.selectCrop(firstParent, 0, crop), false);
});

test("overlapping analyses accept only the newest request", () => {
  const session = new BulkCropSession();
  const parent = file("sheet.jpg", "parent");
  const crop = file("crop.jpg", "crop");
  session.selectParent(parent);
  session.selectCrop(parent, 0, crop);
  const first = session.beginAnalysis();
  const second = session.beginAnalysis();
  assert.equal(session.completeAnalysis(first, "old"), false);
  assert.equal(session.completeAnalysis(second, "new"), true);
  assert.equal(session.beginSave("reviewed").result, "reviewed");
});

test("duplicate save submissions are blocked until an API failure permits retry", () => {
  const session = new BulkCropSession();
  const parent = file("sheet.jpg", "parent");
  const crop = file("crop.jpg", "crop");
  analyzed(session, parent, 0, crop);
  const first = session.beginSave("reviewed");
  assert.ok(first);
  assert.equal(session.beginSave("duplicate"), null);
  assert.equal(session.failSave(first), true);
  const retry = session.beginSave("reviewed-after-error");
  assert.ok(retry);
  assert.notEqual(retry.saveRevision, first.saveRevision);
  assert.equal(session.completeSave(retry), true);
  assert.equal(session.beginSave("saved-twice"), null);
});

test("crop change during API save suppresses stale success and failure feedback", () => {
  const session = new BulkCropSession();
  const parent = file("sheet.jpg", "parent");
  analyzed(session, parent, 0, file("crop-0.jpg", "zero"));
  const save = session.beginSave("reviewed");
  session.selectCrop(parent, 1, file("crop-1.jpg", "one"));
  assert.equal(session.completeSave(save), false);
  assert.equal(session.failSave(save), false);
});
