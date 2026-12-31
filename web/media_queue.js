/*
 * RBF Daily Production — IndexedDB-backed queue for video clip uploads.
 *
 * Text entries are offline-first via localStorage; video blobs are too large
 * for localStorage, so they live here and are drained by app.js when online.
 * A clip row tracks its own upload lifecycle independently of the production
 * entry it belongs to.
 */
(function () {
  'use strict';

  const DB_NAME = 'rbf.mediaQueue.v1';
  const DB_VERSION = 1;
  const STORE = 'clips';

  function openDB() {
    return new Promise((resolve, reject) => {
      if (!('indexedDB' in window)) { reject(new Error('IndexedDB unavailable')); return; }
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = (e) => {
        const db = e.target.result;
        if (!db.objectStoreNames.contains(STORE)) {
          const s = db.createObjectStore(STORE, { keyPath: 'localId' });
          s.createIndex('byStatus', 'status', { unique: false });
          s.createIndex('byEntry', 'entryKey', { unique: false });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  function tx(mode) {
    return openDB().then(db => {
      const t = db.transaction(STORE, mode);
      const store = t.objectStore(STORE);
      return { db, t, store };
    });
  }

  function uid() {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID();
    return 'local-' + Math.random().toString(36).slice(2) + Date.now().toString(36);
  }

  const api = {
    async addClip(clip) {
      const { store, t } = await tx('readwrite');
      const row = Object.assign({ localId: uid(), status: 'pending', attempts: 0, error: '', serverId: null, createdAt: new Date().toISOString() }, clip);
      return new Promise((resolve, reject) => {
        const r = store.add(row);
        r.onsuccess = () => resolve(row);
        r.onerror = () => reject(r.error);
      });
    },
    async listAll() {
      const { store } = await tx('readonly');
      return new Promise((resolve, reject) => {
        const r = store.getAll();
        r.onsuccess = () => resolve(r.result || []);
        r.onerror = () => reject(r.error);
      });
    },
    async listPending() {
      const all = await this.listAll();
      return all.filter(c => c.status === 'pending' || c.status === 'failed');
    },
    async get(localId) {
      const { store } = await tx('readonly');
      return new Promise((resolve, reject) => {
        const r = store.get(localId);
        r.onsuccess = () => resolve(r.result || null);
        r.onerror = () => reject(r.error);
      });
    },
    async update(localId, patch) {
      const row = await this.get(localId);
      if (!row) return null;
      const updated = Object.assign({}, row, patch);
      const { store } = await tx('readwrite');
      return new Promise((resolve, reject) => {
        const r = store.put(updated);
        r.onsuccess = () => resolve(updated);
        r.onerror = () => reject(r.error);
      });
    },
    async remove(localId) {
      const { store } = await tx('readwrite');
      return new Promise((resolve, reject) => {
        const r = store.delete(localId);
        r.onsuccess = () => resolve(true);
        r.onerror = () => reject(r.error);
      });
    },
    async clearDone() {
      const all = await this.listAll();
      await Promise.all(all.filter(c => c.status === 'done' || c.status === 'uploaded')
        .map(c => this.remove(c.localId)));
    }
  };

  window.RBFMediaQueue = api;
})();
