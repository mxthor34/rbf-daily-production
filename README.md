# RBF Daily Production

Daily production submissions for **Rogue Branch Farm**, feeding a separate
"Daily Production" section of the existing RBF business dashboard.

## Architecture

```
iPhone (PWA, offline queue)
   -> Supabase: daily_production + production_audit (server-side audit trigger)
   -> bridge/poll_submissions.py  (runs on this machine)
   -> Downloads/dashboard/bank_statements/production_daily.csv
      Downloads/dashboard/bank_statements/production_audit.csv
   -> gen_dashboard.py
   -> "Daily Production" section in the RBF dashboard (Rogue only; CPS untouched)
```

The financial dashboard and its generator live in a **separate repo** at
`~/Downloads/dashboard/repo`. This repo holds only the new submission pipeline
and the module the generator imports to render the new section. See
[dashboard/INTEGRATION.md](dashboard/INTEGRATION.md) for the small generator
change and [bridge/README.md](bridge/README.md) for cloud setup and polling.

## Status

- [x] Repo scaffold
- [x] Cloud schema + audit trigger (`supabase/migrations/20261202000000_create_production_tables.sql`)
- [x] Poller -> local CSVs (`bridge/poll_submissions.py`)
- [x] Dashboard section module + generator integration
- [x] PWA submission front end (`web/`)
- [x] GitHub repo created with Pages workflow and Actions secrets
- [x] Supabase project created and schema applied
- [x] Pilot with one employee (first submission visible in RBF dashboard)
- [x] Phase 1: attach multiple short video clips to daily logs (PWA + Storage + DB)
- [x] Phase 2: ffmpeg editing pipeline (dry-run capable)
- [x] Phase 3: IG/YT posting clients + approval gate
- [x] Phase 4: dashboard polish (thumbnails, posted links, KPIs)
- [x] Phase 5: migration applied to VM, ffmpeg installed, health check green

## Layout

| Path | Purpose |
|---|---|
| `web/` | Static PWA. Host on any HTTPS static host. (Now supports attaching short video clips.) |
| `bridge/` | Supabase REST poller, SQL schema, config template. |
| `dashboard/` | Production section module and generator integration notes. |
| `worker/` | Social media pipeline (scaffold): editing + posting + retention. See `SOCIAL_MEDIA_PIPELINE.md`. |
| `supabase/migrations/` | DB schema, incl. `production_media` and `social_posts`. |
| `tests/` | Local verification (no network needed). |

## Design decisions

- Entries go live immediately; there is **no approval step**.
- Every create and edit is **audit-logged server-side** by a Postgres trigger,
  with actor, timestamp, and old/new values. The bridge mirrors that log locally.
- Employee identity is self-declared for now (see bridge README for hardening).
- One row per `(work_date, employee_code)`; edits reuse `record_id` and increment
  `version`, so a correction supersedes rather than double-counts.
- RBF only. The Chickentown / CPS dashboard is not modified.
