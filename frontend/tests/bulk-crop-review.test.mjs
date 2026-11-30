import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const source = new URL("../app/components/bulk-crop-review.tsx", import.meta.url);
const compiled = ts.transpileModule(readFileSync(source, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const componentExports = {};
const localRequire = createRequire(source);
new Function("require", "exports", compiled)((id) => id === "@/types/cards"
  ? { SUPPORTED_GAMES: ["Pokemon", "One Piece", "Unknown"] }
  : id === "@/lib/ai-crew" ? { hasValidFelixAssessment: (result) => Boolean(result.condition_assessment) }
  : localRequire(id), componentExports);

const form = {
  detected_game: "One Piece", card_name: "Boa Hancock", set: "Unknown",
  card_number: "OP13-051", rarity: "Unknown", condition_guess: "Unknown",
};

function render(overrides = {}) {
  return renderToStaticMarkup(createElement(componentExports.BulkCropReview, {
    result: { ...form, suggested_price: "Unknown", ebay_title: "", ebay_description: "" },
    form, identificationEdited: false, saving: false, saved: false,
    saveError: null, onUpdate() {}, onSave() {}, ...overrides,
  }));
}

test("review exposes supported inventory fields and never offers a price input", () => {
  const html = render();
  for (const label of ["Game", "Card Name", "Set", "Card Number", "Rarity", "Condition Estimate"]) {
    assert.match(html, new RegExp(label));
  }
  assert.match(html, /No price is saved/);
  assert.doesNotMatch(html, /type="number"|Suggested Price/);
});

test("review-required result cannot save until game or number is edited", () => {
  const result = { ...form, identification_status: "review_required",
    validation_warnings: ["Conflicting game and number"], suggested_price: "Unknown" };
  assert.match(render({ result }), /disabled=""/);
  assert.match(render({ result }), /Edit the game or card number/);
  assert.doesNotMatch(render({ result, identificationEdited: true }), /Edit the game or card number/);
});

test("saving, success, and API failure states are explicit", () => {
  assert.match(render({ saving: true }), /Saving selected crop/);
  assert.match(render({ saved: true }), /Saved to Inventory/);
  assert.match(render({ saveError: "API unavailable" }), /role="alert"[^>]*>API unavailable/);
});

test("bulk review flags missing Felix evidence for manual review", () => {
  const html = render();
  assert.match(html, /Felix original suggestion: Unavailable/);
  assert.match(html, /Felix evidence needs manual review/);
});
