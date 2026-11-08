export type PollState = "queued" | "running" | "completed" | "review_required" | "failed";

export type PollJob = { state: PollState };

export function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

function sleep(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(Object.assign(new Error("Polling cancelled"), { name: "AbortError" }));
      return;
    }
    const timer = globalThis.setTimeout(resolve, milliseconds);
    signal.addEventListener(
      "abort",
      () => {
        globalThis.clearTimeout(timer);
        reject(Object.assign(new Error("Polling cancelled"), { name: "AbortError" }));
      },
      { once: true },
    );
  });
}

export async function pollJob<Job extends PollJob>(
  initial: Job,
  fetchJob: (jobId: string, signal: AbortSignal) => Promise<Job>,
  jobId: string,
  options: {
    signal: AbortSignal;
    onUpdate?: (job: Job) => void;
    maxPolls?: number;
  },
): Promise<Job> {
  const intervals = [500, 1000, 2000, 4000, 8000];
  const maxPolls = options.maxPolls ?? 20;
  let job = initial;
  options.onUpdate?.(job);
  for (let poll = 0; poll < maxPolls; poll += 1) {
    if (["completed", "review_required", "failed"].includes(job.state)) return job;
    await sleep(intervals[Math.min(poll, intervals.length - 1)], options.signal);
    job = await fetchJob(jobId, options.signal);
    options.onUpdate?.(job);
  }
  throw new Error("The worker did not complete this job within the polling window.");
}
