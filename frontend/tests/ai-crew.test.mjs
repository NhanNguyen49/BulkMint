import assert from "node:assert/strict";
import test from "node:test";

import { crewStateLabel, mapJobStateToCrewState } from "../lib/ai-crew.ts";

test("maps real durable job states to crew states", () => {
  assert.equal(mapJobStateToCrewState(null), "idle");
  assert.equal(mapJobStateToCrewState("queued"), "active");
  assert.equal(mapJobStateToCrewState("running"), "active");
  assert.equal(mapJobStateToCrewState("completed"), "completed");
  assert.equal(mapJobStateToCrewState("review_required"), "completed");
  assert.equal(mapJobStateToCrewState("failed"), "failed");
});

test("unavailable capabilities never appear active", () => {
  assert.equal(mapJobStateToCrewState("running", false), "unavailable");
  assert.equal(crewStateLabel("unavailable"), "Coming soon");
});

test("failed jobs have an explicit attention label", () => {
  assert.equal(crewStateLabel("failed"), "Needs attention");
});
