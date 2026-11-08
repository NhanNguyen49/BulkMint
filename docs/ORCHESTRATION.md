# Identification orchestration

BulkMint now exposes a minimal authenticated orchestration path at
`POST /analysis-jobs` and `GET /analysis-jobs/{job_id}`.

The first workflow is `identification`. The orchestrator delegates to the
existing `CardAnalysisService`; it does not contain a second OpenAI prompt or
client. Structured analysis results retain the existing identification
consistency status and warnings, including `review_required`. A second
`listing_draft` workflow now loads an owner-scoped saved card, rechecks its
identification consistency, delegates generation to `ListingGenerationService`,
and persists one review-only draft linked to the job. Neither workflow
publishes anything or silently creates inventory.

Jobs are executed synchronously in FastAPI's thread pool and persisted through
the existing owner-scoped `analysis_jobs` table. A caller must provide an
`Idempotency-Key` header. Repeating a key returns the original terminal result
without another provider call; a pending or running row is returned as `202`.
Provider and listing failures are stored as controlled failed jobs with a
retryability classification. A draft is written before the job is finalized;
if finalization or audit persistence fails, repeating the same key returns the
failed job and does not generate a second draft. The current API does not retry
a terminal failure under the same key; a new key represents a new attempt.

The existing migration supports lifecycle states, structured JSON results,
errors, attempt counts, timestamps, and owner-scoped idempotency. The additive
`20260706000100_analysis_job_workflow.sql` migration adds the workflow
discriminator required for listing jobs. Uploaded input
bytes are held only for the request and are not persisted because the existing
image-storage contract requires a saved card association. Persisted input-image
linkage is a later workflow concern.

`POST /analyze-card` remains backward compatible and continues to use its
existing synchronous service path. Listing generation, Bulk Scan saving, and
human approval remain separate steps.
