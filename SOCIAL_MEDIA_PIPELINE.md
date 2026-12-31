# RBF Daily Production — Automated Social Media Content Pipeline (Plan)

Status: **design / proposal** — not yet implemented. Companion to `README.md`,
`dashboard/INTEGRATION.md`, and `SETUP.md`. RBF only; CPS untouched.

This document answers two questions raised for the RBF production log project:

1. Can we attach multiple short video clips to a daily production log? **Yes.**
2. Can we auto-edit those clips (per preset style) and post a daily video to
   the farm's Instagram and YouTube? **Yes, with the caveats and phased plan below.**

It also gives an accurate review of the current system the pipeline would build on.

---

## 1. Accurate review of the current RBF production log project

Source of truth for this section: `~/PROJECT_MAP.md`, `~/rbf-daily-production/README.md`,
`SETUP.md`, `bridge/README.md`, `dashboard/INTEGRATION.md`,
`supabase/migrations/20261202000000_create_production_tables.sql`,
`web/app.js`, `web/index.html`, `bridge/poll_submissions.py`,
`dashboard/production_section.py`, and `tests/test_production.py`.

### 1.1 What it is

A small, offline-first data pipeline that turns employee-reported daily farm
numbers into a section of the Rogue Branch Farm business dashboard:

```
iPhone PWA (offline queue, localStorage)
   -> Supabase self-hosted (shared stack, schema "rbf")
        tables: daily_production, production_audit
        triggers: version guard, identity protection, audit log, row validation
   -> bridge/poll_submissions.py (runs on the dev machine / dashboard watcher)
        -> bank_statements/production_daily.csv + production_audit.csv
   -> gen_dashboard.py (guarded import of production_section.py)
        -> "Daily Production" section in business_dashboard.html (Rogue only)
```

Infra (per `PROJECT_MAP.md` and `supabase-vps-infra/ARCHITECTURE.md`):
- Supabase is self-hosted on VM `f2e-01` (Iceland, 213.218.161.219), shared
  multi-tenant: `public` = CHKPS, `rbf` = RBF, `cps` = CPS, shared `auth`.
- Edge: Caddy TLS at `api.chkps.co`. RBF PWA targets it with
  `Accept-Profile: rbf` / `Content-Profile: rbf`.
- GitHub Pages hosts the static PWA; secrets injected by
  `.github/workflows/deploy-pages.yml`.
- Dashboard generation runs on the dev machine; `watch_dashboards.sh` polls
  every 5 min and calls `bridge/poll_submissions.py --once`.

### 1.2 Data model (current)

`rbf.daily_production` (one row per `(work_date, employee_code)`):
- identity: `record_id` uuid PK, `farm` (default 'RBF'), `work_date`, `employee_code`
- quantities: `broiler_feed_lbs`, `layer_feed_lbs`, `layer_mortality_count`,
  `broiler_mortality_count`, `eggs_collected`, plus legacy `feed_lbs`,
  `chicks_died`, `hours_worked`
- labor: `broiler_labor_hours`, `layer_labor_hours`, `egg_wash_pack_hours`
- misc: `shelter1_moved`, `shelter2_moved`, `broiler_allocations` (jsonb, <=4)
- versioning: `version` int, `updated_at` timestamptz, unique `(work_date, employee_code)`

`rbf.production_audit` (append-only): `event_id`, `event_at`, `record_id`,
`action` (insert/update), `actor`, `old_values`/`new_values` jsonb.

Server-side rules worth knowing for the pipeline design:
- `guard_production_version`: rejects `new.version < old.version`; stamps `updated_at`.
- `protect_production_identity`: employee_code/work_date immutable after submit.
- `validate_production_row`: bounds checks.
- RLS: anon may insert/update production rows (insert-only-ish, no delete);
  reads require `x-bridge-token` (server-side `private.bridge_token_ok()`).
- Audit reads also token-gated. No delete anywhere for anon.

### 1.3 Submission flow (current)

PWA (`web/app.js`):
- Offline-first: entries stored in `localStorage` under `rbf.dailyProduction.v1`
  (schema 1). Pending/failed retried; `MAX_AUTO_ATTEMPTS = 4`.
- Upsert via `Prefer: resolution=merge-duplicates` on
  `on_conflict=work_date,employee_code`; falls back to plain insert.
- Reconciliation re-reads server rows after ambiguous failures.
- Form captures numeric production fields + shelter moves + up to 4 flock
  allocations. No media today.

Bridge (`bridge/poll_submissions.py`):
- Rolling lookback (default 720h), idempotent merge by `record_id`/`event_id`,
  atomic CSV writes, fail-safe (no partial writes on error).

Dashboard (`dashboard/production_section.py`):
- Reads directly from Supabase (Option 3, no CSV) when creds present, else CSV.
- Computes daily aggregates + KPIs + 14-day table. HTML-escaped output.

Tests: `tests/test_production.py` (merge/version/escape/empty states) — no network.

### 1.4 What is NOT there today

- No Supabase Storage buckets or storage policies in any migration.
- No media/attachment columns or tables.
- No video processing tooling (ffmpeg is not installed on the dev machine; only
  available inside flatpak runtimes — on the VM it would need installing).
- No social-media integration of any kind (no Instagram/YouTube/Facebook/Google
  API usage anywhere in the codebase).
- No job queue / worker beyond cron + the dashboard watcher.
- No content-moderation or approval step (submissions go live immediately).

### 1.5 Constraints that shape the plan

- Self-hosted Supabase on a single small VM: 4 vCPU / ~10 GB RAM / 87 GB disk,
  ~34 GB used. Storage and processing budget is real but modest.
- RBF and CPS are strictly separated; the RBF pipeline must not touch CPS paths.
- The PWA must keep working offline; media uploads cannot be fully offline
  without IndexedDB blob storage.
- Anon key is public; all reads/writes are gated by RLS + the bridge token.
- No delete permission for anon on production rows — media lifecycle must be
  handled by a privileged worker (service role on the VM) or by scheduled
  cleanup RPCs.

---

## 2. Feasibility: attaching multiple short video clips

**Verdict: feasible, and it fits the existing architecture well.** Supabase Storage
is already part of the self-hosted stack (Storage API v1.98.7, backed by
Postgres + imgproxy). The work is additive.

### 2.1 Proposed data model

Add a new table (migration `..._add_production_media.sql`) in schema `rbf`:

```sql
create table if not exists rbf.production_media (
  id             uuid primary key default gen_random_uuid(),
  record_id      uuid references rbf.daily_production(record_id) on delete cascade,
  work_date      date not null,
  employee_code  text not null,
  bucket         text not null default 'rbf-production-clips',
  storage_path   text not null,            -- e.g. 2026-12-30/MJones/clip-<uuid>.mp4
  original_name  text,
  mime_type      text,
  size_bytes     bigint,
  duration_sec   numeric(6,2),
  width          int,
  height         int,
  sha256         text,                    -- dedup / integrity
  status         text not null default 'uploaded'
                 check (status in ('uploaded','processing','posted','failed','archived','deleted')),
  error          text,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);
create index production_media_work_date_idx on rbf.production_media(work_date);
create index production_media_status_idx     on rbf.production_media(status);
```

Rationale for a separate table (not a jsonb column on `daily_production`):
- Clips are uploaded independently of the numeric entry (often later, from the
  field), and an entry can be edited/resubmitted without re-uploading media.
- A clip belongs to an employee/day but the daily video aggregates across
  employees; querying by `work_date` is simpler with rows.
- Status lifecycle (uploaded -> processing -> posted) is per-clip and per-day,
  not per numeric row.

Storage:
- Bucket `rbf-production-clips` (private) for raw uploads.
- Bucket `rbf-production-final` (private or public-read) for edited outputs.
- Path convention: `raw/{work_date}/{employee_code}/{uuid}.{ext}` and
  `final/{work_date}/daily-{work_date}.mp4`.

RLS:
- anon may `insert` into `production_media` and upload to the raw bucket (so the
  PWA can submit), but only with a valid `work_date`/`employee_code` matching a
  production row (enforce via trigger or policy).
- anon may `select` its own rows (by employee_code) for status display.
- `update`/`delete` of media status and storage objects restricted to the
  privileged worker (service role on the VM) — anon cannot delete, matching the
  existing "no delete" posture.
- Bridge/worker reads via service role or bridge token + a read policy.

### 2.2 PWA changes

In `web/index.html` / `web/app.js`:
- Add a multi-file input:
  `<input type="file" id="clipFiles" accept="video/*" multiple capture="environment">`
  (mobile `capture` prompts the camera; users can still pick from library).
- Client-side validation before queueing:
  - allowed MIME: `video/mp4`, `video/quicktime`, `video/webm` (iPhone gives mp4/mov).
  - per-clip size cap (e.g. 75 MB) and total per entry cap (e.g. 200 MB).
  - clip count cap (e.g. 6 per entry).
  - duration cap per clip (e.g. 30 s) and total per day (hard limit 2 min).
  - Use `URL.createObjectURL` + `<video>` metadata to read duration/dimensions
    without uploading.
- Upload flow:
  - If online: upload each file to Storage via `POST /storage/v1/object/...`
    with the anon key, then insert a `production_media` row referencing the
    storage path. Attach the returned media ids to the queued production entry
    (or store them keyed by `(work_date, employee_code)`).
  - If offline: persist the `File`/`Blob` in IndexedDB (new module
    `web/media_queue.js`) keyed by a local media id, and enqueue an upload job.
    The existing retry loop (`syncQueue`) is extended to drain media uploads when
    online. Text entries keep their current offline-first behavior.
- Bump `STORAGE_KEY` schema to 2 and add a migration in `normalizeEntry` so old
  entries still load (media defaults to `[]`).
- Add progress UI and a "clips attached" indicator on recent entries.

Open question: whether clips attach to a *submission* or to a *day*. Recommendation:
store `record_id` (submission) but aggregate by `work_date` in the worker, so a
day's video can include clips from multiple employees. The PWA should make this
clear ("clips are pooled into the day's video").

### 2.3 Validation & size budget

- Daily total raw video: target <= 2 min, hard cap 3 min (reject/trim beyond).
- Per-clip: <= 30 s recommended (keeps upload + processing fast).
- Storage growth: ~50 MB/day raw if retained. VM disk has ~53 GB free. With a
  30-day raw retention and 90-day final retention, usage stays well under 5 GB.
  (See 2.5.)

### 2.4 Bridge / dashboard integration

- `bridge/poll_submissions.py`: add a `DAILY_MEDIA_FIELDS` fetch for
  `production_media` (new `production_media.csv`) OR rely on the dashboard's
  direct Supabase read (Option 3). Given the dashboard already reads production
  directly from Supabase, recommend extending `production_section.py` to also
  fetch media + post status directly, avoiding a second CSV and keeping the
  bridge focused on numeric data. This matches the existing "Option 3" path.
- `production_section.py`: add to each daily row a "Daily video" link when a
  `social_posts` row exists for that date, plus a clip count. Add a KPI card
  "Days with video".
- `FIELDS`/`_normalize_supabase_row` need the new media/post fields added only if
  denormalized; with direct fetches, add separate fetch helpers.

### 2.5 Retention (important on a 87 GB VM)

- Raw clips: delete from Storage immediately after successful processing (no
  retention). Worker performs deletion via service role.
- Final edited videos: delete from Storage immediately after successful posting
  to Instagram/YouTube (external platform URLs are the record). Nothing is kept
  on the VM beyond the processing window.
- `production_media` / `social_posts` rows are kept (metadata only) after blob
  deletion, with `status = 'archived'`/`'posted'` and `storage_path = null`.
  This preserves the audit trail and dashboard links (external URLs remain).
- Disk budget target: peak usage from this pipeline < 2 GB at any time
  (processing temp files for one day's clips + one final video).

---

## 3. Feasibility: auto-edit + post to Instagram/YouTube

**Verdict: feasible, but it is the largest piece and has external dependencies
that are not purely technical.** It requires business/creator accounts, API
approvals, and credential management. Recommend a phased rollout with a
dry-run mode before any live posting.

### 3.1 External prerequisites (must be decided by the owner)

- **Instagram:** a Professional (Business or Creator) account connected to a
  Facebook Page, plus a Facebook Developer app with Instagram Graph API access.
  Reels publishing goes through the Content Publishing API
  (`POST /{ig-user-id}/media` with `media_type=REELS`, then
  `POST /{ig-user-id}/media_publish`). Requires a long-lived access token
  (60-day, refreshable) and the account must not be restricted. Daily posting
  is within rate limits but the account must be in good standing.
- **YouTube:** a Google Cloud project with YouTube Data API v3 enabled, OAuth 2.0
  consent screen, and a channel. Uploads use the resumable upload protocol
  (`videos.insert` with `snippet` + `status`). Quota: 10,000 units/day default;
  a single upload costs ~1600 units, so ~6/day fits, but the default quota may
  need a quota-increase request for headroom. Refresh token stored securely.
- **Music/licensing:** any background music must be licensed for commercial use
  or be royalty-free (YouTube Audio Library, etc.). Auto-posting copyrighted
  audio will get flagged.
- **Consent:** footage may include employees/visitors; get written consent before
  posting identifiable people. Consider a "do not post" employee flag.

### 3.2 Editing engine

Recommend **ffmpeg** as the processing backbone (available as a system package on
the VM; not currently installed on the dev machine). A Python orchestrator
(`bridge/social_pipeline.py` or a new `worker/` module) drives ffmpeg via
subprocess. Optional higher-level libs (MoviePy) add complexity and a heavy
dependency tree; ffmpeg filtergraphs are sufficient for the described style and
are easier to audit.

Preset style guide stored as versioned JSON in the repo, e.g.
`editing/style_guide.v1.json`:

```json
{
  "version": 1,
  "target_duration_sec": { "min": 15, "max": 60 },
  "aspect_ratio": "9:16",
  "resolution": "1080x1920",
  "fps": 30,
  "codec": "libx264",
  "audio_codec": "aac",
  "video_bitrate": "6M",
  "audio_bitrate": "128k",
  "intro": { "file": "assets/intro.mp4", "duration_sec": 2 },
  "outro": { "file": "assets/outro.mp4", "duration_sec": 3 },
  "transition": { "type": "fade", "duration_sec": 0.5 },
  "lower_third": { "text": "Rogue Branch Farm — {date}", "duration_sec": 4 },
  "caption_template": "Daily production log — {date}. {eggs} eggs, {feed} lbs feed. #RogueBranchFarm #FarmLife",
  "hashtags": ["#RogueBranchFarm", "#FarmLife", "#PasturedPoultry"],
  "music_bed": { "file": "assets/bed.mp3", "volume": 0.15, "fade_out_sec": 2 },
  "watermark": { "file": "assets/logo.png", "position": "bottom-right", "opacity": 0.6 },
  "clip_normalization": { "scale": "1080:1920:force_original_aspect_ratio=decrease", "pad": true }
}
```

Editing steps per day:
1. Fetch all `production_media` rows for `work_date` with status `uploaded`,
   ordered by `created_at` (or employee).
2. Validate total raw duration <= hard cap (else fail the day with a clear error
   rather than silently truncating).
3. Download raw clips to a temp dir (service role).
4. Normalize each clip: scale/pad to 9:16, set fps, normalize audio (loudnorm),
   trim silence if configured.
5. Concatenate with crossfade transitions (ffmpeg `xfade` or concat demuxer).
6. Add intro/outro, lower-third overlay, watermark, music bed with ducking.
7. Burn in optional captions (date, egg count) — or rely on platform captions.
8. Encode final MP4.
9. Compute thumbnail (frame at ~1s or a designated cover) -> JPEG.
10. Upload final + thumbnail to `rbf-production-final`.
11. Update `social_posts` and `production_media.status`.

Idempotency: a day is processed at most once successfully; re-runs skip days
already in `posted` status unless `force=true`.

### 3.3 Posting engine

New table:

```sql
create table if not exists rbf.social_posts (
  id              uuid primary key default gen_random_uuid(),
  work_date       date not null,
  platform        text not null check (platform in ('instagram','youtube')),
  status          text not null default 'pending'
                  check (status in ('pending','processing','posted','failed','skipped')),
  style_version   int not null,
  final_path      text,            -- storage path in rbf-production-final
  external_id     text,            -- IG media id / YT video id
  external_url    text,
  caption         text,
  error           text,
  attempts        int not null default 0,
  posted_at       timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (work_date, platform)
);
```

Posting flow per platform:
- Instagram Reels: create media container (`media_type=REELS`, `video_url` pointing
  at a publicly fetchable URL or use the resumable upload flow), poll container
  status until `FINISHED`, then `media_publish`. Set caption + share to feed.
  Note: IG requires the video URL to be fetchable by Meta's crawlers; a
  short-lived signed URL from Supabase Storage works, or upload bytes directly.
- YouTube: resumable upload to `upload.youtube.com`, set snippet (title,
  description, tags, categoryId, defaultLanguage) and status (public/unlisted).
  Add to a playlist "RBF Daily Production Log" for series grouping.

Scheduling:
- Default: process yesterday's (or today's, if clips are in by cutoff) clips at
  a fixed time, e.g. 19:00 local, via systemd timer on the VM or cron.
- Also allow on-demand: `python worker/run.py --date 2026-12-30 --platforms ig,yt --dry-run`.
- If no clips for a date: mark `skipped` (no empty post) — or post a still
  image. Recommend skip to avoid spam.
- If processing fails: retry with backoff (3 attempts), then mark `failed` and
  notify via ntfy (already used by infra) + email.

### 3.4 Where the worker runs

Two options; recommend **Option A** for reliability, **Option B** for simplicity/control.

- **Option A — VM worker (recommended):** run the pipeline as a systemd service
  / cron on `f2e-01`, next to Supabase. Always on, good bandwidth, secrets in
  SOPS/keyring. Cost: install ffmpeg + Python deps on the VM; add disk headroom
  monitoring. Fits the "self-hosted" posture.
- **Option B — dev-machine worker:** extend the existing dashboard watcher to call
  the pipeline. Simpler to iterate, but the machine must be on and awake; posting
  stops when it sleeps. Good for a pilot.

Either way, the worker uses the Supabase **service role key** (never shipped to
the PWA) to read/write media and posts, and platform tokens from the keyring.

### 3.5 Security & ops

- Secrets: platform tokens + service role key in GNOME keyring / SOPS, injected
  per-run (mirror `supabase-secure` / `keyring-secret` patterns). Never in git.
- Least privilege: a dedicated Postgres role `rbf_worker` with CRUD on
  `production_media` and `social_posts` + storage, not full service role if
  avoidable.
- Monitoring: Uptime Kuma (already deployed) can hit a worker health endpoint;
  ntfy for failures; log to `~/hardening-audit`-style reports optionally.
- Cost controls: per-day size caps, monthly bandwidth alert, retention job.
- Content safety: optional manual approval gate — worker produces the final
  video and posts a preview (signed URL) to a private channel (ntfy/Telegram)
  and waits for an approval token before publishing. Recommended for the first
  30 days even if the long-term goal is fully automated.

### 3.6 What could go wrong (honest)

- **API fragility:** Meta/Google change endpoints and review requirements; IG
  posting requires app review for some permissions. Budget time for this.
- **Account standing:** automated posting can trigger spam filters; start with
  unlisted YouTube + a small IG audience, ramp up.
- **Quality:** auto-edited clips may look generic; expect several iterations of
  the style guide and ffmpeg filtergraph. Keep style versioned so old outputs are
  reproducible.
- **Privacy/compliance:** footage of people/animals; get consent; consider
  blurring faces if needed (adds complexity).
- **Storage/bandwidth on the VM:** manageable with retention, but must be
  monitored.
- **Single VM SPOF:** if `f2e-01` is down, no posting. Acceptable for a farm
  social account; can later add a fallback.

---

## 4. Phased implementation plan

Each phase ends with the existing health check (`scripts/health_check.sh` /
`tests/test_production.py`) plus two consecutive green runs after changes, per
the project's verification convention.

### Phase 0 — Discovery & design (no code)
- Create IG Business account + FB Page; create FB Developer app; request
  Instagram Graph API permissions.
- Create Google Cloud project; enable YouTube Data API v3; configure OAuth consent.
- Collect 20-30 sample clips from the farm; measure durations/sizes; pick aspect
  ratio (9:16 for Reels/Shorts vs 16:9 for regular YT).
- Draft `editing/style_guide.v1.json` and a branding kit (intro/outro/logo/music).
- Decide approval gate policy and retention periods.
- **Deliverable:** approved style guide + credentials in keyring + this doc updated.

### Phase 1 — Media capture & storage (PWA + DB)
- Migration: `production_media` table + buckets + RLS + triggers.
- PWA: multi-clip picker, client validation, Supabase Storage upload, media row
  insert, offline queue in IndexedDB, schema v2 migration.
- Bridge/dashboard: fetch media in `production_section.py`; show clip counts and
  (later) video links.
- Tests: extend `test_production.py` with media merge/normalization cases; add
  `tests/test_media_upload.py` (mocked fetch).
- **Deliverable:** employees can attach clips to a daily log; clips appear in
  Supabase Storage and the dashboard shows counts. No posting yet.

### Phase 2 — Processing worker (dry run)
- Install ffmpeg on the VM (or dev machine for pilot).
- Implement `worker/` module: collect -> normalize -> concat -> overlay -> encode
  -> thumbnail -> upload final. Style-guide-driven, versioned.
- Add `--dry-run` that produces the final MP4 and a signed preview URL but does
  not post.
- Systemd timer / cron entry; ntfy on failure.
- Retention job (delete raw after 7 days post-processing).
- **Deliverable:** a daily edited MP4 is produced and reviewable, with zero
  social posts.

### Phase 3 — Social posting
- Migration: `social_posts` table.
- Implement IG + YT posting clients with retries, idempotency, and status writes.
- Caption generation from `caption_template` + production stats.
- Playlist grouping on YouTube; hashtags on IG.
- Approval gate (optional, recommended for first 30 days).
- **Deliverable:** daily video posted to both platforms with a dashboard link.

### Phase 4 — Dashboard & polish
- `production_section.py`: per-day "Watch daily log" links (IG/YT), thumbnail,
  posted timestamp. New KPI cards (days with video, posts this month).
- PWA: show posted status + link after sync.
- Cost/usage monitoring on the VM; disk alerts.

### Phase 5 — Hardening & evaluation
- Security review of token storage and worker permissions.
- Streamlining review (can anything be consolidated? e.g., one worker for both
  platforms).
- Two consecutive health-check passes after each change; monthly reviewer agents
  include the new pipeline in their scope (update `PROJECT_MAP.md` if a new
  top-level component is added).

---

## 5. Suggested file layout (additive)

```
rbf-daily-production/
  SOCIAL_MEDIA_PIPELINE.md          (this file)
  editing/
    style_guide.v1.json
    assets/                         (intro.mp4, outro.mp4, logo.png, bed.mp3)
  worker/                            (new; runs on VM or dev machine)
    run.py                          # CLI: --date, --platforms, --dry-run
    collect.py
    process.py                      # ffmpeg orchestration
    post_instagram.py
    post_youtube.py
    retention.py
    health.py
  supabase/migrations/
    2026..._add_production_media.sql
    2026..._add_social_posts.sql
  web/
    media_queue.js                  (IndexedDB blob queue)
  tests/
    test_media_*.py
```

The existing `bridge/`, `dashboard/`, `web/` keep their current responsibilities;
the worker is a sibling, not a replacement, and the PWA's offline-first text
entry is unchanged.

---

## 6. Open decisions for the owner

1. Aspect ratio and target duration for the daily video (9:16 Reels/Shorts vs
   16:9 regular).
2. Approval gate: fully automated from day one, or 30-day manual approval?
3. Retention windows for raw clips and final videos.
4. Whether clips attach per submission or per day (recommend per submission,
   aggregated by day — see 2.1).
5. Whether to run the worker on the VM (recommended) or the dev machine (pilot).
6. Budget for Meta/Google API app review and any music licensing.

---

## 7. Bottom line

- **Attaching multiple short clips to daily production logs:** clearly feasible
  and low-risk; mostly additive (one new table, one Storage bucket, PWA upload
  UI, IndexedDB offline queue). Fits the existing RLS/bridge/dashboard model.
- **Automated daily edited video posted to Instagram + YouTube:** feasible but
  is a real project — external account/API approvals, credential management,
  ffmpeg processing on the VM, and an iterative style-tuning loop. Recommend the
  phased plan above, with a dry-run phase (Phase 2) that proves the editing
  quality before any live posting, and an optional approval gate for the first
  30 days.

Nothing in this plan requires changing the CPS code path or the existing
numeric production pipeline; both remain untouched.
