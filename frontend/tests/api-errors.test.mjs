import assert from "node:assert/strict";
import test from "node:test";

import {
  ApiResponseError,
  apiError,
  reportUnexpectedError,
} from "../lib/api/error-handling.ts";

test("409 validation errors preserve detail and stay out of console.error", async () => {
  const response = new Response(
    JSON.stringify({
      detail:
        "Multiple cards were detected in this image. Use Bulk Scan Beta to select and analyze one card at a time.",
    }),
    { status: 409, headers: { "content-type": "application/json" } },
  );
  const error = await apiError(response, "Unable to queue card analysis");
  const calls = [];
  const original = console.error;
  console.error = (...args) => calls.push(args);
  try {
    assert.ok(error instanceof ApiResponseError);
    assert.equal(error.status, 409);
    assert.match(error.message, /Use Bulk Scan Beta/);
    reportUnexpectedError("Card analysis error:", error);
  } finally {
    console.error = original;
  }
  assert.equal(calls.length, 0);
});

test("500 errors remain visible for unexpected failure reporting", async () => {
  const error = await apiError(
    new Response(JSON.stringify({ detail: "provider unavailable" }), {
      status: 500,
      headers: { "content-type": "application/json" },
    }),
    "Unable to queue card analysis",
  );
  const calls = [];
  const original = console.error;
  console.error = (...args) => calls.push(args);
  try {
    reportUnexpectedError("Card analysis error:", error);
  } finally {
    console.error = original;
  }
  assert.equal(calls.length, 1);
});
