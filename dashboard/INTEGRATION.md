# Generator integration (dashboard framework repo)

The financial dashboard generator is a separate project in
`~/Downloads/dashboard/repo`. We do **not** copy that whole generator into this
repo. Instead, `gen_dashboard.py` gains a small, guarded import of
`production_section.py` from this repo. If this repo is unavailable, dashboard
generation continues exactly as before — the new section is simply absent.

## Files changed in the framework repo

- `scripts/gen_dashboard.py`
  1. Near the constants: add the module path/CSV path and the guarded import.
  2. In `splice_html()`: build the production section for **Rogue only**, inject
     `PROD_CSS` once, add `production` to the `window.DASH` payload, and insert
     the section before `</body>` after removing any old copy (idempotent).
  3. CPS code path is untouched.
- `scripts/watch_dashboards.sh`
  1. Poll for file changes every 300s instead of 86400s (BankSync sync stays daily).
  2. Call the bridge's `--once` at the top of each pass, guarded by the existence
     of `bridge/config.json`.

## Expected row shape in `production_daily.csv`

```
record_id,farm,work_date,employee_code,feed_lbs,chicks_died,eggs_collected,hours_worked,version,updated_at
```

The bridge writes only the latest `version` per `record_id`, so daily totals are
not double-counted when an employee edits an entry.

## Verification

Run `python3 tests/test_production.py` in this repo, then (after changing the
generator) run `python3 scripts/gen_dashboard.py` and confirm:

- `Default Project/business_dashboard.html` contains `id="daily-production"`.
- `Default Project/chickentown_poultry_services.html` does **not**.
- All pre-existing RBF KPI values are unchanged.
