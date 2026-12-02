-- Run once in the Supabase SQL editor for the RBF production project.
-- Creates the submission table, an append-only audit log, and server-side rules.

create extension if not exists pgcrypto;

create table if not exists public.daily_production (
  record_id      uuid primary key default gen_random_uuid(),
  farm           text not null default 'RBF',
  work_date      date not null,
  employee_code  text not null,
  feed_lbs       numeric(10,2) not null check (feed_lbs >= 0),
  chicks_died    integer not null check (chicks_died >= 0),
  eggs_collected integer not null check (eggs_collected >= 0),
  hours_worked   numeric(6,2) not null check (hours_worked >= 0),
  version        integer not null default 1 check (version >= 1),
  updated_at     timestamptz not null default now(),
  constraint daily_production_person_day unique (work_date, employee_code)
);

create index if not exists daily_production_updated_at_idx
  on public.daily_production (updated_at);

-- Append-only: written only by the trigger below.
create table if not exists public.production_audit (
  event_id    uuid primary key default gen_random_uuid(),
  event_at    timestamptz not null default now(),
  record_id   uuid not null,
  action      text not null check (action in ('insert', 'update')),
  actor       text,
  old_values  jsonb,
  new_values  jsonb
);

create index if not exists production_audit_event_at_idx
  on public.production_audit (event_at);

-- Reject out-of-order edits and stamp the server time for the bridge.
create or replace function public.guard_production_version()
returns trigger
language plpgsql
as $$
begin
  if new.version < old.version then
    raise exception 'stale submission version for record %', old.record_id;
  end if;
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists daily_production_version_guard on public.daily_production;
create trigger daily_production_version_guard
before update on public.daily_production
for each row execute function public.guard_production_version();

-- Capture every create and edit, with actor and old/new values.
-- SECURITY DEFINER so the anon role cannot write to the audit table directly.
create or replace function public.log_production_change()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.production_audit (record_id, action, actor, old_values, new_values)
  values (
    new.record_id,
    case when tg_op = 'INSERT' then 'insert' else 'update' end,
    new.employee_code,
    case when tg_op = 'INSERT' then null else to_jsonb(old) end,
    to_jsonb(new)
  );
  return new;
end;
$$;

drop trigger if exists daily_production_audit on public.daily_production;
create trigger daily_production_audit
after insert or update on public.daily_production
for each row execute function public.log_production_change();

-- Access: the phone may submit and correct rows; the bridge may read both tables.
alter table public.daily_production enable row level security;
alter table public.production_audit  enable row level security;

grant usage on schema public to anon;
grant select, insert, update on public.daily_production to anon;
grant select on public.production_audit to anon;
revoke delete on public.daily_production from anon;

drop policy if exists "anon submit production" on public.daily_production;
create policy "anon submit production" on public.daily_production
  for insert to anon with check (true);

drop policy if exists "anon correct production" on public.daily_production;
create policy "anon correct production" on public.daily_production
  for update to anon using (true) with check (true);

drop policy if exists "anon read production audit" on public.production_audit;
create policy "anon read production audit" on public.production_audit
  for select to anon using (true);
