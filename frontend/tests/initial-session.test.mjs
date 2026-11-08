import assert from "node:assert/strict";
import test from "node:test";

import { readInitialSession } from "../lib/supabase/initial-session.ts";

test("returns the initial session", async () => {
  const session = { user: { email: "collector@example.com" } };

  assert.equal(
    await readInitialSession(async () => ({ data: { session }, error: null })),
    session,
  );
});

test("returns null when signed out", async () => {
  assert.equal(
    await readInitialSession(async () => ({ data: { session: null }, error: null })),
    null,
  );
});

test("rejects an auth error instead of leaving initialization pending", async () => {
  await assert.rejects(
    readInitialSession(async () => ({
      data: { session: null },
      error: { message: "Failed to fetch" },
    })),
    /Unable to check Supabase session: Failed to fetch/,
  );
});

test("times out an unresolved session read", async () => {
  await assert.rejects(
    readInitialSession(() => new Promise(() => {}), 10),
    /Session check timed out/,
  );
});
