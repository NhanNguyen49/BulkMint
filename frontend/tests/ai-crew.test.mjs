import assert from "node:assert/strict";
import test from "node:test";

import {
  crewStateLabel, felixCrewState, hasValidFelixAssessment,
  identificationCrewState, mapJobStateToCrewState, rocketCrewState,
} from "../lib/ai-crew.ts";

const analysis = {
  detected_game: "One Piece", card_name: "Luffy", set: "Romance Dawn",
  card_number: "OP01-001", rarity: "Rare", condition_guess: "Lightly Played",
  condition_assessment: {
    category: "Near Mint", confidence: "low", evidence: "Visible front edge wear; back not shown.",
    model_version: "mock-local/v2", assessed_at: "2026-11-29T12:00:00Z",
  },
};

test("maps real durable job states to crew states", () => {
  assert.equal(mapJobStateToCrewState(null), "idle");
  assert.equal(mapJobStateToCrewState("queued"), "active");
  assert.equal(mapJobStateToCrewState("running"), "active");
  assert.equal(mapJobStateToCrewState("completed"), "completed");
  assert.equal(mapJobStateToCrewState("review_required"), "review");
  assert.equal(mapJobStateToCrewState("failed"), "failed");
});

test("Ollie and Felix share active vision work, then validate their own results", () => {
  assert.equal(identificationCrewState("running", null), "active");
  assert.equal(felixCrewState("running", null), "active");
  assert.equal(identificationCrewState("completed", analysis), "completed");
  assert.equal(felixCrewState("completed", analysis), "completed");
  assert.equal(identificationCrewState("completed", null), "failed");
  assert.equal(felixCrewState("completed", { ...analysis, condition_assessment: null }), "review");
  assert.equal(felixCrewState("failed", null), "failed");
  assert.equal(identificationCrewState("review_required", analysis), "review");
  assert.equal(hasValidFelixAssessment(analysis), true);
  assert.equal(hasValidFelixAssessment({ ...analysis, condition_assessment: { ...analysis.condition_assessment, confidence: "unscored" } }), false);
});

test("Rocket only completes when provider market research returns a valid quote", () => {
  assert.equal(rocketCrewState(null), "idle");
  assert.equal(rocketCrewState(null, true), "active");
  assert.equal(rocketCrewState("unconfigured"), "unavailable");
  assert.equal(rocketCrewState("available"), "completed");
  assert.equal(rocketCrewState("ambiguous"), "review");
  assert.equal(rocketCrewState("provider_error"), "failed");
  assert.equal(crewStateLabel("review"), "Review needed");
});

test("unavailable capabilities never appear active", () => {
  assert.equal(mapJobStateToCrewState("running", false), "unavailable");
  assert.equal(crewStateLabel("unavailable"), "Unavailable");
});

test("failed jobs have an explicit attention label", () => {
  assert.equal(crewStateLabel("failed"), "Needs attention");
});
