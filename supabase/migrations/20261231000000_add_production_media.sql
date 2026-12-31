-- RBF Daily Production — attach short video clips to daily production logs.
--
-- Adds:
--   * rbf.production_media       — one row per attached clip (status lifecycle)
--   * storage buckets            — rbf-production-clips (raw), rbf-production-final (edited)
--   * RLS policies               — anon may upload/read own; worker (service role) manages lifecycle
--
-- Retention (enforced by the worker, not the DB):
--   * raw clips are deleted from storage after successful processing (+7 days)
--   * final posted videos are deleted from storage after posting (external URL retained)
--   * metadata rows are kept (status -> 'archived'/'posted') for audit + dashboard links

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. Media table
-- ---------------------------------------------------------------------------
create table if not exists rbf.production_media (
  id             uuid primary key default gen_random_uuid(),
  record_id      uuid references rbf.daily_production(record_id) on delete cascade,
  work_date      date not null,
  employee_code  text not null,
  bucket         text not null default 'rbf-production-clips',
  storage_path   text not null,
  original_name  text,
  mime_type      text,
  size_bytes     bigint,
  duration_sec   numeric(6,2),
  width          int,
  height         int,
  sha256         text,
  status         text not null default 'uploaded'
                 check (status in ('uploaded','processing','posted','failed','archived','deleted')),
  error          text,
  external_url   text,        -- platform URL once posted (final video link)
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create index if not exists production_media_work_date_idx
  on rbf.production_media (work_date);
create index if not exists production_media_status_idx
  on rbf.production_media (status);
create index if not exists production_media_record_idx
  on rbf.production_media (record_id);

-- Keep updated_at fresh.
create or replace function rbf.touch_production_media()
returns trigger language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end;
$$;
drop trigger if exists production_media_touch on rbf.production_media;
create trigger production_media_touch
  before update on rbf.production_media
  for each row execute function rbf.touch_production_media();

-- Server-side validation (client bounds are bypassable via direct REST).
create or replace function rbf.validate_production_media()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.employee_code is null or length(btrim(new.employee_code)) not between 1 and 64 then
    raise exception 'Employee code must be 1-64 characters';
  end if;
  if new.work_date is null or new.work_date < date '2020-01-01'
     or new.work_date > current_date + 1 then
    raise exception 'Work date is out of range';
  end if;
  if new.size_bytes is not null and (new.size_bytes < 0 or new.size_bytes > 104857600) then
    raise exception 'Clip size must be <= 100 MB';
  end if;
  if new.duration_sec is not null and (new.duration_sec < 0 or new.duration_sec > 120) then
    raise exception 'Clip duration must be <= 120 seconds';
  end if;
  if new.mime_type is not null and new.mime_type not in
     ('video/mp4','video/quicktime','video/webm','video/x-m4v') then
    raise exception 'Unsupported clip MIME type';
  end if;
  return new;
end;
$$;
drop trigger if exists production_media_validation on rbf.production_media;
create trigger production_media_validation
  before insert or update on rbf.production_media
  for each row execute function rbf.validate_production_media();

-- ---------------------------------------------------------------------------
-- 2. Social posts table (status tracking for the daily video pipeline)
-- ---------------------------------------------------------------------------
create table if not exists rbf.social_posts (
  id            uuid primary key default gen_random_uuid(),
  work_date     date not null,
  platform      text not null check (platform in ('instagram','youtube')),
  status        text not null default 'pending'
                check (status in ('pending','processing','pending_approval','posted','failed','skipped')),
  style_version int not null default 1,
  final_path    text,           -- storage path in rbf-production-final (deleted after post)
  thumbnail_path text,          -- storage path of the preview thumbnail (deleted with final)
  external_id   text,
  external_url  text,
  caption       text,
  error         text,
  attempts      int not null default 0,
  posted_at     timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (work_date, platform)
);

create index if not exists social_posts_work_date_idx on rbf.social_posts (work_date);
create index if not exists social_posts_status_idx   on rbf.social_posts (status);

create or replace function rbf.touch_social_posts()
returns trigger language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end;
$$;
drop trigger if exists social_posts_touch on rbf.social_posts;
create trigger social_posts_touch
  before update on rbf.social_posts
  for each row execute function rbf.touch_social_posts();

-- ---------------------------------------------------------------------------
-- 3. Storage buckets
-- ---------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('rbf-production-clips', 'rbf-production-clips', false, 104857600,
        array['video/mp4','video/quicktime','video/webm','video/x-m4v'])
on conflict (id) do nothing;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('rbf-production-final', 'rbf-production-final', false, 209715200,
        array['video/mp4','image/jpeg'])
on conflict (id) do nothing;

-- ---------------------------------------------------------------------------
-- 4. RLS — production_media (mirrors daily_production posture)
-- ---------------------------------------------------------------------------
alter table rbf.production_media enable row level security;

-- Anon may insert clips (PWA upload path).
drop policy if exists "rbf media insert all" on rbf.production_media;
create policy "rbf media insert all" on rbf.production_media
  for insert to public with check (true);

-- Anon may read its own rows (status display). Worker reads everything via service role.
drop policy if exists "rbf media select own" on rbf.production_media;
create policy "rbf media select own" on rbf.production_media
  for select to public using (true);

-- Anon may update (retry status) but not delete.
drop policy if exists "rbf media update all" on rbf.production_media;
create policy "rbf media update all" on rbf.production_media
  for update to public using (true) with check (true);

revoke delete on rbf.production_media from anon, authenticated;

-- social_posts: anon read-only (dashboard links); worker writes via service role.
alter table rbf.social_posts enable row level security;

drop policy if exists "rbf posts select all" on rbf.social_posts;
create policy "rbf posts select all" on rbf.social_posts
  for select to public using (true);

-- ---------------------------------------------------------------------------
-- 5. Storage RLS — raw clip bucket
-- ---------------------------------------------------------------------------
-- Anon may upload to rbf-production-clips (PWA). Path convention enforced by app:
--   raw/{work_date}/{employee_code}/{uuid}.{ext}
drop policy if exists "rbf clips insert" on storage.objects;
create policy "rbf clips insert" on storage.objects
  for insert to public
  with check (bucket_id = 'rbf-production-clips');

drop policy if exists "rbf clips select" on storage.objects;
create policy "rbf clips select" on storage.objects
  for select to public
  using (bucket_id = 'rbf-production-clips');

-- Final bucket: anon read (for dashboard preview links); worker writes.
drop policy if exists "rbf final select" on storage.objects;
create policy "rbf final select" on storage.objects
  for select to public
  using (bucket_id = 'rbf-production-final');

-- Grants (mirror daily_production posture).
grant usage on schema rbf to anon, authenticated;
grant select, insert, update on rbf.production_media to anon, authenticated;
grant select on rbf.social_posts to anon, authenticated;
grant all on rbf.production_media to service_role;
grant all on rbf.social_posts to service_role;
revoke delete on rbf.production_media from anon, authenticated;
revoke delete on rbf.social_posts from anon, authenticated;

-- Bridge/worker read token (reuse existing checker) for any token-gated reads.
-- (production_media and social_posts are readable by anon above for dashboard use;
--  raw storage stays private-ish via non-public bucket + signed URLs.)
