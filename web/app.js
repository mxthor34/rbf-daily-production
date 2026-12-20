/*
 * RBF Daily Production — offline-first entry form.
 *
 * All entries live in one versioned localStorage key:
 *   { schema: 1, entries: [ ... ], lastSyncAt: <ISO string|null> }
 *
 * An entry carries the exact Supabase payload fields plus a few local-only
 * fields (status, attempts, lastError, queuedAt, syncedAt). Only the payload
 * fields are ever sent to the API (see toApiRecord). Entries whose status is
 * not "synced" are the pending queue; they are retried until a 2xx response.
 */

(function () {
  'use strict';

  // ---------- Constants -------------------------------------------------
  const STORAGE_KEY = 'rbf.dailyProduction.v1';
  const SCHEMA = 1;
  const API_PATH = '/rest/v1/daily_production';
  const FARM = 'RBF';
  const RETRY_INTERVAL_MS = 60 * 1000; // periodic retry while the page is open

  // Upsert on the same unique constraint the server enforces so that a retry
  // after a lost response updates the existing row instead of hitting the
  // unique (work_date, employee_code) constraint forever. Some Supabase
  // projects reject upserts under RLS, so plain insert remains a fallback and
  // ambiguous results are reconciled by re-reading the rows.
  const UPSERT_PREFER = 'resolution=merge-duplicates,return=minimal';
  const CONFLICT_QUERY = 'on_conflict=work_date,employee_code';
  const MAX_AUTO_ATTEMPTS = 4; // surface a clear resolution after this many tries
  const RECONCILE_LIMIT = 25;  // max distinct person/day pairs checked per retry

  // Sensible upper bounds, mirrored by the min/max attributes in index.html.
  const LIMITS = {
    broiler_feed_lbs: 50000,
    layer_feed_lbs: 50000,
    layer_mortality_count: 100000,
    broiler_mortality_count: 100000,
    eggs_collected: 500000,
    hours_worked: 24,
    broiler_labor_hours: 24,
    layer_labor_hours: 24,
    egg_wash_pack_hours: 24
  };

  const NUMBER_FIELDS = [
    { id: 'broilerFeedLbs', key: 'broiler_feed_lbs', label: 'Broiler Feed Used', integer: false, max: LIMITS.broiler_feed_lbs },
    { id: 'layerFeedLbs', key: 'layer_feed_lbs', label: 'Layer Feed Used', integer: false, max: LIMITS.layer_feed_lbs },
    { id: 'layerMortalityCount', key: 'layer_mortality_count', label: 'Layer Mortality Count', integer: true, max: LIMITS.layer_mortality_count },
    { id: 'broilerMortalityCount', key: 'broiler_mortality_count', label: 'Broiler Mortality Count', integer: true, max: LIMITS.broiler_mortality_count },
    { id: 'eggsCollected', key: 'eggs_collected', label: 'Eggs collected', integer: true, max: LIMITS.eggs_collected },
    { id: 'broilerLaborHours', key: 'broiler_labor_hours', label: 'Broiler Labor Hours', integer: false, max: LIMITS.broiler_labor_hours },
    { id: 'layerLaborHours', key: 'layer_labor_hours', label: 'Layer Labor Hours', integer: false, max: LIMITS.layer_labor_hours },
    { id: 'eggWashPackHours', key: 'egg_wash_pack_hours', label: 'Egg-Wash & Pack Hours', integer: false, max: LIMITS.egg_wash_pack_hours }
  ];

  const FORM_FIELDS = [
    { id: 'employeeCode', key: 'employee_code' },
    { id: 'workDate', key: 'work_date' }
  ].concat(NUMBER_FIELDS.map(f => ({ id: f.id, key: f.key })));

  const VALID_STATUSES = ['pending', 'synced', 'failed'];

  // ---------- Runtime state ---------------------------------------------
  const el = {};
  let state = null;
  let editingId = null; // record_id currently loaded into the form, or null
  let isSyncing = false;
  let statusMessage = 'Starting…';
  let announceTimer = null;

  // ---------- Small helpers ---------------------------------------------
  function cacheDom() {
    [
      'configWarning', 'storageWarning', 'connectionBadge', 'pendingCount',
      'lastSync', 'syncStatus', 'syncNowBtn', 'formHeading', 'cancelEditBtn',
      'duplicateWarning', 'duplicateMessage', 'editExistingBtn', 'entryForm',
      'employeeCode', 'workDate', 'broilerFeedLbs', 'layerFeedLbs',
      'layerMortalityCount', 'broilerMortalityCount', 'eggsCollected',
      'hoursWorked', 'shelter1Moved', 'shelter2Moved',
      'flock1Id', 'flock1Feed', 'flock1Mortality',
      'flock2Id', 'flock2Feed', 'flock2Mortality',
      'flock3Id', 'flock3Feed', 'flock3Mortality',
      'flock4Id', 'flock4Feed', 'flock4Mortality',
      'submitBtn', 'entriesList', 'announcement'
    ].forEach(id => { el[id] = document.getElementById(id); });
  }

  // config.js may be missing (or still empty); never throw in that case.
  function getConfig() {
    const cfg = window.RBF_CONFIG || {};
    const url = typeof cfg.SUPABASE_URL === 'string' ? cfg.SUPABASE_URL.trim().replace(/\/+$/, '') : '';
    const key = typeof cfg.SUPABASE_ANON_KEY === 'string' ? cfg.SUPABASE_ANON_KEY.trim() : '';
    return url && key ? { url, key } : null;
  }

  function uuidv4() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
      bytes[8] = (bytes[8] & 0x3f) | 0x80; // variant
      const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
      return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-' + hex.slice(12, 16) + '-' +
        hex.slice(16, 20) + '-' + hex.slice(20);
    }
    // Last resort for very old browsers (non-cryptographic, still v4-shaped).
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
      const r = (Math.random() * 16) | 0;
      return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
    });
  }

  function todayLocal() {
    const d = new Date();
    return d.getFullYear() + '-' +
      String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }

  function isValidDateString(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const parts = value.split('-').map(Number);
    const [y, m, d] = parts;
    const dt = new Date(Date.UTC(y, m - 1, d));
    return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
  }

  function formatDate(value) {
    const dt = new Date(value + 'T00:00:00');
    return isNaN(dt.getTime()) ? value : dt.toLocaleDateString(undefined, {
      year: 'numeric', month: 'short', day: 'numeric'
    });
  }

  function formatTimestamp(iso) {
    const dt = new Date(iso);
    return isNaN(dt.getTime()) ? iso : dt.toLocaleString();
  }

  function formatNumber(n) {
    return Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 });
  }

  function statusLabel(status) {
    return status === 'synced' ? 'Synced' : status === 'failed' ? 'Failed' : 'Pending';
  }

  function entryKey(entry) {
    return entry.record_id + '@' + entry.version;
  }

  function pendingEntries() {
    return state.entries.filter(e => e.status !== 'synced');
  }

  function announce(message) {
    el.announcement.textContent = message;
    clearTimeout(announceTimer);
    announceTimer = setTimeout(() => { el.announcement.textContent = ''; }, 6000);
  }

  // ---------- Persistence ------------------------------------------------
  function defaultState() {
    return { schema: SCHEMA, entries: [], lastSyncAt: null };
  }

  function normalizeEntry(raw) {
    if (!raw || typeof raw.record_id !== 'string' || !raw.record_id) return null;
    return {
      record_id: raw.record_id,
      farm: FARM,
      work_date: typeof raw.work_date === 'string' ? raw.work_date : '',
      employee_code: typeof raw.employee_code === 'string' ? raw.employee_code : '',
      // Older locally-queued entries only had a single feed_lbs value.
      broiler_feed_lbs: Number(
        raw.broiler_feed_lbs !== undefined ? raw.broiler_feed_lbs : raw.feed_lbs
      ) || 0,
      layer_feed_lbs: Number(raw.layer_feed_lbs) || 0,
      // Older locally-queued entries only had one mortality count.
      layer_mortality_count: Number(raw.layer_mortality_count) || 0,
      broiler_mortality_count: Number(
        raw.broiler_mortality_count !== undefined
          ? raw.broiler_mortality_count
          : raw.chicks_died
      ) || 0,
      eggs_collected: Number(raw.eggs_collected) || 0,
      hours_worked: Number(raw.hours_worked) || 0,
      broiler_labor_hours: Number(raw.broiler_labor_hours) || 0,
      layer_labor_hours: Number(raw.layer_labor_hours) || 0,
      egg_wash_pack_hours: Number(raw.egg_wash_pack_hours) || 0,
      shelter1_moved: raw.shelter1_moved === true,
      shelter2_moved: raw.shelter2_moved === true,
      broiler_allocations: Array.isArray(raw.broiler_allocations) ? raw.broiler_allocations : [],
      version: Number.isInteger(raw.version) && raw.version > 0 ? raw.version : 1,
      updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : new Date().toISOString(),
      status: VALID_STATUSES.indexOf(raw.status) !== -1 ? raw.status : 'pending',
      attempts: Number(raw.attempts) || 0,
      lastError: typeof raw.lastError === 'string' ? raw.lastError : '',
      queuedAt: typeof raw.queuedAt === 'string' ? raw.queuedAt : new Date().toISOString(),
      syncedAt: typeof raw.syncedAt === 'string' ? raw.syncedAt : null
    };
  }

  function loadState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return defaultState();
      const parsed = JSON.parse(raw);
      if (!parsed || parsed.schema !== SCHEMA || !Array.isArray(parsed.entries)) return defaultState();
      return {
        schema: SCHEMA,
        entries: parsed.entries.map(normalizeEntry).filter(Boolean),
        lastSyncAt: typeof parsed.lastSyncAt === 'string' ? parsed.lastSyncAt : null
      };
    } catch (err) {
      console.warn('Could not read saved entries, starting fresh.', err);
      return defaultState();
    }
  }

  function saveState() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (err) {
      el.storageWarning.hidden = false;
      console.error('Could not save entries to localStorage.', err);
    }
  }

  // Only these ten fields go over the wire — never the local-only metadata.
  function toApiRecord(entry) {
    return {
      record_id: entry.record_id,
      farm: FARM,
      work_date: entry.work_date,
      employee_code: entry.employee_code,
      broiler_feed_lbs: entry.broiler_feed_lbs,
      layer_feed_lbs: entry.layer_feed_lbs,
      layer_mortality_count: entry.layer_mortality_count,
      broiler_mortality_count: entry.broiler_mortality_count,
      // Legacy NOT NULL columns still exist in the database and have no default
      // on older deployments, so keep sending derived values for compatibility.
      feed_lbs: entry.broiler_feed_lbs + entry.layer_feed_lbs,
      chicks_died: entry.layer_mortality_count + entry.broiler_mortality_count,
      eggs_collected: entry.eggs_collected,
      hours_worked: entry.broiler_labor_hours + entry.layer_labor_hours + entry.egg_wash_pack_hours,
      broiler_labor_hours: entry.broiler_labor_hours,
      layer_labor_hours: entry.layer_labor_hours,
      egg_wash_pack_hours: entry.egg_wash_pack_hours,
      shelter1_moved: entry.shelter1_moved,
      shelter2_moved: entry.shelter2_moved,
      broiler_allocations: entry.broiler_allocations || [],
      version: entry.version,
      updated_at: entry.updated_at
    };
  }

  // ---------- Form validation -------------------------------------------
  function clearErrors() {
    FORM_FIELDS.forEach(f => {
      const input = el[f.id];
      const msg = document.getElementById(f.id + 'Error');
      input.removeAttribute('aria-invalid');
      if (msg) { msg.textContent = ''; msg.hidden = true; }
    });
  }

  function showErrors(errors) {
    FORM_FIELDS.forEach(f => {
      const input = el[f.id];
      const msg = document.getElementById(f.id + 'Error');
      const text = errors[f.id];
      if (text) {
        input.setAttribute('aria-invalid', 'true');
        msg.textContent = text;
        msg.hidden = false;
      } else {
        input.removeAttribute('aria-invalid');
        msg.textContent = '';
        msg.hidden = true;
      }
    });
  }

  function readAndValidate() {
    const errors = {};
    const values = {};

    const employee = el.employeeCode.value.trim();
    if (!employee) errors.employeeCode = 'Employee code / name is required.';
    else if (employee.length > 64) errors.employeeCode = 'Keep this under 64 characters.';
    else values.employee_code = employee;

    const date = el.workDate.value;
    if (!date) errors.workDate = 'Work date is required.';
    else if (!isValidDateString(date)) errors.workDate = 'Enter a valid date (YYYY-MM-DD).';
    else values.work_date = date;

    NUMBER_FIELDS.forEach(f => {
      const raw = el[f.id].value.trim();
      if (raw === '') {
        errors[f.id] = f.label + ' is required (enter 0 if none).';
        return;
      }
      // Explicit non-negative patterns also reject exponent notation like 1e4.
      const pattern = f.integer ? /^\d+$/ : /^\d+(\.\d+)?$/;
      if (!pattern.test(raw)) {
        errors[f.id] = f.label + ' must be a non-negative' + (f.integer ? ' whole number.' : ' number.');
        return;
      }
      const n = Number(raw);
      if (!Number.isFinite(n)) {
        errors[f.id] = f.label + ' is not a valid number.';
        return;
      }
      if (n > f.max) {
        errors[f.id] = f.label + ' cannot exceed ' + f.max + '.';
        return;
      }
      values[f.key] = f.integer ? Math.trunc(n) : n;
    });

    // Broiler flock allocation (up to 4 flocks).
    const allocations = [];
    for (let i = 1; i <= 4; i++) {
      const fid = el['flock' + i + 'Id'].value.trim();
      const feedRaw = el['flock' + i + 'Feed'].value.trim();
      const mortRaw = el['flock' + i + 'Mortality'].value.trim();
      if (fid === '' && feedRaw === '' && mortRaw === '') continue;
      if (fid === '') {
        errors['flock' + i + 'Id'] = 'Select a flock number for this slot.';
        continue;
      }
      const feed = feedRaw === '' ? 0 : Number(feedRaw);
      const mort = mortRaw === '' ? 0 : Number(mortRaw);
      if (!Number.isFinite(feed) || feed < 0 || feed > 50000) {
        errors['flock' + i + 'Feed'] = 'Feed must be 0-50,000 lbs.';
        continue;
      }
      if (!Number.isFinite(mort) || mort < 0 || !Number.isInteger(mort) || mort > 100000) {
        errors['flock' + i + 'Mortality'] = 'Mortality must be a whole number 0-100,000.';
        continue;
      }
      allocations.push({ flock: Number(fid), feed_lbs: feed, mortality: mort });
    }
    values.broiler_allocations = allocations;

    // Optional shelter moves: any combination of the two (or neither) is valid.
    values.shelter1_moved = el.shelter1Moved.checked;
    values.shelter2_moved = el.shelter2Moved.checked;

    return { errors, values };
  }

  function focusFirstError(errors) {
    const first = FORM_FIELDS.find(f => errors[f.id]);
    if (first) el[first.id].focus();
  }

  function findDuplicate(employeeCode, workDate, exceptId) {
    const code = employeeCode.toLowerCase();
    return state.entries.find(e =>
      e.record_id !== exceptId &&
      e.employee_code.toLowerCase() === code &&
      e.work_date === workDate
    );
  }

  // ---------- Form modes -------------------------------------------------
  function resetForm() {
    editingId = null;
    el.entryForm.reset();
    clearErrors();
    el.duplicateWarning.hidden = true;
    el.editExistingBtn.dataset.id = '';
    for (let i = 1; i <= 4; i++) {
      el['flock' + i + 'Id'].value = '';
      el['flock' + i + 'Feed'].value = '';
      el['flock' + i + 'Mortality'].value = '';
    }
    el.formHeading.textContent = 'New entry';
    el.submitBtn.textContent = 'Save entry';
    el.cancelEditBtn.hidden = true;
    el.workDate.value = todayLocal(); // default to today
  }

  function startEdit(recordId) {
    const entry = state.entries.find(e => e.record_id === recordId);
    if (!entry) return;

    editingId = recordId;
    clearErrors();
    el.duplicateWarning.hidden = true;
    el.employeeCode.value = entry.employee_code;
    el.workDate.value = entry.work_date;
    el.broilerFeedLbs.value = entry.broiler_feed_lbs;
    el.layerFeedLbs.value = entry.layer_feed_lbs;
    el.layerMortalityCount.value = entry.layer_mortality_count;
    el.broilerMortalityCount.value = entry.broiler_mortality_count;
    el.eggsCollected.value = entry.eggs_collected;
    el.broilerLaborHours.value = entry.broiler_labor_hours;
    el.layerLaborHours.value = entry.layer_labor_hours;
    el.eggWashPackHours.value = entry.egg_wash_pack_hours;
    el.shelter1Moved.checked = entry.shelter1_moved;
    el.shelter2Moved.checked = entry.shelter2_moved;
    // populate flock allocation slots
    for (let i = 1; i <= 4; i++) {
      const a = (entry.broiler_allocations || [])[i - 1];
      el['flock' + i + 'Id'].value = a ? a.flock : '';
      el['flock' + i + 'Feed'].value = a ? a.feed_lbs : '';
      el['flock' + i + 'Mortality'].value = a ? a.mortality : '';
    }
    el.formHeading.textContent = 'Edit entry';
    el.submitBtn.textContent = 'Save changes (v' + (entry.version + 1) + ')';
    el.cancelEditBtn.hidden = false;

    el.entryForm.scrollIntoView({ behavior: 'smooth', block: 'start' });
    el.employeeCode.focus({ preventScroll: true });
  }

  function onSubmit(event) {
    event.preventDefault();
    clearErrors();

    const result = readAndValidate();
    if (Object.keys(result.errors).length) {
      showErrors(result.errors);
      focusFirstError(result.errors);
      announce('Please fix the highlighted fields.');
      return;
    }

    // One entry per employee per date: point the user at the existing record.
    const duplicate = findDuplicate(result.values.employee_code, result.values.work_date, editingId);
    if (duplicate) {
      el.duplicateMessage.textContent =
        'An entry for ' + duplicate.employee_code + ' on ' + formatDate(duplicate.work_date) +
        ' already exists (' + statusLabel(duplicate.status).toLowerCase() +
        ', version ' + duplicate.version + '). Edit that entry instead of creating a duplicate.';
      el.editExistingBtn.dataset.id = duplicate.record_id;
      el.duplicateWarning.hidden = false;
      el.editExistingBtn.focus();
      return;
    }
    el.duplicateWarning.hidden = true;

    const now = new Date().toISOString();
    if (editingId) {
      const index = state.entries.findIndex(e => e.record_id === editingId);
      if (index === -1) {
        announce('That entry could not be found. Starting a new entry.');
        resetForm();
        return;
      }
      // Reuse record_id, increment version, and queue the new version again.
      const updated = Object.assign({}, state.entries[index], result.values, {
        farm: FARM,
        version: state.entries[index].version + 1,
        updated_at: now,
        status: 'pending',
        attempts: 0,
        lastError: '',
        syncedAt: null,
        queuedAt: state.entries[index].queuedAt || now
      });
      state.entries[index] = updated; // keep one row per record in Recent entries
      announce('Entry updated to version ' + updated.version + ' and queued.');
    } else {
      state.entries.unshift(Object.assign({
        record_id: uuidv4(),
        farm: FARM,
        version: 1,
        updated_at: now,
        status: 'pending',
        attempts: 0,
        lastError: '',
        queuedAt: now,
        syncedAt: null
      }, result.values));
      announce('Entry saved and queued for sync.');
    }

    saveState();
    resetForm();
    render();
    syncQueue(); // attempt immediately when online
  }

  // ---------- Sync -------------------------------------------------------
  function pairKey(workDate, employeeCode) {
    return workDate + '|' + String(employeeCode).toLowerCase();
  }

  // Response bodies can contain SQL/RLS internals. Read them for the console
  // only — the user-visible message is always generic plus the HTTP status.
  async function responseDetail(response) {
    try {
      return (await response.text()) || '';
    } catch (_) {
      return '';
    }
  }

  // RLS/permission denials (or an unreadable/conflicted row) mean the server
  // did not let us see or change the data; they are not safe to treat as proof
  // that a queued submission was never received.
  function isPermissionError(status, detail) {
    return status === 401 || status === 403 || status === 42501 ||
      /row-level security|permission denied|insufficient_privilege/i.test(detail || '');
  }

  // A rejected upsert (and some invalid on_conflict targets) should fall back
  // to the original plain-insert path rather than blocking submissions.
  function shouldFallBack(status, detail) {
    return isPermissionError(status, detail) ||
      /on_conflict|conflict target|no unique constraint/i.test(detail || '');
  }

  // These failures are ambiguous: the POST may have committed before the
  // response was lost, so a blind retry could hit the person/day constraint.
  function isAmbiguous(status) {
    return status === 0 || status === 408 || status === 409 ||
      status === 429 || status >= 500;
  }

  // A rejected conflict (including the server's stale-version guard) may mean
  // another copy already won; re-read before deciding an entry failed.
  function needsReconciliation(status, detail) {
    return isAmbiguous(status) ||
      /stale submission version|duplicate key/i.test(detail || '');
  }

  function httpMessage(status) {
    return 'Sync failed (HTTP ' + status + ') — entries kept for retry.';
  }

  function markSynced(keys) {
    const now = new Date().toISOString();
    state.entries.forEach(entry => {
      if (!keys.has(entryKey(entry))) return; // edited during the request: leave it alone
      entry.status = 'synced';
      entry.syncedAt = now;
      entry.lastError = '';
      entry.attempts = 0;
    });
    state.lastSyncAt = now;
    saveState();
    return now;
  }

  function markRetryable(keys, message, transient) {
    state.entries.forEach(entry => {
      if (!keys.has(entryKey(entry))) return; // edited during the request: leave it alone
      const attempts = Math.min((entry.attempts || 0) + 1, MAX_AUTO_ATTEMPTS);
      entry.attempts = attempts;
      if (transient && attempts < MAX_AUTO_ATTEMPTS) {
        // Transient errors stay visibly queued and keep retrying in the
        // background; only repeated failures escalate to "Failed".
        entry.status = 'pending';
        entry.lastError = message;
      } else {
        entry.status = 'failed';
        entry.lastError = message + (transient
          ? ' Automatic retries stopped — tap Sync now to try again.'
          : ' Tap Sync now to retry after fixing the issue.');
      }
    });
    saveState();
  }

  function resetFailedEntries() {
    let changed = false;
    state.entries.forEach(entry => {
      if (entry.status !== 'failed') return;
      entry.status = 'pending';
      entry.attempts = 0;
      entry.lastError = '';
      changed = true;
    });
    if (changed) saveState();
  }

  // Best-effort re-read after an ambiguous result. Reads need the bridge token
  // in some projects, so a denied/empty result is not fatal: the entries just
  // stay queued for another bounded retry instead of being lost.
  async function fetchRemoteRows(cfg, entries) {
    const pairs = [];
    const seen = {};
    entries.forEach(entry => {
      const key = pairKey(entry.work_date, entry.employee_code);
      if (!seen[key]) { seen[key] = true; pairs.push(entry); }
    });
    const limited = pairs.slice(0, RECONCILE_LIMIT);
    if (pairs.length > limited.length) {
      console.warn('Reconciliation checked ' + limited.length + ' of ' +
        pairs.length + ' queued person/day pairs.');
    }

    const rows = [];
    const headers = {
      'apikey': cfg.key,
      'Authorization': 'Bearer ' + cfg.key,
      'Accept': 'application/json'
    };
    for (let i = 0; i < limited.length; i++) {
      const entry = limited[i];
      const query = 'select=record_id,work_date,employee_code,version,updated_at' +
        '&work_date=eq.' + encodeURIComponent(entry.work_date) +
        '&employee_code=eq.' + encodeURIComponent(entry.employee_code) +
        '&limit=1';
      let response;
      try {
        response = await fetch(cfg.url + API_PATH + '?' + query, { headers: headers });
      } catch (err) {
        console.error('Could not re-check server rows (network error):', err);
        break;
      }
      if (!response.ok) {
        const detail = await responseDetail(response);
        console.error('Could not re-check server rows (HTTP ' + response.status + '):', detail.slice(0, 2000));
        // One denied read means all reads are denied; do not spam the server.
        if (isPermissionError(response.status, detail)) break;
        continue;
      }
      try {
        const batch = await response.json();
        if (Array.isArray(batch)) rows = rows.concat(batch);
      } catch (err) {
        console.error('Could not parse reconciliation response:', err);
      }
    }
    return rows;
  }

  async function reconcile(keys, entries, cfg, message) {
    let rows = [];
    try {
      rows = await fetchRemoteRows(cfg, entries);
    } catch (err) {
      console.error('Reconciliation failed:', err);
    }
    const byPair = {};
    rows.forEach(row => {
      byPair[pairKey(row.work_date, row.employee_code)] = row;
    });

    const confirmed = new Set();
    const unresolved = new Set();
    state.entries.forEach(entry => {
      if (!keys.has(entryKey(entry))) return;
      const remote = byPair[pairKey(entry.work_date, entry.employee_code)];
      // Same record and at least this version means the lost response did
      // land; re-sending it would only hit the unique constraint.
      if (remote && remote.record_id === entry.record_id &&
          Number(remote.version) >= entry.version) {
        confirmed.add(entryKey(entry));
      } else {
        unresolved.add(entryKey(entry));
      }
    });
    if (confirmed.size) markSynced(confirmed);
    if (unresolved.size) markRetryable(unresolved, message, true);
    return { confirmed: confirmed.size, unresolved: unresolved.size };
  }

  function postBatch(cfg, body, upsert) {
    const url = cfg.url + API_PATH + (upsert ? '?' + CONFLICT_QUERY : '');
    const headers = {
      'apikey': cfg.key,
      'Authorization': 'Bearer ' + cfg.key,
      'Content-Type': 'application/json'
    };
    if (upsert) headers['Prefer'] = UPSERT_PREFER;
    return fetch(url, { method: 'POST', headers: headers, body: JSON.stringify(body) });
  }

  async function syncQueue() {
    if (isSyncing) return;
    const pending = pendingEntries();
    if (!pending.length) {
      statusMessage = 'All entries synced';
      renderStatus();
      return;
    }
    const cfg = getConfig();
    if (!cfg) {
      statusMessage = 'Not configured — entries queued on this device';
      renderStatus();
      return;
    }
    if (!navigator.onLine) {
      statusMessage = 'Offline — ' + pending.length + ' entr' + (pending.length === 1 ? 'y' : 'ies') + ' queued';
      renderStatus();
      return;
    }

    isSyncing = true;
    statusMessage = 'Syncing ' + pending.length + ' entr' + (pending.length === 1 ? 'y' : 'ies') + '…';
    renderStatus();

    // Snapshot what we actually sent so concurrent edits are not overwritten.
    const sentKeys = new Set(pending.map(entryKey));
    const body = pending.map(toApiRecord);

    try {
      // Idempotent upsert first: a retry after a lost response updates the
      // existing (work_date, employee_code) row instead of failing on it.
      let response = await postBatch(cfg, body, true);
      let detail = await responseDetail(response);
      if (!response.ok && shouldFallBack(response.status, detail)) {
        // Keep the original plain-insert path for projects that reject the
        // upsert under RLS; ambiguous failures are reconciled below.
        response = await postBatch(cfg, body, false);
        detail = await responseDetail(response);
      }

      if (response.ok) { // any 2xx counts as success
        const now = markSynced(sentKeys);
        statusMessage = 'Synced ' + pending.length + ' entr' + (pending.length === 1 ? 'y' : 'ies') +
          ' at ' + formatTimestamp(now);
        announce(statusMessage);
      } else {
        console.error('Supabase rejected sync (HTTP ' + response.status + '):', detail.slice(0, 2000));
        const message = httpMessage(response.status);
        let outcome;
        if (needsReconciliation(response.status, detail)) {
          outcome = await reconcile(sentKeys, pending, cfg, message);
        } else {
          markRetryable(sentKeys, message, false);
          outcome = { confirmed: 0, unresolved: sentKeys.size };
        }
        statusMessage = outcome.confirmed && !outcome.unresolved
          ? 'Reconciled ' + outcome.confirmed + ' entr' +
            (outcome.confirmed === 1 ? 'y' : 'ies') + ' already on the server.'
          : message;
        announce(statusMessage);
      }
    } catch (err) {
      console.error('Sync request failed:', err);
      const message = 'Sync failed — network error, entries kept for retry.';
      // The POST may have committed before the connection dropped.
      const outcome = await reconcile(sentKeys, pending, cfg, message);
      statusMessage = outcome.confirmed && !outcome.unresolved
        ? 'Reconciled ' + outcome.confirmed + ' entr' +
          (outcome.confirmed === 1 ? 'y' : 'ies') + ' already on the server.'
        : message;
      announce(statusMessage);
    } finally {
      isSyncing = false;
      render();
    }
  }

  // ---------- Rendering --------------------------------------------------
  function renderStatus() {
    const pending = pendingEntries();
    el.pendingCount.textContent = String(pending.length);
    el.lastSync.textContent = state.lastSyncAt ? formatTimestamp(state.lastSyncAt) : 'Never';
    el.syncStatus.textContent = statusMessage;
    el.syncNowBtn.disabled = isSyncing || !pending.length || !navigator.onLine || !getConfig();
    el.syncNowBtn.textContent = isSyncing ? 'Syncing…' : 'Sync now';
    el.connectionBadge.textContent = navigator.onLine ? 'Online' : 'Offline';
    el.connectionBadge.className = 'connection-badge ' + (navigator.onLine ? 'is-online' : 'is-offline');
    el.configWarning.hidden = !!getConfig();
  }

  function renderEntries() {
    const list = el.entriesList;
    list.textContent = ''; // clear without innerHTML (employee codes are user input)

    if (!state.entries.length) {
      const empty = document.createElement('li');
      empty.className = 'empty-state';
      empty.textContent = 'No entries yet. Save your first entry above.';
      list.appendChild(empty);
      return;
    }

    const sorted = state.entries.slice().sort((a, b) => {
      const byDate = String(b.work_date).localeCompare(String(a.work_date));
      return byDate || String(b.updated_at || '').localeCompare(String(a.updated_at || ''));
    });

    sorted.forEach(entry => {
      const card = document.createElement('li');
      card.className = 'entry-card';

      const top = document.createElement('div');
      top.className = 'entry-top';
      const who = document.createElement('div');
      const name = document.createElement('strong');
      name.textContent = entry.employee_code;
      const meta = document.createElement('span');
      meta.className = 'entry-meta';
      meta.textContent = formatDate(entry.work_date) + ' · v' + entry.version;
      who.appendChild(name);
      who.appendChild(meta);
      const badge = document.createElement('span');
      badge.className = 'status-badge status-' + entry.status;
      badge.textContent = statusLabel(entry.status);
      top.appendChild(who);
      top.appendChild(badge);
      card.appendChild(top);

      const details = document.createElement('p');
      details.className = 'entry-details';
      const moves = [entry.shelter1_moved ? 'S1' : null, entry.shelter2_moved ? 'S2' : null]
        .filter(Boolean).join('+') || 'none';
      const allocStr = (entry.broiler_allocations || []).map(a => 'F' + a.flock + ':' + formatNumber(a.feed_lbs) + 'lbs/' + a.mortality + 'mort').join(', ');
      details.textContent = 'Broiler ' + formatNumber(entry.broiler_feed_lbs) + ' lbs · Layer ' +
        formatNumber(entry.layer_feed_lbs) + ' lbs · L Mort ' + entry.layer_mortality_count +
        ' · B Mort ' + entry.broiler_mortality_count +
        ' · Eggs ' + entry.eggs_collected +
        ' · B.Labor ' + formatNumber(entry.broiler_labor_hours) +
        ' · L.Labor ' + formatNumber(entry.layer_labor_hours) +
        ' · Wash/Pack ' + formatNumber(entry.egg_wash_pack_hours) +
        ' hrs' + (allocStr ? ' · Flocks: ' + allocStr : '') + ' · Moves: ' + moves;
      card.appendChild(details);

      if (entry.status === 'synced' && entry.syncedAt) {
        const synced = document.createElement('p');
        synced.className = 'entry-sub';
        synced.textContent = 'Synced ' + formatTimestamp(entry.syncedAt);
        card.appendChild(synced);
      }
      if (entry.status === 'failed' && entry.lastError) {
        const error = document.createElement('p');
        error.className = 'entry-error';
        error.textContent = 'Last error: ' + entry.lastError;
        card.appendChild(error);
      }

      const editButton = document.createElement('button');
      editButton.type = 'button';
      editButton.className = 'btn btn-text edit-btn';
      editButton.dataset.id = entry.record_id;
      editButton.textContent = 'Edit';
      editButton.setAttribute('aria-label',
        'Edit entry for ' + entry.employee_code + ' on ' + entry.work_date);
      card.appendChild(editButton);

      list.appendChild(card);
    });
  }

  function render() {
    renderStatus();
    renderEntries();
  }

  function updateIdleStatus() {
    if (isSyncing) return;
    if (!getConfig()) statusMessage = 'Not configured — entries queued on this device';
    else if (!navigator.onLine) statusMessage = 'Offline — entries queued for sync';
    else if (pendingEntries().length) statusMessage = 'Ready to sync — ' + pendingEntries().length + ' pending';
    else statusMessage = 'All entries synced';
  }

  // ---------- Service worker / events -----------------------------------
  function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) return;
    const register = () => {
      navigator.serviceWorker.register('./sw.js')
        .then(() => console.log('Service worker registered.'))
        .catch(err => console.warn('Service worker registration failed.', err));
    };
    if (document.readyState === 'complete') register();
    else window.addEventListener('load', register);
  }

  function bindEvents() {
    el.entryForm.addEventListener('submit', onSubmit);
    el.cancelEditBtn.addEventListener('click', () => { resetForm(); updateIdleStatus(); renderStatus(); });
    el.editExistingBtn.addEventListener('click', () => {
      if (el.editExistingBtn.dataset.id) startEdit(el.editExistingBtn.dataset.id);
    });
    el.syncNowBtn.addEventListener('click', () => {
      // An explicit retry clears the automatic retry cap from earlier
      // transient failures so no row stays permanently marked failed.
      resetFailedEntries();
      syncQueue();
    });

    // Event delegation for the Edit buttons in Recent entries.
    el.entriesList.addEventListener('click', event => {
      const button = (event.target instanceof Element) ? event.target.closest('button[data-id]') : null;
      if (button) startEdit(button.dataset.id);
    });

    window.addEventListener('online', () => {
      // A new connection is a fresh chance: un-cap entries that only failed
      // because the network was down before.
      resetFailedEntries();
      statusMessage = 'Back online — retrying sync';
      renderStatus();
      syncQueue();
    });
    window.addEventListener('offline', () => {
      updateIdleStatus();
      renderStatus();
    });
  }

  function populateFlockSelects() {
    for (let i = 1; i <= 4; i++) {
      const sel = el['flock' + i + 'Id'];
      if (!sel) return;
      for (let f = 1; f <= 9; f++) {
        const opt = document.createElement('option');
        opt.value = String(f);
        opt.textContent = 'Flock ' + f;
        sel.appendChild(opt);
      }
    }
  }

  function init() {
    cacheDom();
    populateFlockSelects();
    state = loadState();
    resetForm(); // sets today's date and the "New entry" mode
    bindEvents();
    updateIdleStatus();
    render();
    registerServiceWorker();

    // Periodic retry while the page stays open; also retry on 'online'.
    setInterval(syncQueue, RETRY_INTERVAL_MS);
    if (navigator.onLine && pendingEntries().length) syncQueue();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
