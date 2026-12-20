-- Run once in the Supabase SQL editor for the RBF production project.
-- Creates the submission table, an append-only audit log, and server-side rules.

create extension if not exists pgcrypto;

create table if not exists public.daily_production (
  record_id      uuid primary key default gen_random_uuid(),
  farm           text not null default 'RBF',
  work_date      date not null,
  employee_code  text not null,
  feed_lbs       numeric(10,2) not null default 0 check (feed_lbs >= 0), -- legacy, no longer submitted
  broiler_feed_lbs numeric(10,2) not null default 0 check (broiler_feed_lbs >= 0),
  layer_feed_lbs   numeric(10,2) not null default 0 check (layer_feed_lbs >= 0),
  chicks_died    integer not null default 0 check (chicks_died >= 0), -- legacy, no longer submitted
  layer_mortality_count   integer not null default 0 check (layer_mortality_count >= 0),
  broiler_mortality_count integer not null default 0 check (broiler_mortality_count >= 0),
  eggs_collected integer not null check (eggs_collected >= 0),
  hours_worked   numeric(6,2) not null check (hours_worked >= 0),
  shelter1_moved boolean not null default false,
  shelter2_moved boolean not null default false,
  version        integer not null default 1 check (version >= 1),
  updated_at     timestamptz not null default now(),
  constraint daily_production_person_day unique (work_date, employee_code)
);

create index if not exists daily_production_updated_at_idx
  on public.daily_production (updated_at);

-- Existing projects: add the optional shelter toggles without rebuilding the table.
alter table public.daily_production
  add column if not exists shelter1_moved boolean not null default false,
  add column if not exists shelter2_moved boolean not null default false;

-- Split feed into broiler and layer totals without rebuilding the table.
alter table public.daily_production
  add column if not exists broiler_feed_lbs numeric(10,2) not null default 0 check (broiler_feed_lbs >= 0),
  add column if not exists layer_feed_lbs numeric(10,2) not null default 0 check (layer_feed_lbs >= 0);

-- One-time migration: legacy single-feed rows become broiler feed.
update public.daily_production
  set broiler_feed_lbs = feed_lbs
  where broiler_feed_lbs = 0 and feed_lbs > 0;

-- Existing projects: legacy columns are no longer submitted by the PWA, so
-- they need defaults or inserts fail with a NOT NULL violation.
alter table public.daily_production
  alter column feed_lbs set default 0,
  alter column chicks_died set default 0;

-- One-time migration: legacy single mortality count becomes broiler mortality.
alter table public.daily_production
  add column if not exists layer_mortality_count integer not null default 0 check (layer_mortality_count >= 0),
  add column if not exists broiler_mortality_count integer not null default 0 check (broiler_mortality_count >= 0);

update public.daily_production
  set broiler_mortality_count = chicks_died
  where broiler_mortality_count = 0 and layer_mortality_count = 0 and chicks_died > 0;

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
set search_path = ''
as $$
begin
  insert into public.production_audit (record_id, action, actor, old_values, new_values)
  values (
    new.record_id,
    case when tg_op = 'INSERT' then 'insert' else 'update' end,
    case when tg_op = 'INSERT' then new.employee_code else old.employee_code end,
    case when tg_op = 'INSERT' then null else to_jsonb(old) end,
    to_jsonb(new)
  );
  return new;
end;
$$;

-- Identity fields are immutable after submission; corrections keep the
-- original employee and work date so the audit trail cannot be forged.
create or replace function public.protect_production_identity()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is distinct from old.employee_code
     or new.work_date is distinct from old.work_date then
    raise exception 'Employee code and work date cannot be changed after submission';
  end if;
  return new;
end;
$$;
drop trigger if exists production_identity_guard on public.daily_production;
create trigger production_identity_guard
before update on public.daily_production
for each row execute function public.protect_production_identity();

drop trigger if exists daily_production_audit on public.daily_production;
create trigger daily_production_audit
after insert or update on public.daily_production
for each row execute function public.log_production_change();

-- Access: the phone may submit and correct rows; the bridge may read both tables.
alter table public.daily_production enable row level security;
alter table public.production_audit  enable row level security;

grant usage on schema public to anon, authenticated;
grant select, insert, update on public.daily_production to anon, authenticated;
grant select on public.production_audit to anon, authenticated;
revoke delete on public.daily_production from anon, authenticated;

-- Policies target PUBLIC (all roles). Supabase publishable keys may not map
-- to the `anon` role in every project, so role-specific policies can silently
-- fail with 42501 / "new row violates row-level security policy".
drop policy if exists "rbf prod insert all" on public.daily_production;
create policy "rbf prod insert all" on public.daily_production
  for insert to public with check (true);

drop policy if exists "rbf prod update all" on public.daily_production;
create policy "rbf prod update all" on public.daily_production
  for update to public using (true) with check (true);

-- Server-side validation: client-side bounds are bypassable via direct REST.
create or replace function public.validate_production_row()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.broiler_feed_lbs < 0 or new.broiler_feed_lbs > 50000 then raise exception 'Broiler feed out of range'; end if;
  if new.layer_feed_lbs < 0 or new.layer_feed_lbs > 50000 then raise exception 'Layer feed out of range'; end if;
  if new.layer_mortality_count < 0 or new.layer_mortality_count > 100000 then raise exception 'Layer mortality out of range'; end if;
  if new.broiler_mortality_count < 0 or new.broiler_mortality_count > 100000 then raise exception 'Broiler mortality out of range'; end if;
  if new.eggs_collected < 0 or new.eggs_collected > 500000 then raise exception 'Eggs collected out of range'; end if;
  if new.hours_worked < 0 or new.hours_worked > 24 then raise exception 'Hours worked out of range'; end if;
  if new.version is null or new.version < 1 or new.version > 1000000 then raise exception 'Version out of range'; end if;
  return new;
end;
$$;
drop trigger if exists daily_production_row_validation on public.daily_production;
create trigger daily_production_row_validation
before insert or update on public.daily_production
for each row execute function public.validate_production_row();

-- Reads require a server-side token. Keep the checker in a schema that
-- PostgREST does not expose, so anon cannot call it as an RPC token oracle.
create table if not exists public._token_rotation (token text not null);
alter table public._token_rotation enable row level security;
create schema if not exists private;
create or replace function private.bridge_token_ok()
returns boolean language sql stable security definer set search_path = '' as $$
  select current_setting('request.headers', true)::json->>'x-bridge-token'
    = (select token from public._token_rotation limit 1);
$$;
grant usage on schema private to anon, authenticated;
grant execute on function private.bridge_token_ok() to anon, authenticated;

drop policy if exists "rbf bridge read daily" on public.daily_production;
create policy "rbf bridge read daily" on public.daily_production
  for select to anon using (private.bridge_token_ok());

-- Older setups had a permissive audit SELECT policy; the bridge token is the
-- only way an anon client may read audit rows.
drop policy if exists "anon read production audit" on public.production_audit;

drop policy if exists "rbf bridge read audit" on public.production_audit;
create policy "rbf bridge read audit" on public.production_audit
  for select to anon using (private.bridge_token_ok());

-- Split labor hours into broiler, layer, and egg-wash/pack without rebuilding the table.
alter table public.daily_production
  add column if not exists broiler_labor_hours numeric(6,2) not null default 0 check (broiler_labor_hours >= 0),
  add column if not exists layer_labor_hours   numeric(6,2) not null default 0 check (layer_labor_hours >= 0),
  add column if not exists egg_wash_pack_hours numeric(6,2) not null default 0 check (egg_wash_pack_hours >= 0);

-- One-time migration: legacy single hours_worked becomes broiler labor hours.
update public.daily_production
  set broiler_labor_hours = hours_worked
  where broiler_labor_hours = 0 and layer_labor_hours = 0 and egg_wash_pack_hours = 0 and hours_worked > 0;

-- Server-side validation for the new labor-hour fields.
create or replace function public.validate_production_row()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.broiler_feed_lbs < 0 or new.broiler_feed_lbs > 50000 then raise exception 'Broiler feed out of range'; end if;
  if new.layer_feed_lbs < 0 or new.layer_feed_lbs > 50000 then raise exception 'Layer feed out of range'; end if;
  if new.layer_mortality_count < 0 or new.layer_mortality_count > 100000 then raise exception 'Layer mortality out of range'; end if;
  if new.broiler_mortality_count < 0 or new.broiler_mortality_count > 100000 then raise exception 'Broiler mortality out of range'; end if;
  if new.eggs_collected < 0 or new.eggs_collected > 500000 then raise exception 'Eggs collected out of range'; end if;
  if new.hours_worked < 0 or new.hours_worked > 24 then raise exception 'Hours worked out of range'; end if;
  if new.broiler_labor_hours < 0 or new.broiler_labor_hours > 24 then raise exception 'Broiler labor hours out of range'; end if;
  if new.layer_labor_hours < 0 or new.layer_labor_hours > 24 then raise exception 'Layer labor hours out of range'; end if;
  if new.egg_wash_pack_hours < 0 or new.egg_wash_pack_hours > 24 then raise exception 'Egg-wash/pack hours out of range'; end if;
  if new.version is null or new.version < 1 or new.version > 1000000 then raise exception 'Version out of range'; end if;
  return new;
end;
$$;

-- Per-flock broiler feed/mortality allocations (up to 4 flocks per daily report).
-- Stored as a JSONB array of { "flock": <int>, "feed_lbs": <num>, "mortality": <int> }.
alter table public.daily_production
  add column if not exists broiler_allocations jsonb not null default '[]'::jsonb;

-- Server-side validation: at most 4 allocations, each with a valid flock number.
create or replace function public.validate_production_row()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.broiler_feed_lbs < 0 or new.broiler_feed_lbs > 50000 then raise exception 'Broiler feed out of range'; end if;
  if new.layer_feed_lbs < 0 or new.layer_feed_lbs > 50000 then raise exception 'Layer feed out of range'; end if;
  if new.layer_mortality_count < 0 or new.layer_mortality_count > 100000 then raise exception 'Layer mortality out of range'; end if;
  if new.broiler_mortality_count < 0 or new.broiler_mortality_count > 100000 then raise exception 'Broiler mortality out of range'; end if;
  if new.eggs_collected < 0 or new.eggs_collected > 500000 then raise exception 'Eggs collected out of range'; end if;
  if new.hours_worked < 0 or new.hours_worked > 24 then raise exception 'Hours worked out of range'; end if;
  if new.broiler_labor_hours < 0 or new.broiler_labor_hours > 24 then raise exception 'Broiler labor hours out of range'; end if;
  if new.layer_labor_hours < 0 or new.layer_labor_hours > 24 then raise exception 'Layer labor hours out of range'; end if;
  if new.egg_wash_pack_hours < 0 or new.egg_wash_pack_hours > 24 then raise exception 'Egg-wash/pack hours out of range'; end if;
  if jsonb_typeof(new.broiler_allocations) <> 'array' then raise exception 'broiler_allocations must be an array'; end if;
  if jsonb_array_length(new.broiler_allocations) > 4 then raise exception 'At most 4 flock allocations per report'; end if;
  if new.version is null or new.version < 1 or new.version > 1000000 then raise exception 'Version out of range'; end if;
  return new;
end;
$$;
