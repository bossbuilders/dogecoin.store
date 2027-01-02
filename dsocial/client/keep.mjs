// What this browser keeps for ÐSocial: its keys, its place in its own chain, and things still to be sent.
// The signing key and the locking key can't be copied out, not even by this page.

/** In memory only, for tests and for browsers that won't store anything. */
export class MemoryKeep {
  constructor() { this.all = new Map(); }
  async get(k) { return this.all.get(k); }
  async set(k, v) { this.all.set(k, v); }
  async del(k) { this.all.delete(k); }
  async keys(prefix = '') { return [...this.all.keys()].filter((k) => k.startsWith(prefix)).sort(); }
  async wipe() { this.all.clear(); }
}

export class BrowserKeep {
  constructor(name = 'dsocial') { this.name = name; }
  open() {
    return this.db ||= new Promise((ok, bad) => {
      const r = indexedDB.open(this.name, 1);
      r.onupgradeneeded = () => r.result.createObjectStore('keep');
      r.onsuccess = () => { r.result.onversionchange = () => { r.result.close(); this.db = null; }; ok(r.result); };
      r.onerror = () => { this.db = null; bad(r.error); };
    });
  }
  async run(mode, f) {
    const db = await this.open();
    return new Promise((ok, bad) => {
      const t = db.transaction('keep', mode, { durability: 'strict' }), r = f(t.objectStore('keep'));
      t.oncomplete = () => ok(r.result); t.onerror = t.onabort = () => bad(t.error || new Error('This browser couldn’t save.'));
    });
  }
  get(k) { return this.run('readonly', (s) => s.get(k)); }
  set(k, v) { return this.run('readwrite', (s) => s.put(v, k)); }
  del(k) { return this.run('readwrite', (s) => s.delete(k)); }
  async keys(prefix = '') { return (await this.run('readonly', (s) => s.getAllKeys(IDBKeyRange.bound(prefix, prefix + '\uffff')))).sort(); }
  async wipe() {
    const db = await this.open(); db.close(); this.db = null;
    await new Promise((ok, bad) => { const r = indexedDB.deleteDatabase(this.name); r.onsuccess = ok; r.onerror = () => bad(r.error); r.onblocked = () => bad(new Error('Close the other ÐSocial tabs first.')); });
  }
}
