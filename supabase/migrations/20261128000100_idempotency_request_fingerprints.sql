begin;

-- Nullable columns keep historical jobs and cards readable. A legacy key with
-- no fingerprint cannot be safely reused for a new request.
alter table public.analysis_jobs
  add column if not exists request_sha256 text;
alter table public.cards
  add column if not exists save_request_sha256 text;

alter table public.analysis_jobs
  add constraint analysis_jobs_request_sha256_check
  check (request_sha256 is null or request_sha256 ~ '^[0-9a-f]{64}$');
alter table public.cards
  add constraint cards_save_request_sha256_check
  check (save_request_sha256 is null or save_request_sha256 ~ '^[0-9a-f]{64}$');

commit;
