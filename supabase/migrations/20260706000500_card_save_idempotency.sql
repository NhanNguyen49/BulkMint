begin;

alter table public.cards
  add column if not exists save_idempotency_key text;

create unique index if not exists cards_owner_save_idempotency_key
  on public.cards (owner_id, save_idempotency_key)
  where save_idempotency_key is not null;

commit;
