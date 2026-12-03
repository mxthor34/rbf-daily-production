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

  // Sensible upper bounds, mirrored by the min/max attributes in index.html.
  const LIMITS = {
    broiler_feed_lbs: 50000,
    layer_feed_lbs: 50000,
    layer_mortality_count: 100000,
    broiler_mortality_count: 100000,
    eggs_collected: 500000,
    hours_worked: 24
  };

  const NUMBER_FIELDS = [
    { id: 'broilerFeedLbs', key: 'broiler_feed_lbs', label: 'Broiler Feed Used', integer: false, max: LIMITS.broiler_feed_lbs },
    { id: 'layerFeedLbs', key: 'layer_feed_lbs', label: 'Layer Feed Used', integer: false, max: LIMITS.layer_feed_lbs },
    { id: 'layerMortalityCount', key: 'layer_mortality_count', label: 'Layer Mortality Count', integer: true, max: LIMITS.layer_mortality_count },
    { id: 'broilerMortalityCount', key: 'broiler_mortality_count', label: 'Broiler Mortality Count', integer: true, max: LIMITS.broiler_mortality_count },
    { id: 'eggsCollected', key: 'eggs_collected', label: 'Eggs collected', integer: true, max: LIMITS.eggs_collected },
    { id: 'hoursWorked', key: 'hours_worked', label: 'Hours worked', integer: false, max: LIMITS.hours_worked }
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
      shelter1_moved: raw.shelter1_moved === true,
      shelter2_moved: raw.shelter2_moved === true,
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
      hours_worked: entry.hours_worked,
      shelter1_moved: entry.shelter1_moved,
      shelter2_moved: entry.shelter2_moved,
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
    el.hoursWorked.value = entry.hours_worked;
    el.shelter1Moved.checked = entry.shelter1_moved;
    el.shelter2Moved.checked = entry.shelter2_moved;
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
  function markFailed(keys, message) {
    state.entries.forEach(entry => {
      if (!keys.has(entryKey(entry))) return; // edited during the request: leave it alone
      entry.status = 'failed';
      entry.attempts = (entry.attempts || 0) + 1;
      entry.lastError = message;
    });
    saveState();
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

    try {
      const response = await fetch(cfg.url + API_PATH, {
        method: 'POST',
        headers: {
          'apikey': cfg.key,
          'Authorization': 'Bearer ' + cfg.key,
          'Content-Type': 'application/json',
          'Prefer': 'resolution=merge-duplicates,return=minimal'
        },
        body: JSON.stringify(pending.map(toApiRecord))
      });

      if (response.ok) { // any 2xx counts as success
        const now = new Date().toISOString();
        state.entries.forEach(entry => {
          if (!sentKeys.has(entryKey(entry))) return;
          entry.status = 'synced';
          entry.syncedAt = now;
          entry.lastError = '';
          entry.attempts = 0;
        });
        state.lastSyncAt = now;
        saveState();
        statusMessage = 'Synced ' + pending.length + ' entr' + (pending.length === 1 ? 'y' : 'ies') +
          ' at ' + formatTimestamp(now);
        announce(statusMessage);
      } else {
        let detail = '';
        try { detail = (await response.text()).slice(0, 200); } catch (_) { /* empty body */ }
        const message = 'Server rejected sync (HTTP ' + response.status + ')' + (detail ? ': ' + detail : '');
        markFailed(sentKeys, message);
        statusMessage = 'Sync failed — entries kept for retry';
        announce(statusMessage + '. ' + message);
      }
    } catch (err) {
      const message = (err && err.message) ? err.message : 'Network error';
      markFailed(sentKeys, message);
      statusMessage = 'Sync failed — entries kept for retry';
      announce(statusMessage + '. ' + message);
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
      details.textContent = 'Broiler ' + formatNumber(entry.broiler_feed_lbs) + ' lbs · Layer ' +
        formatNumber(entry.layer_feed_lbs) + ' lbs · L Mort ' + entry.layer_mortality_count +
        ' · B Mort ' + entry.broiler_mortality_count +
        ' · Eggs ' + entry.eggs_collected + ' · ' + formatNumber(entry.hours_worked) +
        ' hrs · Moves: ' + moves;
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
    el.syncNowBtn.addEventListener('click', syncQueue);

    // Event delegation for the Edit buttons in Recent entries.
    el.entriesList.addEventListener('click', event => {
      const button = (event.target instanceof Element) ? event.target.closest('button[data-id]') : null;
      if (button) startEdit(button.dataset.id);
    });

    window.addEventListener('online', () => {
      statusMessage = 'Back online — retrying sync';
      renderStatus();
      syncQueue();
    });
    window.addEventListener('offline', () => {
      updateIdleStatus();
      renderStatus();
    });
  }

  function init() {
    cacheDom();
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
