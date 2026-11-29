-- Felix's original suggestion is retained independently of seller-confirmed condition.
-- Existing cards remain valid with a NULL assessment. Existing cards RLS applies.
alter table public.cards
  add column if not exists condition_assessment jsonb;

alter table public.cards
  add constraint cards_condition_assessment_object
  check (condition_assessment is null or jsonb_typeof(condition_assessment) = 'object');
