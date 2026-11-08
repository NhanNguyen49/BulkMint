-- PROPOSAL ONLY: review the deployed schema and apply through the normal
-- Supabase migration process. This migration is not applied automatically.

begin;

alter table public.analysis_jobs
  add column if not exists worker_id text,
  add column if not exists lease_expires_at timestamptz,
  add column if not exists max_attempts integer not null default 3;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'analysis_jobs_max_attempts_check'
  ) then
    alter table public.analysis_jobs
      add constraint analysis_jobs_max_attempts_check
      check (max_attempts between 1 and 10);
  end if;
end;
$$;

create index if not exists analysis_jobs_claim_idx
  on public.analysis_jobs (status, lease_expires_at, created_at)
  where status = 'pending' or status = 'running';

create or replace function public.claim_analysis_job(
  p_worker_id text,
  p_lease_seconds integer default 300
)
returns setof public.analysis_jobs
language plpgsql
security definer
set search_path = public
as $$
declare
  claimed public.analysis_jobs;
begin
  if p_worker_id is null or length(trim(p_worker_id)) = 0 then
    raise exception 'worker id is required';
  end if;
  if p_lease_seconds < 30 or p_lease_seconds > 3600 then
    raise exception 'lease duration is out of range';
  end if;

  update public.analysis_jobs
  set status = 'failed',
      error_code = 'max_attempts_exceeded',
      error_message = 'Job lease expired too many times',
      completed_at = now(),
      updated_at = now()
  where status in ('pending', 'running')
    and (status = 'pending' or lease_expires_at < now())
    and attempt_count >= max_attempts;

  with candidate as (
    select id
    from public.analysis_jobs
    where (
      status = 'pending'
      and attempt_count < max_attempts
      and (
        (workflow = 'identification' and input_image_id is not null)
        or (workflow = 'listing_draft' and card_id is not null)
      )
    )
    or (
      status = 'running'
      and lease_expires_at < now()
      and attempt_count < max_attempts
    )
    order by created_at
    for update skip locked
    limit 1
  )
  update public.analysis_jobs job
  set status = 'running',
      worker_id = p_worker_id,
      lease_expires_at = now() + make_interval(secs => p_lease_seconds),
      attempt_count = job.attempt_count + 1,
      started_at = coalesce(job.started_at, now()),
      updated_at = now()
  from candidate
  where job.id = candidate.id
  returning job.* into claimed;

  if claimed.id is not null then
    return next claimed;
  end if;
  return;
end;
$$;

revoke all on function public.claim_analysis_job(text, integer) from public;
grant execute on function public.claim_analysis_job(text, integer) to service_role;

create unique index if not exists listing_drafts_analysis_job_id_key
  on public.listing_drafts (analysis_job_id)
  where analysis_job_id is not null;

commit;
