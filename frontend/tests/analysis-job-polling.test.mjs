import assert from "node:assert/strict";
import test from "node:test";

import { pollJob } from "../lib/analysis-job-polling.ts";

function controller() {
  return new AbortController();
}

test("polling reports queued, running, and completed transitions", async () => {
  const updates = [];
  let calls = 0;
  const result = await pollJob(
    { state: "queued" },
    async () => {
      calls += 1;
      return calls === 1 ? { state: "running" } : { state: "completed" };
    },
    "job-1",
    { signal: controller().signal, onUpdate: (job) => updates.push(job.state) },
  );

  assert.equal(result.state, "completed");
  assert.deepEqual(updates, ["queued", "running", "completed"]);
});

test("aborting polling prevents stale results after a selection change", async () => {
  const abortController = controller();
  abortController.abort();

  await assert.rejects(
    pollJob(
      { state: "queued" },
      async () => ({ state: "completed" }),
      "job-stale",
      { signal: abortController.signal },
    ),
    { name: "AbortError" },
  );
});

test("failed jobs are returned for controlled UI error handling", async () => {
  const result = await pollJob(
    { state: "failed" },
    async () => ({ state: "failed" }),
    "job-failed",
    { signal: controller().signal },
  );

  assert.equal(result.state, "failed");
});
