# Setup checklist

Do these in order. Everything on this machine is already built; the remaining
work is Supabase configuration, GitHub publishing, and one pilot submission.

## 1. Push this repo to GitHub

```bash
cd /home/ham-been/rbf-daily-production
# optional: use main instead of master before the first push
git branch -M main
git remote add origin https://github.com/<your-account>/<repo-name>.git
git push -u origin main
```

Use whatever branch name you choose; the Pages workflow accepts both `main`
and `master`.

## 2. Apply the database schema

**Simplest:** in the Supabase SQL Editor, paste the contents of
`supabase/migrations/20261202000000_create_production_tables.sql`.
`bridge/schema.sql` is only a pointer to that file, not a second copy.

**If your Supabase project's GitHub integration is linked to this repo:** the
migration in `supabase/migrations/` will be applied on push. Check the
Supabase dashboard to confirm which repo it is linked to.

Verify in Supabase: `daily_production` and `production_audit` tables exist, and
Database → Triggers shows `daily_production_version_guard` and
`daily_production_audit`.

## 3. Get the URL and anon key

Project Settings → API:

- `Project URL` → `https://xxxx.supabase.co`
- `anon` / `public` key → `sb_publishable_...` or `eyJ...`

The anon key is **public by design** — RLS policies are the security boundary.
Never put the `service_role` key in the web app.

## 4. Publish the PWA

In the GitHub repo: Settings → Secrets and variables → Actions, add:

| Secret | Value |
|---|---|
| `SUPABASE_URL` | value from step 3 |
| `SUPABASE_ANON_KEY` | value from step 3 |

Then Settings → Pages → Build and deployment → Source: **GitHub Actions**.

The `.github/workflows/deploy-pages.yml` workflow builds `web/`, writes
`config.js` from those secrets (so it is never committed), and deploys to
GitHub Pages. The app will be at `https://<account>.github.io/<repo>/`.

## 5. Configure the bridge on this machine

```bash
cd /home/ham-been/rbf-daily-production
cp bridge/config.example.json bridge/config.json
# edit config.json: set supabase_url and supabase_anon_key
python3 bridge/poll_submissions.py --once
```

First run should report `0 new/updated` — the tables are empty until someone
submits. The already-running `dashboards.service` calls this every 5 minutes,
so no extra scheduler is needed.

## 6. Pilot

1. Open the PWA URL on a phone using cellular data.
2. Submit one entry: today's date, an employee code, and the four numbers.
3. Either wait up to 5 minutes or run `python3 bridge/poll_submissions.py --once`.
4. Refresh `~/Default Project/business_dashboard.html` and check the new
   **Daily Production** section at the bottom.
5. Confirm `~/Downloads/dashboard/bank_statements/production_audit.csv` has an
   `insert` event for the submission.

## Troubleshooting

| Symptom | Check |
|---|---|
| PWA shows "Configuration missing" | Secrets not set in GitHub, or Pages workflow did not run |
| POST rejected (401/403) | Anon key value, or RLS policies from the migration |
| Dashboard not updating | `systemctl --user status dashboards.service`, and `bridge/config.json` exists |
| Edit rejected as stale | Another device submitted a higher `version` for the same record |
| PWA looks stale after a code change | Bump `CACHE_VERSION` in `web/sw.js` |
