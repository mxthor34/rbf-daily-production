# Bridge: Supabase -> local CSVs

Pulls production submissions out of Supabase into the two CSV files that the
dashboard generator reads. Uses only the Python standard library.

## Setup

1. Create a Supabase project. In its SQL editor, run [`schema.sql`](schema.sql).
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
   - `.sync_state.json` — last successful watermark per table.

   If nothing changed, no file is rewritten, so the dashboard watcher will not
   be triggered needlessly.

## Scheduling

Either call `--once` from a cron job / the dashboard watcher, or run the
built-in loop:

```bash
python3 poll_submissions.py --loop          # uses poll_interval_seconds in config
```

A systemd user unit is optional; the simplest integration is to call `--once`
from `watch_dashboards.sh` on each pass.

## Behavior and safety

- **Incremental:** first run pulls `lookback_hours` of history (default 30 days),
  then only rows newer than the saved watermark.
- **Idempotent:** re-running with the same server state is a no-op.
- **Upsert by `record_id`:** an edit replaces the previous row rather than adding
  a second one, so totals are not double-counted.
- **Never deletes:** if a submission is removed in the cloud, its local row stays.
- **Fail-safe:** on a network/API error the bridge exits non-zero and leaves the
  CSVs and watermark untouched; the next run retries.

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
