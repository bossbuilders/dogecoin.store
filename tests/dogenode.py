"""A pretend Dogecoin node for tests: answers the few questions the ÐWeb gateway asks, about transactions put into it."""
import hashlib
import http.server
import json
import threading


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


class Node:
    def __init__(self):
        self.txs, self.waiting, self.height, self.calls, self.up, self.lie = {}, {}, 100, [], True, {}
        node = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                node.calls.append(q["method"])
                if not node.up:
                    return self.send_error(503)
                r, e = None, None
                if q["method"] == "getblockcount":
                    r = node.height
                else:
                    t = q["params"][0]
                    raw = node.txs.get(t) or node.waiting.get(t)
                    if raw:
                        r = {"hex": node.lie.get(t, raw).hex(), "confirmations": 3 if t in node.txs else 0}
                    else:
                        e = {"code": -5, "message": "No information available about transaction"}
                b = json.dumps({"result": r, "error": e, "id": 1}).encode()
                self.send_response(500 if e else 200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def conf(self, folder):
        p = folder / f"dogecoin-{self.http.server_port}.conf"
        p.write_text(f"rpcuser=u\nrpcpassword=p\nrpcport={self.http.server_port}\ntxindex=1\n")
        return str(p)

    def add(self, raw, confirmed=True):
        t = dsha(raw)[::-1].hex()
        (self.txs if confirmed else self.waiting)[t] = raw
        return t

    def mine(self):
        self.txs.update(self.waiting)
        self.waiting.clear()
        self.height += 1


def push(b):
    return (bytes([len(b)]) if len(b) < 76 else b"\x4c" + bytes([len(b)]) if len(b) < 256 else b"\x4d" + len(b).to_bytes(2, "little")) + b


def num(n):
    return b"\0" if n == 0 else bytes([0x50 + n]) if n <= 16 else push(n.to_bytes((n.bit_length() + 7) // 8, "little"))


SEED = [0]


def inscribe(node, ctype, data, confirmed=True):
    """The same shape ÐWallet makes. Returns the inscription id."""
    SEED[0] += 1
    parts = [data[i:i + 240] for i in range(0, len(data), 240)]
    items = [push(b"ord"), num(len(parts)), push(ctype.encode())]
    for i, p in enumerate(parts):
        items += [num(len(parts) - 1 - i), push(p)]
    groups = [items[:3 + 8]] + [items[i:i + 10] for i in range(11, len(items), 10)]
    prev = dsha(SEED[0].to_bytes(8, "big"))
    for g in groups:
        script = b"".join(g) + push(b"s" * 71) + push(b"l" * 40)
        n = len(script)
        raw = (b"\1\0\0\0\1" + prev + b"\0\0\0\0" + (bytes([n]) if n < 253 else b"\xfd" + n.to_bytes(2, "little")) + script + b"\xff" * 4
               + b"\1" + (100_000).to_bytes(8, "little") + b"\x19" + b"\x76\xa9\x14" + b"\1" * 20 + b"\x88\xac" + b"\0" * 4)
        prev = dsha(raw)
        node.add(raw, confirmed)
    return prev[::-1].hex() + "i0"


def site(node, files, confirmed=True, **more):
    """files: {path: (type, bytes)}. Returns (id of the list, {path: id})."""
    ids = {p: inscribe(node, t, b, confirmed) for p, (t, b) in files.items()}
    m = {"p": "dweb", "v": 1, "entry": "/index.html", "map": ids, "sha256": {p: hashlib.sha256(b).hexdigest() for p, (_, b) in files.items()}, **more}
    return inscribe(node, "application/json", json.dumps(m).encode(), confirmed), ids
