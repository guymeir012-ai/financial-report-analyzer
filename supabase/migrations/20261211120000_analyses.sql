-- Saved analyses (roadmap task 8): one row per user and report.
--
-- Access: only a signed-in user, and only their own rows. This is enforced here, by row level
-- security, and not by the application: the app talks to this table with the user's own token and
-- holds no key that bypasses these policies.

create table public.analyses (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  ticker text not null check (ticker ~ '^[A-Z0-9.-]{1,10}$'),
  company text not null check (char_length(company) between 1 and 200),
  form text not null check (form in ('10-Q', '10-K')),
  accession text not null check (accession ~ '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'),
  report_date date,
  filing_date date,
  -- the summary page as it was shown: its view models, and the version of their layout
  snapshot_version smallint not null check (snapshot_version > 0),
  snapshot jsonb not null check (jsonb_typeof(snapshot) = 'object' and octet_length(snapshot::text) <= 300000),
  created_at timestamptz not null default now(),
  saved_at timestamptz not null default now(),
  constraint analyses_user_report_key unique (user_id, accession)
);

comment on table public.analyses is 'Saved analyses. Row level security: a user reads and writes only their own rows.';

-- the home page lists a user's latest analyses
create index analyses_user_saved_idx on public.analyses (user_id, saved_at desc);

-- ---- row level security ----

alter table public.analyses enable row level security;

revoke all on table public.analyses from public, anon, authenticated;
grant select, insert, update, delete on table public.analyses to authenticated;

create policy analyses_select_own on public.analyses
  for select to authenticated
  using ((select auth.uid()) = user_id);

create policy analyses_insert_own on public.analyses
  for insert to authenticated
  with check ((select auth.uid()) = user_id);

create policy analyses_update_own on public.analyses
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

create policy analyses_delete_own on public.analyses
  for delete to authenticated
  using ((select auth.uid()) = user_id);

-- ---- the database, not the client, decides whose row it is and when it was saved ----
-- On insert the owner is checked by the insert policy above (a row for another user is refused).
-- On update this trigger keeps the id, the owner and the creation time as they were.

create function public.analyses_stamp() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'UPDATE' then
    new.id := old.id;
    new.user_id := old.user_id;
    new.created_at := old.created_at;
  else
    new.created_at := now();
  end if;
  new.saved_at := now();
  return new;
end;
$$;

create trigger analyses_stamp
  before insert or update on public.analyses
  for each row execute function public.analyses_stamp();

-- ---- a user keeps their 50 latest analyses; older ones are removed when a new one is saved ----

create function public.analyses_prune() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  delete from public.analyses
  where id in (
    select a.id
    from public.analyses a
    where a.user_id = new.user_id
    order by a.saved_at desc, a.id
    offset 50
  );
  return null;
end;
$$;

create trigger analyses_prune
  after insert on public.analyses
  for each row execute function public.analyses_prune();

-- trigger functions are never called directly
revoke all on function public.analyses_stamp() from public, anon, authenticated;
revoke all on function public.analyses_prune() from public, anon, authenticated;
