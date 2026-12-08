# RBF Daily Production — offline PWA

Static, no-build Progressive Web App for Rogue Branch Farm daily production entries. It opens offline, queues entries on the device, and posts them to Supabase when connectivity returns.

## Files

| File | Purpose |
| --- | --- |
| `index.html` | App shell, form, status panel, recent entries list |
| `styles.css` | Mobile-first styles (no frameworks or external fonts) |
| `app.js` | Validation, local queue, sync logic, service worker registration |
| `sw.js` | Caches the app shell for offline opening |
| `manifest.webmanifest` | Installable PWA metadata (inline SVG icon) |
| `config.example.js` | Template for the real, local configuration |
| `README.md` | This file |

## Configuration

1. Copy `config.example.js` to `config.js` in this same directory.
2. Fill in your project values:

   ```js
   window.RBF_CONFIG = {
     SUPABASE_URL: 'https://YOUR-PROJECT.supabase.co',
     SUPABASE_ANON_KEY: 'YOUR-ANON-KEY'
   };
   ```

3. **Do not commit `config.js`** — add `web/config.js` to your `.gitignore`. `config.js` is loaded by `index.html` before `app.js`. If it is missing or empty, the app still opens and queues entries, and shows a configuration warning instead of syncing.

## Hosting

- Serve this `web/` directory as the static root of any HTTPS host. There is no build step: upload the files as-is (including `config.js`).
- A service worker and PWA install prompt require HTTPS (plain `http://localhost` is the only exception).
- No server-side routing or SPA fallback is needed.
- After updating shell files (`index.html`, `styles.css`, `app.js`, `config.js`, `manifest.webmanifest`), bump `CACHE_VERSION` in `sw.js` so returning browsers pick up the change.
- The manifest icon is an inline SVG data URI to avoid extra files. For broader install support, add 192×192 and 512×512 PNG icons and list them in `manifest.webmanifest`.

## How offline sync works

- All entries are stored in one versioned localStorage key: `rbf.dailyProduction.v1` → `{ schema: 1, entries: [...], lastSyncAt }`.
- An entry stores the API fields plus local-only metadata. Every entry whose status is `pending` or `failed` is part of the queue; `synced` entries remain in the local "Recent entries" history.
- Saving or editing an entry queues it immediately. Sync sends **all** queued entries as one JSON **array** via `POST ${SUPABASE_URL}/rest/v1/daily_production` with the `apikey`, `Authorization: Bearer …`, `Content-Type: application/json`, and `Prefer: resolution=merge-duplicates,return=minimal` headers.
- Sync first tries an idempotent upsert on `(work_date, employee_code)` and falls back to a plain insert if RLS rejects the upsert. After an ambiguous result (lost response, 409, 5xx, 429, stale version), rows are reconciled by re-fetching from the server; retries are capped, and **Sync now** / an `online` event resets the cap so nothing stays permanently failed.
- Editing reuses the same `record_id`, sets `version` to the previous version + 1, refreshes `updated_at`, and re-queues the entry. The higher `version` wins on conflict; the record ID is not used as the conflict target.
- Validation enforces required fields, non-negative numbers with sensible upper bounds, and one entry per employee per date on this device (the app directs you to edit an existing entry instead of duplicating it).

## Employee code and audit

The employee code/name is **self-declared on the device** — the app does not authenticate the person entering numbers. Verification and audit must be enforced server-side (for example with database policies, employee rosters, and `version`/`updated_at` checks in Supabase).

Expected columns in `daily_production`: `record_id` (uuid, primary key), `farm` (text), `work_date` (date), `employee_code` (text), `broiler_feed_lbs` (numeric), `layer_feed_lbs` (numeric), `layer_mortality_count` (integer), `broiler_mortality_count` (integer), `eggs_collected` (integer), `hours_worked` (numeric), `shelter1_moved` (boolean, default false), `shelter2_moved` (boolean, default false), `version` (integer), `updated_at` (timestamptz). The legacy `feed_lbs` and `chicks_died` columns remain for older rows but are no longer submitted. The two shelter fields are optional toggles; any combination (including neither) is valid.
