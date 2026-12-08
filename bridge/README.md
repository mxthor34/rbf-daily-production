# Bridge: Supabase -> local CSVs

Pulls production submissions out of Supabase into the two CSV files that the
dashboard generator reads. Uses only the Python standard library.

## Setup

1. Create a Supabase project. In its SQL editor, apply the single source of
   truth: [`supabase/migrations/20261202000000_create_production_tables.sql`](../supabase/migrations/20261202000000_create_production_tables.sql).
   (`bridge/schema.sql` is only a pointer to that migration; it contains no SQL
   to run.)
2. Copy `config.example.json` to `config.json` and fill in `supabase_url` and
   `supabase_anon_key` (Project Settings -> API). `config.json` is gitignored.
3. Test a single pull:
   ```bash
   python3 /home/ham-been/rbf-daily-production/bridge/poll_submissions.py --once
   ```
4. On success the bridge writes (or updates):
   - `bank_statements/production_daily.csv` — one row per `record_id`, highest
     `version` wins. This is what the dashboard reads.
   - `bank_statements/production_audit.csv` — append-only mirror of the
     server-side audit log.
   - `.sync_state.json` — diagnostic timestamps (`daily_watermark`,
     `audit_watermark`, `last_poll_at`). The watermarks are recorded for
     inspection but are **not** used to filter rows (see "Rolling lookback"
     below).

   If nothing changed, the CSVs are not rewritten, so the dashboard watcher is
   not triggered needlessly. `.sync_state.json` is refreshed on every successful
   poll.

## Scheduling

Either call `--once` from a cron job / the dashboard watcher, or run the
built-in loop:

```bash
python3 poll_submissions.py --loop --interval 300   # interval in seconds (default 300)
```

A systemd user unit is optional; the simplest integration is to call `--once`
from `watch_dashboards.sh` on each pass.

## Behavior and safety

- **Rolling lookback:** every run re-fetches the last `lookback_hours` of history
  (default `720` hours = 30 days); there is no advancing watermark driving the
  query. Re-scanning a window avoids skipping a legitimately older row (e.g.
  one inserted just before a previously saved watermark would have moved past
  it). Only rows newer than `now - lookback_hours` on `updated_at` / `event_at`
  are fetched, so very old data is not pulled on every pass.
- **Idempotent:** `merge_daily()` / `merge_audit()` deduplicate by `record_id`
  and `event_id`, so re-fetching overlapping rows with the same server state
  leaves the CSVs unchanged.
- **Upsert by `record_id`:** an edit replaces the previous row rather than adding
  a second one, so totals are not double-counted.
- **Never deletes:** if a submission is removed in the cloud, its local row stays.
- **Fail-safe:** on a network/API error the bridge exits non-zero and leaves the
  CSVs and `.sync_state.json` untouched; the next run retries the same rolling
  window.

## Bridge read token

The public anon key is in the PWA and cannot be kept secret, so anon SELECT is
restricted by RLS to requests carrying `x-bridge-token`. Generate a token and
set it both in Supabase (policy `rbf bridge read daily` / `rbf bridge read
audit`) and in the bridge via `RBF_BRIDGE_TOKEN` or `bridge/config.json`.
Without the token, anon reads return an empty array.

## Security notes

- The anon key is designed to be public in a client app. Protection comes from
  RLS policies: the phone may insert and update production rows and read the
  audit log, but cannot delete or write to the audit table directly.
- `employee_code` is currently self-declared. The server-side trigger records it
  for every create and edit, so any abuse is traceable. If you later need real
  identity, add per-employee PINs or Supabase Auth and tighten the RLS policies.
- A database trigger (`guard_production_version`) rejects stale edits, so an old
  phone cannot overwrite a newer correction.
