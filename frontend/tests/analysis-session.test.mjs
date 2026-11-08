import assert from "node:assert/strict";
import test from "node:test";

import { AnalysisSession } from "../lib/analysis-session.ts";

function image(content = "a") {
  return new File([content], "card.png", { type: "image/png", lastModified: 1 });
}

test("save captures the exact analyzed file and result", () => {
  const session = new AnalysisSession();
  const file = image();
  const result = { card_name: "Card A" };
  session.select(file);
  const request = session.begin();
  assert.equal(session.complete(request, result), true);
  assert.equal(session.forSave().file, file);
  assert.equal(session.forSave().result, result);
});

test("late analysis cannot replace a newer image even with identical metadata", async () => {
  const session = new AnalysisSession();
  session.select(image("a"));
  const first = session.begin();
  let resolve;
  const pending = new Promise((done) => { resolve = done; });
  const completion = pending.then((result) => session.complete(first, result));
  session.select(image("b"));
  const second = session.begin();
  session.complete(second, "new result");
  resolve("old result");
  assert.equal(await completion, false);
  assert.equal(session.forSave().result, "new result");
  assert.equal(session.isCurrent(first), false);
});

test("changing or rejecting an image invalidates completed results immediately", () => {
  const session = new AnalysisSession();
  const file = image();
  session.select(file);
  const request = session.begin();
  session.complete(request, "result");
  session.select(null);
  assert.equal(session.forSave(), null);
  assert.equal(session.begin(), null);
  session.select(file);
  assert.equal(session.complete(request, "late result"), false);
});

test("a newer analysis supersedes earlier success and error callbacks", () => {
  const session = new AnalysisSession();
  session.select(image());
  const first = session.begin();
  const second = session.begin();
  assert.equal(session.isCurrent(first), false);
  assert.equal(session.complete(first, "old"), false);
  assert.equal(session.forSave(), null);
  assert.equal(session.complete(second, "new"), true);
});

test("changing selection during save preserves its payload but invalidates its UI feedback", () => {
  const session = new AnalysisSession();
  const file = image();
  session.select(file);
  session.complete(session.begin(), "original");
  const saving = session.forSave();
  session.select(image("b"));
  assert.equal(saving.file, file);
  assert.equal(saving.result, "original");
  assert.equal(session.isCurrent(saving), false);
  assert.equal(session.forSave(), null);
});
