import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const source = new URL("../app/components/analysis-review.tsx", import.meta.url);
const compiled = ts.transpileModule(readFileSync(source, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const componentExports = {};
const localRequire = createRequire(source);
new Function("require", "exports", compiled)((id) => id === "@/lib/ai-crew"
  ? { hasValidFelixAssessment: (result) => Boolean(result.condition_assessment) }
  : localRequire(id), componentExports);

function render(overrides = {}, showSaveAction = true) {
  return renderToStaticMarkup(createElement(componentExports.AnalysisReview, {
    result: {
      detected_game: "Dragon Ball Super", card_name: "Boa Hancock",
      card_number: "OP13-051", set: "Unknown", rarity: "Unknown",
      condition_guess: "Unknown", suggested_price: "Unknown",
      ebay_title: "Unsafe generated title", ebay_description: "Unsafe generated description",
      ...overrides,
    },
    saving: false, saved: false, saveError: null, onSave() {}, showSaveAction,
  }));
}

test("conflicted analysis shows warnings, disables save, and withholds listing text", () => {
  const html = render({ identification_status: "review_required",
    validation_warnings: ["OP13-051 requires a One Piece consistency check."] });
  assert.match(html, /role="alert"/);
  assert.match(html, /Identification review required/);
  assert.match(html, /One Piece consistency check/);
  assert.match(html, /disabled=""/);
  assert.doesNotMatch(html, /Unsafe generated/);
});

test("warning alone suppresses unsafe text even if status is missing", () => {
  assert.doesNotMatch(render({ validation_warnings: ["Conflicting evidence"] }), /Unsafe generated/);
});

test("legacy responses without review fields remain renderable", () => {
  const html = render({ detected_game: "One Piece" });
  assert.match(html, /Unsafe generated title/);
  assert.doesNotMatch(html, /disabled=""/);
});

test("bulk crop review displays the same conflict without introducing a save action", () => {
  const html = render({ identification_status: "review_required" }, false);
  assert.match(html, /Identification review required/);
  assert.doesNotMatch(html, /Unsafe generated|Save to Inventory/);
});

test("review keeps Felix's original evidence separate from the seller correction", () => {
  const html = render({
    condition_guess: "Lightly Played",
    condition_assessment: {
      category: "Near Mint", confidence: "medium", evidence: "Visible edge wear.",
      model_version: "test/v2", assessed_at: "2026-11-29T12:00:00Z",
    },
  });
  assert.match(html, /Felix original suggestion: Near Mint/);
  assert.match(html, /Felix confidence: medium/);
  assert.match(html, /Evidence: Visible edge wear/);
  assert.match(html, /Lightly Played/);
});
