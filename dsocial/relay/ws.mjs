// WebSocket server for the relay: RFC 6455, no outside packages.
// From DogeWorld's live server (dogeworld/realtime/server.mjs), plus messages in several frames, which browsers use for
// larger ones, and keep-alive pings.
import crypto from 'node:crypto';

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

function frame(data, opcode = 1) {
  const n = data.length;
  let head;
  if (n < 126) head = Buffer.from([0x80 | opcode, n]);
  else if (n < 65536) { head = Buffer.alloc(4); head[1] = 126; head.writeUInt16BE(n, 2); }
  else { head = Buffer.alloc(10); head[1] = 127; head.writeBigUInt64BE(BigInt(n), 2); }
  head[0] = 0x80 | opcode;
  return Buffer.concat([head, data]);
}

export class Conn {
  constructor(socket, { maxMessage, maxWaiting }) {
    Object.assign(this, { socket, maxMessage, maxWaiting, buf: Buffer.alloc(0), parts: [], size: 0, closed: false, heard: Date.now() });
    this.onmessage = this.onclose = () => {};
    socket.setNoDelay(true);
    socket.setTimeout(0);
    socket.on('data', (d) => this.read(d));
    socket.on('close', () => this.end());
    socket.on('error', () => this.end());
  }
  send(text) {
    if (this.closed) return;
    if (this.socket.writableLength > this.maxWaiting) return this.close(1008, 'too slow');
    this.socket.write(frame(Buffer.from(text, 'utf8')));
  }
  ping() { if (!this.closed) this.socket.write(frame(Buffer.alloc(0), 9)); }
  close(code = 1000, reason = '') {
    if (this.closed) return;
    const p = Buffer.alloc(2 + Buffer.byteLength(reason)); p.writeUInt16BE(code, 0); p.write(reason, 2);
    this.socket.end(frame(p, 8));
    this.end();
  }
  end() {
    if (this.closed) return;
    this.closed = true;
    setTimeout(() => this.socket.destroy(), 200).unref();
    this.onclose();
  }
  read(chunk) {
    if (this.closed) return;
    this.heard = Date.now();
    this.buf = this.buf.length ? Buffer.concat([this.buf, chunk]) : chunk;
    while (!this.closed && this.buf.length >= 2) {
      const [b0, b1] = this.buf, fin = b0 & 0x80, op = b0 & 0x0f;
      let len = b1 & 0x7f, off = 2;
      if (b0 & 0x70) return this.close(1002, 'extensions not agreed');
      if (!(b1 & 0x80)) return this.close(1002, 'unmasked');
      if (len === 126) { if (this.buf.length < 4) return; len = this.buf.readUInt16BE(2); off = 4; }
      else if (len === 127) { if (this.buf.length < 10) return; len = Number(this.buf.readBigUInt64BE(2)); off = 10; }
      if (op >= 8 && (len > 125 || !fin)) return this.close(1002, 'bad control frame');
      if (this.size + len > this.maxMessage) return this.close(1009, 'too big');
      if (this.buf.length < off + 4 + len) return;
      const data = Buffer.from(this.buf.subarray(off + 4, off + 4 + len));
      for (let i = 0; i < len; i++) data[i] ^= this.buf[off + (i & 3)];
      this.buf = this.buf.subarray(off + 4 + len);
      if (op === 8) return this.close(1000);
      if (op === 9) { this.socket.write(frame(data, 10)); continue; }
      if (op === 10) continue;
      if (op !== (this.parts.length ? 0 : 1)) return this.close(1003, 'text only');
      this.parts.push(data); this.size += len;
      if (this.parts.length > 1000) return this.close(1009, 'too many parts');
      if (!fin) continue;
      const all = Buffer.concat(this.parts);
      this.parts = []; this.size = 0;
      let text;
      try { text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(all); } catch { return this.close(1007, 'not UTF-8'); }
      this.onmessage(text);
    }
  }
}

/** Answers an upgrade request. Null, with the socket closed, when it isn't a WebSocket one. */
export function accept(req, socket, limits) {
  const key = req.headers['sec-websocket-key'];
  if (!/websocket/i.test(req.headers.upgrade || '') || req.headers['sec-websocket-version'] !== '13' || !/^[A-Za-z0-9+/]{22}==$/.test(key || '')) {
    socket.end('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n');
    return null;
  }
  const answer = crypto.createHash('sha1').update(key + GUID).digest('base64');
  socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${answer}\r\n\r\n`);
  return new Conn(socket, limits);
}
