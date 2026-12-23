//! Answers questions about Doginals, on this computer only. The addresses and fields match ord-dogecoin's, so the store and
//! the Ðnode program can use either.
//!
//! The one rule that matters: "no Doginals" is only ever said when it's certain. Anything else is an error, so a wallet
//! never spends a Doginal because ÐAWG was behind.
use crate::chain::{address, hash_from_hex, hex_rev, Hash, Tx};
use crate::db::{Db, V};
use crate::envelope::{assemble, first_kind, Content};
use crate::index::{checked_tx, on_coin, rec_by_id, Rec};
use crate::rpc::{q, Conf, Rpc, E, J};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicU32, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

const MAX_BODY: u64 = 32 << 20;
const MAX_CLIENTS: usize = 32;

pub struct Shared {
    pub db: String,
    pub conf: Conf,
    pub core_tip: AtomicU32,
}

struct Reply(u16, String, Vec<u8>);

fn json(code: u16, s: String) -> Reply {
    Reply(code, "application/json".into(), s.into_bytes())
}
fn unsure(why: &str) -> Reply {
    json(503, format!("{{\"error\":{}}}", q(why)))
}
fn missing(why: &str) -> Reply {
    json(404, format!("{{\"error\":{}}}", q(why)))
}
type R = Result<Reply, String>;

pub fn serve(l: TcpListener, sh: Arc<Shared>) {
    let busy = Arc::new(AtomicUsize::new(0));
    for s in l.incoming().flatten() {
        let (sh, busy) = (sh.clone(), busy.clone());
        if busy.fetch_add(1, Ordering::SeqCst) >= MAX_CLIENTS {
            busy.fetch_sub(1, Ordering::SeqCst);
            continue;
        }
        std::thread::spawn(move || {
            struct Leave(Arc<AtomicUsize>);
            impl Drop for Leave {
                fn drop(&mut self) {
                    self.0.fetch_sub(1, Ordering::SeqCst);
                }
            }
            let _leave = Leave(busy);
            let _ = client(s, &sh);
        });
    }
}

fn client(s: TcpStream, sh: &Shared) -> std::io::Result<()> {
    s.set_read_timeout(Some(Duration::from_secs(10)))?;
    s.set_write_timeout(Some(Duration::from_secs(30)))?;
    let mut r = BufReader::new(s).take(16 << 10); // the whole request
    let mut line = String::new();
    r.read_line(&mut line)?;
    let mut h = String::new();
    while r.read_line(&mut h)? > 2 {
        h.clear();
    }
    let mut p = line.split(' ');
    let (method, path) = (p.next().unwrap_or(""), p.next().unwrap_or(""));
    let Reply(code, kind, body) = match method {
        "GET" | "HEAD" => answer(sh, path.split('?').next().unwrap_or("")).unwrap_or_else(|e| unsure(&e)),
        _ => json(405, "{\"error\":\"read only\"}".into()),
    };
    let word = match code { 200 => "OK", 404 => "Not Found", 405 => "Method Not Allowed", 413 => "Content Too Large", _ => "Service Unavailable" };
    let mut s = r.into_inner().into_inner();
    write!(s, "HTTP/1.1 {code} {word}\r\nContent-Type: {kind}\r\nContent-Length: {}\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'\r\nConnection: close\r\n\r\n", body.len())?;
    if method == "GET" {
        s.write_all(&body)?;
    }
    s.flush()
}

fn tip(db: &Db) -> Result<(u32, Hash), String> {
    let mut t = None;
    db.each("SELECT height, hash FROM blocks ORDER BY height DESC LIMIT 1", &[], |s| { t = Some((s.i(0) as u32, s.b(1))); Ok(()) })?;
    let (h, x) = t.ok_or("ÐAWG hasn't read any blocks yet")?;
    Ok((h, x.try_into().map_err(|_| "damaged database")?))
}

fn answer(sh: &Shared, path: &str) -> R {
    let mut parts = path.trim_start_matches('/').splitn(2, '/');
    let (what, arg) = (parts.next().unwrap_or(""), parts.next().unwrap_or(""));
    let db = Db::open(&sh.db, false)?;
    db.exec("BEGIN")?; // one unchanging view of the database for the whole answer
    let mut rpc = Rpc::new(&sh.conf);
    match what {
        "block-count" | "blockcount" => Ok(Reply(200, "text/plain; charset=utf-8".into(), (tip(&db)?.0 + 1).to_string().into_bytes())),
        "status" => {
            let (h, x) = tip(&db)?;
            let core = sh.core_tip.load(Ordering::Relaxed).max(h);
            let n = db.int("SELECT v FROM meta WHERE k='next'", &[])?.unwrap_or(0);
            Ok(json(200, format!("{{\"service\":\"dawg\",\"version\":\"{}\",\"height\":{h},\"hash\":\"{}\",\"core_height\":{core},\"behind\":{},\"doginals\":{n}}}",
                env!("CARGO_PKG_VERSION"), hex_rev(&x), core - h)))
        }
        "output" => output(&db, &mut rpc, arg),
        "inscription" => inscription(&db, &mut rpc, arg),
        "content" => content(&db, &mut rpc, arg),
        _ => Ok(missing("no such page")),
    }
}

/// Our newest block must be part of the chain Core is on right now; otherwise what we know may just have been undone.
fn on_chain(db: &Db, rpc: &mut Rpc) -> Result<(), String> {
    let (h, x) = tip(db)?;
    match rpc.block_hash(h) {
        Ok(y) if y == x => Ok(()),
        Ok(_) => Err("the network just replaced recent blocks; ÐAWG is catching up".into()),
        Err(e) => Err(e.to_string()),
    }
}

/// Whether Core has this coin as unspent, counting payments still waiting for a block.
fn unspent(rpc: &mut Rpc, t: &Hash, vout: u32) -> Result<bool, String> {
    let j = rpc.call("gettxout", &format!("[\"{}\",{vout},true]", hex_rev(t))).map_err(|e| e.to_string())?;
    Ok(j != J::Null)
}

fn fetch(rpc: &mut Rpc, id: &Hash) -> Result<(Vec<u8>, Tx), String> {
    let raw = rpc.raw_tx(id).map_err(|e| e.to_string())?;
    let t = checked_tx(&raw, id)?;
    Ok((raw, t))
}

fn opt(s: Option<String>) -> String {
    s.map_or("null".into(), |s| q(&s))
}

/// Whether ÐAWG has read this block. Blocks from before the first Doginal count as read: nothing in them can hold one.
fn reached(db: &Db, rpc: &mut Rpc, block: &Hash) -> Result<bool, String> {
    let head = rpc.call("getblockheader", &format!("[\"{}\",true]", hex_rev(block))).map_err(|e| e.to_string())?;
    let height = head.get("height").int().ok_or("odd answer from Dogecoin Core")?;
    let start = db.int("SELECT v FROM meta WHERE k='first_height'", &[])?.ok_or("damaged database")?;
    if height < start {
        return Ok(head.get("confirmations").int().unwrap_or(-1) > 0);
    }
    let mut have = None;
    db.each("SELECT hash FROM blocks WHERE height=?", &[V::I(height)], |s| { have = Some(s.b(0)); Ok(()) })?;
    Ok(have.as_deref() == Some(&block[..]))
}

fn output(db: &Db, rpc: &mut Rpc, arg: &str) -> R {
    let Some((id, vout)) = arg.split_once(':').and_then(|(t, v)| Some((hash_from_hex(t).ok()?, v.parse::<u32>().ok()?))) else {
        return Ok(missing("not a coin"));
    };
    let j = match rpc.call("getrawtransaction", &format!("[\"{}\",1]", hex_rev(&id))) {
        Err(E::Core(-5, _)) => return Ok(missing("Dogecoin Core doesn't know this transaction")),
        r => r.map_err(|e| e.to_string())?,
    };
    let raw = j.get("hex").str().and_then(|h| crate::chain::unhex(h).ok()).ok_or("odd answer from Dogecoin Core")?;
    let t = checked_tx(&raw, &id)?;
    let Some(o) = t.outs.get(vout as usize) else {
        return Ok(missing("this transaction has no such output"));
    };
    let Some(block) = j.get("blockhash").str().and_then(|s| hash_from_hex(s).ok()) else {
        return Ok(unsure("this coin isn't in a block yet"));
    };
    if !reached(db, rpc, &block)? {
        return Ok(unsure("ÐAWG hasn't reached this coin's block yet"));
    }
    let free = unspent(rpc, &id, vout)?;
    let held = on_coin(db, &id, vout)?;
    on_chain(db, rpc)?; // last, so a change while we were looking is noticed
    let script = &raw[o.script.0..o.script.1];
    let ids: Vec<String> = held.iter().map(|(_, r)| format!("\"{}i0\"", hex_rev(&r.first))).collect();
    Ok(json(200, format!("{{\"chain\":\"dogecoin\",\"outpoint\":\"{}:{vout}\",\"transaction\":\"{}\",\"value\":{},\"address\":{},\"indexed\":true,\"spent\":{},\"inscriptions\":[{}]}}",
        hex_rev(&id), hex_rev(&id), o.value, opt(address(script)), !free, ids.join(","))))
}

fn find(db: &Db, arg: &str) -> Result<Option<(u64, Rec)>, String> {
    match arg.strip_suffix("i0").and_then(|t| hash_from_hex(t).ok()) {
        Some(id) => rec_by_id(db, &id),
        None => Ok(None),
    }
}

/// "Not found" may just mean "not reached yet", so it's only said when ÐAWG has read the block the transaction is in.
fn not_found(db: &Db, rpc: &mut Rpc, arg: &str) -> R {
    let Some(id) = arg.strip_suffix("i0").and_then(|t| hash_from_hex(t).ok()) else {
        return Ok(missing("not a Doginal id"));
    };
    match rpc.call("getrawtransaction", &format!("[\"{}\",1]", hex_rev(&id))) {
        Err(E::Core(-5, _)) => {}
        r => {
            let j = r.map_err(|e| e.to_string())?;
            match j.get("blockhash").str().and_then(|s| hash_from_hex(s).ok()) {
                Some(b) if reached(db, rpc, &b)? => {}
                _ => return Ok(unsure("ÐAWG hasn't reached this transaction yet")),
            }
        }
    }
    Ok(missing("no such Doginal"))
}

fn inscription(db: &Db, rpc: &mut Rpc, arg: &str) -> R {
    let Some((num, r)) = find(db, arg)? else { return not_found(db, rpc, arg) };
    let (raw, t) = fetch(rpc, &r.first)?;
    let s = t.ins[0].script;
    let kind = first_kind(&raw[s.0..s.1]).and_then(|k| String::from_utf8(k).ok());
    let time = db.int("SELECT time FROM blocks WHERE height=?", &[V::I(r.height as i64)])?.unwrap_or(0);
    let mut addr = None;
    if !r.lost {
        if !unspent(rpc, &r.at, r.vout)? {
            return Ok(unsure("this Doginal is moving right now, or ÐAWG is catching up"));
        }
        let (raw, t) = fetch(rpc, &r.at)?;
        let s = t.outs.get(r.vout as usize).ok_or("damaged database")?.script;
        addr = address(&raw[s.0..s.1]);
    }
    on_chain(db, rpc)?;
    let at = if r.lost { format!("{}:{}", "0".repeat(64), u32::MAX) } else { format!("{}:{}", hex_rev(&r.at), r.vout) };
    let id = format!("{}i0", hex_rev(&r.first));
    Ok(json(200, format!("{{\"chain\":\"dogecoin\",\"id\":\"{id}\",\"number\":{num},\"height\":{},\"timestamp\":{time},\"content_type\":{},\"content_length\":{},\"parts\":{},\"address\":{},\"value\":{},\"output\":\"{at}\",\"satpoint\":\"{at}:{}\",\"lost\":{}}}",
        r.height, opt(kind), r.body, r.parts, opt(addr), if r.lost { "null".into() } else { r.value.to_string() }, r.off, r.lost)))
}

/// Collects a Doginal's parts from Core, last to first, and puts it together. ÐAWG keeps no copy of the contents.
fn load(rpc: &mut Rpc, r: &Rec) -> Result<Content, String> {
    let (mut raws, mut id) = (vec![], r.last);
    for _ in 0..r.parts {
        let (raw, t) = fetch(rpc, &id)?;
        let prev = t.ins[0].prev;
        raws.push((raw, t.ins[0].script));
        if id == r.first {
            break;
        }
        id = prev;
    }
    if raws.len() != r.parts as usize || id != r.first {
        return Err("damaged database: the parts don't lead back to the first one".into());
    }
    let scripts: Vec<&[u8]> = raws.iter().rev().map(|(b, s)| &b[s.0..s.1]).collect();
    assemble(&scripts).ok_or("the parts don't make a whole Doginal".into())
}

fn content(db: &Db, rpc: &mut Rpc, arg: &str) -> R {
    let Some((_, r)) = find(db, arg)? else { return not_found(db, rpc, arg) };
    if r.body > MAX_BODY {
        return Ok(json(413, "{\"error\":\"too large to show\"}".into()));
    }
    let mut c = load(rpc, &r)?;
    if let Some((id, n)) = c.delegate {
        let Some((_, d)) = rec_by_id(db, &id)?.filter(|_| n == 0) else { return Ok(missing("the Doginal it points to isn't known")) };
        if d.body > MAX_BODY {
            return Ok(json(413, "{\"error\":\"too large to show\"}".into()));
        }
        c = load(rpc, &d)?;
    }
    // Written by strangers: nothing that could break out of the header line.
    let kind = String::from_utf8(c.kind).ok().filter(|k| !k.is_empty() && k.bytes().all(|b| (32..127).contains(&b)));
    Ok(Reply(200, kind.unwrap_or("application/octet-stream".into()), c.body))
}
