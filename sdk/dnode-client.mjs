// MIT licence, (c) 2026 Bâtisseurs Entrepreneurs Inc. Full text: https://github.com/bossbuilders/dogecoin.store/blob/main/sdk/LICENSE
// Ðnode services from JavaScript (Node 18+). One file, no dependencies. Keep the key on a server, never in a web page.
//   const d = new Dnode('https://dogecoin.store', process.env.DNODE_KEY);
//   const job = await d.run('sum', '1 2 3', { requestKey: 'order-42' });   // the same requestKey never runs or bills twice
//   console.log(job.output.toString());
export class DnodeError extends Error {}
export class Dnode {
  #key;
  constructor(base, key) {
    if (!/^https:\/\/|^http:\/\/(127\.0\.0\.1|localhost)/.test(base)) throw new DnodeError('Use https, so the key can’t be read on the way.');
    this.base = base.replace(/\/$/, '') + '/network/api/v1'; this.#key = key;
  }
  async call(path, body) {
    const headers = { Accept: 'application/json' };
    if (this.#key && path.startsWith('/services')) headers.Authorization = `Bearer ${this.#key}`;
    if (body) headers['Content-Type'] = 'application/json';
    let r;
    try { r = await fetch(this.base + path, { method: body ? 'POST' : 'GET', headers, body: body && JSON.stringify(body), signal: AbortSignal.timeout(30000) }); } catch (e) { throw new DnodeError(`Ðnode can’t be reached: ${e.message}`); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new DnodeError(j.error || `HTTP ${r.status}`);
    return j;
  }
  async submit(runner, data, { private: priv = false, requestKey } = {}) { return (await this.call('/services/jobs', { runner, input_base64: Buffer.from(data).toString('base64'), private: priv, request_key: requestKey })).id; }
  async job(id) { const { job } = await this.call(`/services/jobs/${id}`); if (job.output_base64 != null) job.output = Buffer.from(job.output_base64, 'base64'); delete job.output_base64; return job; }
  async wait(id, { timeout = 600, every = 3 } = {}) {
    for (const end = Date.now() + timeout * 1000; ;) {
      const j = await this.job(id);
      if (j.status === 'done') return j;
      if (['failed', 'cancelled'].includes(j.status)) throw new DnodeError(j.detail || j.status);
      if (Date.now() > end) throw new DnodeError(`Still ${j.status} after ${timeout} seconds (job ${id}).`);
      await new Promise((ok) => setTimeout(ok, every * 1000));
    }
  }
  async run(runner, data, o = {}) { return this.wait(await this.submit(runner, data, o), o); }
  async ask(model, prompt, o = {}) { const { id } = await this.call('/services/ai', { model, prompt, private: !!o.private, request_key: o.requestKey }); return (await this.wait(id, o)).output.toString(); }
  async models() { return (await this.call('/services/models')).models; }
  async asset(id) { return (await this.call(`/assets/${id}`)).asset; }
}
