# Durable analysis worker

Phase 4.3 uses the existing Supabase/Postgres database as the queue. The API
only validates and persists an identification input image, creates a `pending`
job, and returns its id. A separate process claims jobs through the
`claim_analysis_job` RPC, holds a lease, and persists the result. Expired
leases are reclaimed by another worker; after `max_attempts` the job is marked
failed.

## Local

Apply the worker migration through the normal Supabase migration workflow
after verifying the deployed schema. With the backend virtual environment and
server credentials configured:

```sh
cd backend
uv run python analysis_worker.py
```

Use `--once` for a single claim, or `--worker-id` to provide a stable name.
The worker requires `SUPABASE_URL` and `SUPABASE_SECRET_KEY` (or the legacy
`SUPABASE_SERVICE_ROLE_KEY`). These credentials must never be exposed to the
browser.

## Deployment

Run the same backend image as a separate process/service with command
`python analysis_worker.py`; do not run it as FastAPI `BackgroundTasks` or an
in-process thread. The API service and worker must share the same Supabase
project and migration version. The worker has no cancellation endpoint yet;
stopping it lets leases expire and recovery resumes work up to the retry cap.

Input images are owner-scoped `card_images` rows under an `analysis/` path.
They are retained for job recovery and should be removed by a scheduled
retention cleanup once the deployment has verified worker operation.
