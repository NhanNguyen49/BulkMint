-- PROPOSAL ONLY: verify the deployed schema before applying remotely.
-- Adds the discriminator required for coordinated identification and listing jobs.

begin;

alter table public.analysis_jobs
  add column workflow text not null default 'identification',
  add constraint analysis_jobs_workflow_check
  check (workflow in ('identification', 'listing_draft'));

create index analysis_jobs_owner_workflow_created_at_idx
  on public.analysis_jobs (owner_id, workflow, created_at desc);

comment on column public.analysis_jobs.workflow is
  'Deterministic workflow executed by the orchestration API.';

commit;
