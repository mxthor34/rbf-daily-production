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
  const SCHEMA = 2;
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

  // Media (short video clips attached to a daily log).
  const MAX_CLIPS_PER_ENTRY = 6;
  const MAX_CLIP_BYTES = 100 * 1024 * 1024;   // 100 MB per clip (matches DB check)
  const MAX_CLIP_SECONDS = 30;                 // recommended per-clip cap
  const MAX_DAY_CLIP_SECONDS = 120;            // hard daily cap (matches DB check)
  const ALLOWED_CLIP_TYPES = ['video/mp4', 'video/quicktime', 'video/webm', 'video/x-m4v'];
  const CLIPS_BUCKET = 'rbf-production-clips';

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
    { id: 'layerFeedLbs', key: 'layer_feed_lbs', label: 'Layer Feed Used', integer: false, max: LIMITS.layer_feed_lbs },
    { id: 'layerMortalityCount', key: 'layer_mortality_count', label: 'Layer Mortality Count', integer: true, max: LIMITS.layer_mortality_count },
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
  let selectedClips = []; // File objects staged for upload on next submit
  let postedVideoByDate = {}; // work_date -> [{platform,url,status}]
  let isSyncing = false;
  let statusMessage = 'Starting…';
  let announceTimer = null;

  // ---------- Small helpers ---------------------------------------------
  function cacheDom() {
    [
      'configWarning', 'storageWarning', 'connectionBadge', 'pendingCount',
      'lastSync', 'syncStatus', 'syncNowBtn', 'formHeading', 'cancelEditBtn',
      'duplicateWarning', 'duplicateMessage', 'editExistingBtn', 'entryForm',
      'employeeCode', 'workDate', 'layerFeedLbs',
      'layerMortalityCount', 'eggsCollected',
      'broilerLaborHours', 'layerLaborHours', 'eggWashPackHours',
      'hoursWorked', 'shelter1Moved', 'shelter2Moved',
      'flock1Id', 'flock1Feed', 'flock1Mortality',
      'flock2Id', 'flock2Feed', 'flock2Mortality',
      'flock3Id', 'flock3Feed', 'flock3Mortality',
      'flock4Id', 'flock4Feed', 'flock4Mortality',
      'clipFiles', 'clipList', 'clipUploadProgress',
      'addClipBtn',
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
      // Media: server-side production_media ids + locally queued clip ids.
      clip_server_ids: Array.isArray(raw.clip_server_ids) ? raw.clip_server_ids : [],
      clip_local_ids: Array.isArray(raw.clip_local_ids) ? raw.clip_local_ids : [],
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
      if (!parsed || !Array.isArray(parsed.entries)) return defaultState();
      if (parsed.schema !== 1 && parsed.schema !== SCHEMA) return defaultState();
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
        values[f.key] = 0;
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
    // Generic broiler feed/mortality derived from flock allocations (legacy fields).
    values.broiler_feed_lbs = allocations.reduce((a, x) => a + (x.feed_lbs || 0), 0);
    values.broiler_mortality_count = allocations.reduce((a, x) => a + (x.mortality || 0), 0);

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

  // ---------- Media (clip) helpers --------------------------------------
  function formatBytes(n) {
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / (1024 * 1024)).toFixed(1) + ' MB';
  }

  function readVideoMeta(file) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const v = document.createElement('video');
      v.preload = 'metadata';
      v.muted = true;
      v.onloadedmetadata = () => {
        const meta = { duration: v.duration || 0, width: v.videoWidth || 0, height: v.videoHeight || 0 };
        URL.revokeObjectURL(url);
        resolve(meta);
      };
      v.onerror = () => { URL.revokeObjectURL(url); resolve({ duration: 0, width: 0, height: 0 }); };
      v.src = url;
    });
  }

  function validateClip(file) {
    if (ALLOWED_CLIP_TYPES.indexOf(file.type) === -1) {
      return 'Unsupported format: ' + (file.type || 'unknown');
    }
    if (file.size > MAX_CLIP_BYTES) {
      return 'Clip exceeds ' + formatBytes(MAX_CLIP_BYTES);
    }
    return null;
  }

  function renderStagedClips() {
    const list = el.clipList;
    list.textContent = '';
    selectedClips.forEach((c, idx) => {
      const li = document.createElement('li');
      const name = document.createElement('span');
      name.className = 'clip-name';
      name.textContent = c.file.name;
      const meta = document.createElement('span');
      meta.className = 'clip-meta';
      meta.textContent = formatBytes(c.file.size) + ' · ' + (c.duration ? c.duration.toFixed(1) + 's' : '…');
      const cap = document.createElement('input');
      cap.type = 'text';
      cap.className = 'clip-caption';
      cap.placeholder = 'Caption for this clip (optional)';
      cap.value = c.caption || '';
      cap.maxLength = 200;
      cap.addEventListener('input', () => { selectedClips[idx].caption = cap.value; });
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'clip-remove';
      btn.textContent = 'Remove';
      btn.dataset.idx = String(idx);
      btn.addEventListener('click', () => {
        selectedClips.splice(idx, 1);
        renderStagedClips();
      });
      li.appendChild(name);
      li.appendChild(meta);
      li.appendChild(cap);
      li.appendChild(btn);
      list.appendChild(li);
    });
  }

  async function stageClipFiles(fileList) {
    const files = Array.from(fileList || []);
    const errors = [];
    for (const f of files) {
      if (selectedClips.length >= MAX_CLIPS_PER_ENTRY) {
        errors.push('Maximum ' + MAX_CLIPS_PER_ENTRY + ' clips per entry.');
        break;
      }
      const vErr = validateClip(f);
      if (vErr) { errors.push(f.name + ': ' + vErr); continue; }
      const meta = await readVideoMeta(f);
      if (meta.duration > MAX_CLIP_SECONDS) {
        errors.push(f.name + ': clip longer than ' + MAX_CLIP_SECONDS + 's');
        continue;
      }
      selectedClips.push({ file: f, duration: meta.duration, width: meta.width, height: meta.height, caption: '' });
    }
    renderStagedClips();
    if (errors.length) {
      el.clipFilesError.textContent = errors.join(' ');
      el.clipFilesError.hidden = false;
    } else {
      el.clipFilesError.hidden = true;
      el.clipFilesError.textContent = '';
    }
  }

  function clearStagedClips() {
    selectedClips = [];
    if (el.clipFiles) el.clipFiles.value = '';
    renderStagedClips();
    if (el.clipFilesError) { el.clipFilesError.hidden = true; el.clipFilesError.textContent = ''; }
  }

  // Upload a single staged clip. Returns { serverId } on success or { localId } if queued.
  async function uploadOneClip(clip, recordId, workDate, employeeCode, cfg) {
    const localId = (window.RBFMediaQueue ? await window.RBFMediaQueue.addClip({
      blob: clip.file,
      name: clip.file.name,
      type: clip.file.type,
      size: clip.file.size,
      duration: clip.duration,
      width: clip.width,
      height: clip.height,
      caption: clip.caption || '',
      workDate: workDate,
      employeeCode: employeeCode,
      entryKey: workDate + '|' + String(employeeCode).toLowerCase(),
      recordId: recordId
    }) : null);

    // If offline or no config, leave queued.
    if (!cfg || !navigator.onLine) {
      return { localId: localId ? localId.localId : null, queued: true };
    }

    try {
      // 1. Upload bytes to Storage.
      const ext = (clip.file.name.split('.').pop() || 'mp4').toLowerCase();
      const path = 'raw/' + workDate + '/' + encodeURIComponent(employeeCode) + '/' + (crypto.randomUUID ? crypto.randomUUID() : String(Date.now())) + '.' + ext;
      const uploadUrl = cfg.url + '/storage/v1/object/' + CLIPS_BUCKET + '/' + path.split('/').map(encodeURIComponent).join('/');
      // Simpler: use path with slashes; Supabase accepts nested paths in the object name.
      const upRes = await fetch(cfg.url + '/storage/v1/object/' + CLIPS_BUCKET + '/' + path, {
        method: 'POST',
        headers: {
          'apikey': cfg.key,
          'Authorization': 'Bearer ' + cfg.key,
          'Content-Type': clip.file.type || 'video/mp4',
          'x-upsert': 'false'
        },
        body: clip.file
      });
      if (!upRes.ok) throw new Error('storage upload HTTP ' + upRes.status);

      // 2. Insert production_media row.
      const mediaPayload = {
        record_id: recordId,
        work_date: workDate,
        employee_code: employeeCode,
        bucket: CLIPS_BUCKET,
        storage_path: path,
        original_name: clip.file.name,
        mime_type: clip.file.type || 'video/mp4',
        size_bytes: clip.file.size,
        duration_sec: clip.duration,
        width: clip.width,
        height: clip.height,
        caption: clip.caption || '',
        status: 'uploaded'
      };
      let rowRes = await fetch(cfg.url + '/rest/v1/production_media', {
        method: 'POST',
        headers: {
          'apikey': cfg.key,
          'Authorization': 'Bearer ' + cfg.key,
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'Accept-Profile': 'rbf',
          'Content-Profile': 'rbf',
          'Prefer': 'return=representation'
        },
        body: JSON.stringify(mediaPayload)
      });
      // If the production row isn't on the server yet (FK), retry unlinked.
      if (!rowRes.ok && rowRes.status === 409) {
        mediaPayload.record_id = null;
        rowRes = await fetch(cfg.url + '/rest/v1/production_media', {
          method: 'POST',
          headers: {
            'apikey': cfg.key,
            'Authorization': 'Bearer ' + cfg.key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Accept-Profile': 'rbf',
            'Content-Profile': 'rbf',
            'Prefer': 'return=representation'
          },
          body: JSON.stringify(mediaPayload)
        });
      }
      if (!rowRes.ok) throw new Error('media row HTTP ' + rowRes.status);
      const rows = await rowRes.json();
      const serverId = (Array.isArray(rows) && rows[0]) ? rows[0].id : null;
      if (localId && localId.localId && window.RBFMediaQueue) {
        await window.RBFMediaQueue.update(localId.localId, { status: 'done', serverId: serverId });
      }
      return { serverId: serverId, localId: localId ? localId.localId : null, queued: false };
    } catch (err) {
      if (localId && localId.localId && window.RBFMediaQueue) {
        await window.RBFMediaQueue.update(localId.localId, { status: 'failed', error: String(err && err.message || err) });
      }
      console.error('Clip upload failed, left queued:', err);
      return { serverId: null, localId: localId ? localId.localId : null, queued: true };
    }
  }

  async function uploadStagedClips(recordId, workDate, employeeCode, clips) {
    const list = clips || selectedClips;
    const cfg = getConfig();
    const serverIds = [];
    const localIds = [];
    const progress = el.clipUploadProgress;
    if (progress) { progress.hidden = false; progress.value = 0; }
    const total = list.length || 1;
    for (let i = 0; i < list.length; i++) {
      const res = await uploadOneClip(list[i], recordId, workDate, employeeCode, cfg);
      if (res.serverId) serverIds.push(res.serverId);
      if (res.localId) localIds.push(res.localId);
      if (progress) progress.value = Math.round(((i + 1) / total) * 100);
    }
    if (progress) { progress.hidden = true; progress.value = 0; }
    return { serverIds, localIds };
  }

  async function drainMediaQueue() {
    if (!window.RBFMediaQueue) return;
    const cfg = getConfig();
    if (!cfg || !navigator.onLine) return;
    const pending = await window.RBFMediaQueue.listPending();
    for (const c of pending) {
      try {
        const ext = (c.name.split('.').pop() || 'mp4').toLowerCase();
        const path = 'raw/' + c.workDate + '/' + encodeURIComponent(c.employeeCode) + '/' + (crypto.randomUUID ? crypto.randomUUID() : String(Date.now())) + '.' + ext;
        const upRes = await fetch(cfg.url + '/storage/v1/object/' + CLIPS_BUCKET + '/' + path, {
          method: 'POST',
          headers: {
            'apikey': cfg.key,
            'Authorization': 'Bearer ' + cfg.key,
            'Content-Type': c.type || 'video/mp4'
          },
          body: c.blob
        });
        if (!upRes.ok) throw new Error('storage HTTP ' + upRes.status);
        const drainPayload = {
          record_id: c.recordId,
          work_date: c.workDate,
          employee_code: c.employeeCode,
          bucket: CLIPS_BUCKET,
          storage_path: path,
          original_name: c.name,
          mime_type: c.type || 'video/mp4',
          size_bytes: c.size,
          duration_sec: c.duration,
          width: c.width,
          height: c.height,
          caption: c.caption || '',
          status: 'uploaded'
        };
        let rowRes = await fetch(cfg.url + '/rest/v1/production_media', {
          method: 'POST',
          headers: {
            'apikey': cfg.key,
            'Authorization': 'Bearer ' + cfg.key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Accept-Profile': 'rbf',
            'Content-Profile': 'rbf',
            'Prefer': 'return=representation'
          },
          body: JSON.stringify(drainPayload)
        });
        if (!rowRes.ok && rowRes.status === 409) {
          drainPayload.record_id = null;
          rowRes = await fetch(cfg.url + '/rest/v1/production_media', {
            method: 'POST',
            headers: {
              'apikey': cfg.key,
              'Authorization': 'Bearer ' + cfg.key,
              'Content-Type': 'application/json',
              'Accept': 'application/json',
              'Accept-Profile': 'rbf',
              'Content-Profile': 'rbf',
              'Prefer': 'return=representation'
            },
            body: JSON.stringify(drainPayload)
          });
        }
        if (!rowRes.ok) throw new Error('media row HTTP ' + rowRes.status);
        const rows = await rowRes.json();
        const serverId = (Array.isArray(rows) && rows[0]) ? rows[0].id : null;
        // Link server id back to the local production entry if it exists.
        if (serverId) {
          const entry = state.entries.find(e => e.record_id === c.recordId);
          if (entry) {
            if (!entry.clip_server_ids) entry.clip_server_ids = [];
            if (entry.clip_server_ids.indexOf(serverId) === -1) entry.clip_server_ids.push(serverId);
            // remove from pending
            if (entry.clip_local_ids) {
              entry.clip_local_ids = entry.clip_local_ids.filter(x => x !== c.localId);
            }
            saveState();
          }
        }
        await window.RBFMediaQueue.update(c.localId, { status: 'done', serverId: serverId });
      } catch (err) {
        await window.RBFMediaQueue.update(c.localId, { status: 'failed', error: String(err && err.message || err), attempts: (c.attempts || 0) + 1 });
      }
    }
  }

  // ---------- Form modes -------------------------------------------------
  function resetForm() {
    editingId = null;
    clearStagedClips();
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
    clearStagedClips();
    clearErrors();
    el.duplicateWarning.hidden = true;
    el.employeeCode.value = entry.employee_code;
    el.workDate.value = entry.work_date;
    el.layerFeedLbs.value = entry.layer_feed_lbs;
    el.layerMortalityCount.value = entry.layer_mortality_count;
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

  async function onSubmit(event) {
    event.preventDefault();
    clearErrors();

    const result = readAndValidate();
    if (Object.keys(result.errors).length) {
      showErrors(result.errors);
      focusFirstError(result.errors);
      announce('Please fix the highlighted fields.');
      return;
    }

    // Multiple submissions by the same person on the same day: the most recent
    // replaces the previous one (version increments).
    const duplicate = findDuplicate(result.values.employee_code, result.values.work_date, editingId);
    if (duplicate) {
      // Reuse the existing record_id and increment its version instead of
      // creating a second entry.
      editingId = duplicate.record_id;
    }
    el.duplicateWarning.hidden = true;

    const now = new Date().toISOString();
    let recordId = editingId;
    let workDate = result.values.work_date;
    let employeeCode = result.values.employee_code;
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
      recordId = uuidv4();
      state.entries.unshift(Object.assign({
        record_id: recordId,
        farm: FARM,
        version: 1,
        updated_at: now,
        status: 'pending',
        attempts: 0,
        lastError: '',
        queuedAt: now,
        syncedAt: null,
        clip_server_ids: [],
        clip_local_ids: []
      }, result.values));
      announce('Entry saved and queued for sync.');
    }

    // Ensure media arrays exist on the saved entry.
    const savedIndex = state.entries.findIndex(e => e.record_id === recordId);
    if (savedIndex !== -1) {
      if (!Array.isArray(state.entries[savedIndex].clip_server_ids)) state.entries[savedIndex].clip_server_ids = [];
      if (!Array.isArray(state.entries[savedIndex].clip_local_ids)) state.entries[savedIndex].clip_local_ids = [];
    }

    // Capture staged clips before resetForm() clears them.
    const stagedClips = selectedClips.slice();
    selectedClips = [];

    saveState();
    resetForm();
    render();

    // Sync the production entry first so the production_media foreign key
    // (record_id -> daily_production.record_id) can be satisfied, then upload
    // any staged clips.
    try {
      await syncQueue();
    } catch (err) {
      console.error('Sync failed before clip upload:', err);
    }

    if (stagedClips.length) {
      try {
        const { serverIds, localIds } = await uploadStagedClips(recordId, workDate, employeeCode, stagedClips);
        const idx = state.entries.findIndex(e => e.record_id === recordId);
        if (idx !== -1) {
          if (serverIds.length) {
            state.entries[idx].clip_server_ids = (state.entries[idx].clip_server_ids || []).concat(serverIds);
          }
          if (localIds.length) {
            state.entries[idx].clip_local_ids = (state.entries[idx].clip_local_ids || []).concat(localIds);
          }
          saveState();
          render();
          if (serverIds.length || localIds.length) {
            announce('Uploaded ' + (serverIds.length + localIds.length) + ' clip(s).');
          }
        }
      } catch (err) {
        console.error('Clip upload batch failed:', err);
      }
    }

    // attempt immediately when online (media queue drain)
    drainMediaQueue();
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
      'Accept': 'application/json',
      'Accept-Profile': 'rbf',
      'Content-Profile': 'rbf'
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
      'Content-Type': 'application/json',
      'Accept-Profile': 'rbf',
      'Content-Profile': 'rbf'
    };
    if (upsert) headers['Prefer'] = UPSERT_PREFER;
    return fetch(url, { method: 'POST', headers: headers, body: JSON.stringify(body) });
  }

  async function syncOneEntry(cfg, entry) {
    // Returns true on success. Tries insert first; on 409 (duplicate) falls back
    // to a PATCH update by (work_date, employee_code), which works under RLS
    // where upsert (merge-duplicates) is rejected.
    const rec = toApiRecord(entry);
    const key = entryKey(entry);
    try {
      let res = await fetch(cfg.url + API_PATH, {
        method: 'POST',
        headers: {
          'apikey': cfg.key,
          'Authorization': 'Bearer ' + cfg.key,
          'Content-Type': 'application/json',
          'Accept-Profile': 'rbf',
          'Content-Profile': 'rbf'
        },
        body: JSON.stringify(rec)
      });
      if (res.ok) return true;
      if (res.status === 409) {
        // Duplicate person/day: update the existing row instead. Use case-insensitive
        // match on employee_code (ilike) so casing differences still resolve, and
        // request representation back to confirm rows were actually updated (a
        // bare 204 can mean zero rows matched).
        const q = '?work_date=eq.' + encodeURIComponent(entry.work_date) +
                  '&employee_code=ilike.' + encodeURIComponent(entry.employee_code);
        const pres = await fetch(cfg.url + API_PATH + q, {
          method: 'PATCH',
          headers: {
            'apikey': cfg.key,
            'Authorization': 'Bearer ' + cfg.key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Accept-Profile': 'rbf',
            'Content-Profile': 'rbf',
            'Prefer': 'return=representation'
          },
          body: JSON.stringify(rec)
        });
        if (pres.ok) {
          try {
            const rows = await pres.json();
            if (Array.isArray(rows) && rows.length > 0) return true;
          } catch (_) {}
          // No rows returned — PATCH matched nothing; treat as failure.
          console.error('PATCH matched no rows for', key);
          return false;
        }
        console.error('PATCH failed for', key, pres.status, await responseDetail(pres));
        return false;
      }
      console.error('POST failed for', key, res.status, await responseDetail(res));
      return false;
    } catch (err) {
      console.error('Network error syncing', key, err);
      return false;
    }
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

    const sentKeys = new Set(pending.map(entryKey));
    const succeededKeys = new Set();
    const failedKeys = new Set();
    for (const entry of pending) {
      const ok = await syncOneEntry(cfg, entry);
      if (ok) succeededKeys.add(entryKey(entry));
      else failedKeys.add(entryKey(entry));
    }

    if (succeededKeys.size) markSynced(succeededKeys);
    if (failedKeys.size) markRetryable(failedKeys, 'Sync failed — entries kept for retry.', true);

    if (failedKeys.size === 0) {
      statusMessage = 'Synced ' + pending.length + ' entr' + (pending.length === 1 ? 'y' : 'ies') +
        ' at ' + formatTimestamp(state.lastSyncAt || new Date().toISOString());
      announce(statusMessage);
    } else if (succeededKeys.size > 0) {
      statusMessage = 'Synced ' + succeededKeys.size + ' of ' + pending.length + ' entries.';
      announce(statusMessage);
    } else {
      statusMessage = 'Sync failed — entries kept for retry.';
      announce(statusMessage);
    }

    isSyncing = false;
    render();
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

  async function refreshPostedVideos() {
    const cfg = getConfig();
    if (!cfg) return;
    const dates = Array.from(new Set(state.entries.map(e => e.work_date))).filter(Boolean);
    if (!dates.length) return;
    try {
      const q = 'work_date=in.(' + dates.map(d => '"' + d + '"').join(',') + ')&select=work_date,platform,external_url,status';
      const res = await fetch(cfg.url + '/rest/v1/social_posts?' + q, {
        headers: {
          'apikey': cfg.key,
          'Authorization': 'Bearer ' + cfg.key,
          'Accept': 'application/json',
          'Accept-Profile': 'rbf'
        }
      });
      if (!res.ok) return;
      const rows = await res.json();
      const map = {};
      (rows || []).forEach(r => {
        if (r.external_url) {
          map[r.work_date] = map[r.work_date] || [];
          map[r.work_date].push({ platform: r.platform, url: r.external_url, status: r.status });
        }
      });
      postedVideoByDate = map;
      renderEntries();
    } catch (err) {
      console.warn('Could not load posted videos:', err);
    }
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
        ' hrs' + (allocStr ? ' · Flocks: ' + allocStr : '') + ' · Moves: ' + moves +
       ' · Clips: ' + ((entry.clip_server_ids || []).length + (entry.clip_local_ids || []).length);
      card.appendChild(details);

      const posted = postedVideoByDate[entry.work_date];
      if (posted && posted.length) {
        const v = document.createElement('p');
        v.className = 'entry-sub';
        posted.forEach(p => {
          const a = document.createElement('a');
          a.href = p.url;
          a.target = '_blank';
          a.rel = 'noopener';
          a.textContent = (p.platform || 'video') + ' ↗';
          v.appendChild(a);
          v.appendChild(document.createTextNode('  '));
        });
        card.appendChild(v);
      }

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
    if (el.addClipBtn) {
      el.addClipBtn.addEventListener('click', () => { if (el.clipFiles) el.clipFiles.click(); });
    }
    if (el.clipFiles) {
      el.clipFiles.addEventListener('change', (e) => {
        stageClipFiles(e.target.files);
        e.target.value = '';
      });
    }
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
      drainMediaQueue();
      refreshPostedVideos();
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
    setInterval(drainMediaQueue, RETRY_INTERVAL_MS);
    if (navigator.onLine && pendingEntries().length) syncQueue();
    if (navigator.onLine) drainMediaQueue();
    if (navigator.onLine) refreshPostedVideos();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
