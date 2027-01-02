//! Answers questions about Doginals, on this computer only. The addresses and fields match ord-dogecoin's, so the store and
//! the Ðnode program can use either.
//!
//! The one rule that matters: "no Doginals" is only ever said when it's certain. Anything else is an error, so a wallet
//! never spends a Doginal because ÐAWG was behind.
use crate::chain::{address, hash_from_hex, hex_rev, Hash, Tx};
use crate::db::{Db, V};
use crate::envelope::{assemble, first_kind, Content};
use crate::index::{checked_tx, on_coin, rec_by_id, Rec};
use crate::names::{name_key, normal, Name, WINDOW};
use crate::rpc::{q, Conf, Rpc, E, J};
use crate::tokens::{balance_from, coin_from, coin_key, count, dune_number, holder_key, key, owner_name, read, scan, shown, tick_key, waiting_from, Dune, Owner, Token};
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
    pub addrs: Option<String>,                         // the address index's database, when it's on
    pub mempool: Option<Arc<crate::mempool::Mempool>>,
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
        "GET" | "HEAD" => {
            let (path, query) = path.split_once('?').unwrap_or((path, ""));
            answer(sh, path, query).unwrap_or_else(|e| unsure(&e))
        },
        _ => json(405, "{\"error\":\"read only\"}".into()),
    };
    let word = match code { 200 => "OK", 400 => "Bad Request", 404 => "Not Found", 405 => "Method Not Allowed", 413 => "Content Too Large", _ => "Service Unavailable" };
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

fn answer(sh: &Shared, path: &str, query: &str) -> R {
    if let Some(rest) = path.strip_prefix("/api/v1/address") {
        return addresses(sh, rest, query);
    }
    if let Some(rest) = path.strip_prefix("/api/v1/world/") {
        return world(sh, rest);
    }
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
            let dunes = count(&db, b"D")?;
            let coins = count(&db, b"T")?;
            let names = if has_names(&db)? { count(&db, b"n")?.to_string() } else { "null".into() };
            Ok(json(200, format!("{{\"service\":\"dawg\",\"version\":\"{}\",\"height\":{h},\"hash\":\"{}\",\"core_height\":{core},\"behind\":{},\"doginals\":{n},\"drc20_tokens\":{coins},\"dunes\":{dunes},\"names\":{names}}}",
                env!("CARGO_PKG_VERSION"), hex_rev(&x), core - h)))
        }
        "output" => output(&db, &mut rpc, arg),
        "inscription" => inscription(&db, &mut rpc, arg),
        "content" => content(&db, &mut rpc, arg),
        "api" => token_page(&db, &mut rpc, sh, arg, query),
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
    let (mut runes, mut drc) = (vec![], vec![]);
    if let Some(v) = read(db, &coin_key(&id, vout))? {
        for (d, n) in coin_from(&v)?.1 {
            let d = dune(db, d)?;
            runes.push(format!("{}:{{\"amount\":{n},\"divisibility\":{},\"symbol\":{}}}", q(&d.name()), d.places, opt(d.symbol.map(|c| c.to_string()))));
        }
    }
    for (n, r) in &held {
        if let Some(v) = read(db, &key(b'X', &[&n.to_be_bytes()]))? {
            let w = waiting_from(&v)?;
            let t = token(db, &w.tick)?.ok_or("damaged database: missing token")?;
            drc.push(format!("{{\"id\":\"{}i0\",\"ticker\":{},\"amount\":\"{}\"}}", hex_rev(&r.first), q(&t.shown), shown(w.amount, t.decimals)));
        }
    }
    let ids: Vec<String> = held.iter().map(|(_, r)| format!("\"{}i0\"", hex_rev(&r.first))).collect();
    Ok(json(200, format!("{{\"chain\":\"dogecoin\",\"outpoint\":\"{}:{vout}\",\"transaction\":\"{}\",\"value\":{},\"address\":{},\"indexed\":true,\"spent\":{},\"inscriptions\":[{}],\"runes\":{{{}}},\"drc20_transfers\":[{}]}}",
        hex_rev(&id), hex_rev(&id), o.value, opt(address(script)), !free, ids.join(","), runes.join(","), drc.join(","))))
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

// ---------- names ----------
fn has_names(db: &Db) -> Result<bool, String> {
    Ok(db.int("SELECT v FROM meta WHERE k='names'", &[])? == Some(1))
}

fn show_name(db: &Db, name: &str, n: &Name, h: u32) -> Result<String, String> {
    let r = crate::index::rec_by_num(db, n.num)?.ok_or("damaged database: missing Doginal")?;
    let text = |s: &str| if s.is_empty() { "null".into() } else { q(s) };
    let holder = if n.nobody() { "null".into() } else { q(&owner_name(&n.holder)) };
    Ok(format!("{{\"name\":{},\"holder\":{holder},\"inscription\":\"{}i0\",\"number\":{},\"output\":\"{}:{}\",\"registered_height\":{},\"held_since\":{},\"final\":{},\"site\":{},\"url\":{},\"address\":{}}}",
        q(name), hex_rev(&r.first), n.num, hex_rev(&r.at), r.vout, n.rank.0, n.since, h > n.rank.0 + WINDOW, text(&n.rec.site), text(&n.rec.url), text(&n.rec.pay)))
}

// ---------- tokens ----------
fn token(db: &Db, tick: &[u8]) -> Result<Option<Token>, String> {
    read(db, &key(b'T', &[tick]))?.map(|b| Token::from(&b)).transpose()
}
fn dune(db: &Db, id: u128) -> Result<Dune, String> {
    Dune::from(&read(db, &key(b'D', &[&id.to_be_bytes()]))?.ok_or("damaged database: missing Dune")?)
}

fn unescape(s: &str) -> Option<String> {
    let (b, mut o, mut i) = (s.as_bytes(), vec![], 0);
    while i < b.len() {
        if b[i] == b'%' {
            o.extend(crate::chain::unhex(s.get(i + 1..i + 3)?).ok()?);
            i += 3;
        } else {
            o.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8(o).ok()
}

fn find_owner(a: &str) -> Option<Owner> {
    let v = match a.strip_prefix("script-") {
        Some(h) => [vec![b'x'], crate::chain::unhex(h).ok()?].concat(),
        None => crate::chain::unbase58check(a).and_then(|(v, h)| Some([vec![match v { 30 => b'p', 22 => b's', _ => return None }], h].concat()))?,
    };
    v.try_into().ok()
}

/// Token answers. Balances change with every block, so they're refused while ÐAWG is behind (`?behind=ok` shows them anyway,
/// for checking; the block they're true for is always given).
fn token_page(db: &Db, rpc: &mut Rpc, sh: &Shared, arg: &str, query: &str) -> R {
    let get = |k: &str| query.split('&').filter_map(|p| p.split_once('=')).find(|(n, _)| *n == k).map(|(_, v)| v);
    let (h, x) = tip(db)?;
    on_chain(db, rpc)?;
    let core = rpc.tip().map_err(|e| e.to_string())?.0.max(sh.core_tip.load(Ordering::Relaxed));
    if core > h + 2 && get("behind") != Some("ok") {
        return Ok(unsure(&format!("ÐAWG is {} blocks behind, so balances may have changed", core - h)));
    }
    let limit = get("limit").map_or(Some(100), |l| l.parse().ok()).filter(|l| (1..=1000).contains(l));
    let (Some(limit), Ok(after)) = (limit, crate::chain::unhex(get("cursor").unwrap_or(""))) else {
        return Ok(json(400, "{\"error\":\"limit must be 1 to 1000, and cursor one that ÐAWG gave\"}".into()));
    };
    let head = format!("\"chain\":\"dogecoin\",\"block_count\":{},\"block_hash\":\"{}\"", h + 1, hex_rev(&x));
    let list = |name: &str, extra: String, prefix: &[u8], row: &mut dyn FnMut(&[u8], &[u8]) -> Result<String, String>| -> R {
        if !after.is_empty() && !after.starts_with(prefix) {
            return Ok(json(400, "{\"error\":\"that cursor is for another list\"}".into()));
        }
        let mut got = vec![];
        scan(db, prefix, &after, limit + 1, |k, v| { got.push((k, v)); Ok(()) })?;
        let more = got.len() > limit as usize;
        got.truncate(limit as usize);
        let next = if more { q(&got.last().unwrap().0.iter().map(|b| format!("{b:02x}")).collect::<String>()) } else { "null".into() };
        let rows = got.iter().map(|(k, v)| row(k, v)).collect::<Result<Vec<_>, _>>()?;
        Ok(json(200, format!("{{{head}{extra},\"next_cursor\":{next},\"{name}\":[{}]}}", rows.join(","))))
    };
    let coin = |t: &Token| -> Result<String, String> {
        let deploy = crate::index::rec_by_num(db, t.deploy)?.ok_or("damaged database: missing Doginal")?;
        Ok(format!("{{\"ticker\":{},\"deploy_inscription_id\":\"{}i0\",\"deploy_inscription_number\":\"{}\",\"decimals\":{},\"max_atomic\":\"{}\",\"limit_atomic\":\"{}\",\"minted_atomic\":\"{}\",\"remaining_atomic\":\"{}\",\"deployed_height\":{},\"deployed_timestamp\":{},\"deployed_by\":\"{}\",\"latest_mint_number\":\"{}\",\"complete\":{}}}",
            q(&t.shown), hex_rev(&deploy.first), t.deploy, t.decimals, t.supply, t.limit, t.minted, t.supply - t.minted, t.height, t.time, owner_name(&t.by), t.last_mint, t.minted >= t.supply))
    };
    let show = |id: u128, d: &Dune| {
        format!("{{\"dune\":{},\"dune_id\":\"{}:{}\",\"number\":\"{}\",\"symbol\":{},\"divisibility\":{},\"etching_txid\":\"{}\",\"supply_atomic\":\"{}\",\"premine_atomic\":\"{}\",\"mints_atomic\":\"{}\",\"burned_atomic\":\"{}\",\"etched_height\":\"{}\",\"etched_timestamp\":{},\"mintable\":{}}}",
            q(&d.name()), id >> 16, id & 0xffff, d.number, opt(d.symbol.map(|c| c.to_string())), d.places, hex_rev(&d.etching), d.supply, d.premine, d.mints, d.burned, d.block, d.time, d.mintable(h as u64 + 1).is_some())
    };
    let Some(arg) = unescape(arg) else { return Ok(missing("no such page")) };
    // A name can hold any character but was split on "/" first, so one containing "/" is found by what surrounds it.
    let arg = arg.strip_prefix("v1/").unwrap_or("");
    let amounts = |total: u128, moving: u128| format!("\"overall_atomic\":\"{total}\",\"transferable_atomic\":\"{moving}\",\"available_atomic\":\"{}\"", total - moving);
    if let Some(name) = arg.strip_prefix("names/") {
        if !has_names(db)? {
            return Ok(unsure("this ÐAWG began before it kept names. It needs a new data folder for them"));
        }
        if let Some(a) = name.strip_prefix("addresses/") {
            let Some(o) = find_owner(a) else { return Ok(missing("not a Dogecoin address")) };
            return list("names", format!(",\"address\":\"{}\"", owner_name(&o)), &key(b'h', &[&o]), &mut |k, _| {
                let name = std::str::from_utf8(&k[22..]).map_err(|_| "damaged name record")?;
                show_name(db, name, &Name::from(&read(db, &name_key(name))?.ok_or("damaged database: missing name")?)?, h)
            });
        }
        let Some(name) = normal(name) else { return Ok(json(400, "{\"error\":\"not a name that can be used: a-z, 0-9 and - (not first or last), then .doge or .dogecoin\"}".into())) };
        return Ok(json(200, match read(db, &name_key(&name))? {
            Some(b) => format!("{{{head},\"free\":false,\"name\":{}}}", show_name(db, &name, &Name::from(&b)?, h)?),
            None => format!("{{{head},\"free\":true,\"name\":{{\"name\":{}}}}}", q(&name)),
        }));
    }
    if arg == "drc20/tokens" {
        return list("tokens", String::new(), b"T", &mut |_, v| coin(&Token::from(v)?));
    }
    if let Some(name) = arg.strip_prefix("drc20/tokens/") {
        let (name, holders) = match name.strip_suffix("/holders") { Some(n) => (n, true), None => (name, false) };
        let Some((tick, t)) = tick_key(name).and_then(|k| token(db, &k).transpose().map(|t| t.map(|t| (k, t)))).transpose()? else { return Ok(missing("no such token")) };
        let prefix = holder_key(&tick);
        let n = count(db, &prefix)?;
        if !holders {
            return Ok(json(200, format!("{{{head},\"holder_count\":{n},\"token\":{}}}", coin(&t)?)));
        }
        return list("holders", format!(",\"ticker\":{},\"decimals\":{},\"total_count\":{n}", q(&t.shown), t.decimals), &prefix, &mut |k, _| {
            let o: Owner = k[k.len() - 21..].try_into().unwrap();
            let (total, moving) = balance_from(read(db, &key(b'B', &[&o, &tick]))?)?;
            Ok(format!("{{\"address\":\"{}\",{}}}", owner_name(&o), amounts(total, moving)))
        });
    }
    if arg == "dunes/tokens" {
        return list("tokens", String::new(), b"D", &mut |k, v| Ok(show(u128::from_be_bytes(k[1..17].try_into().unwrap()), &Dune::from(v)?)));
    }
    if let Some(name) = arg.strip_prefix("dunes/tokens/") {
        let id = match name.split_once(':') {
            Some((a, b)) => a.parse::<u64>().ok().zip(b.parse::<u16>().ok()).map(|(a, b)| (a as u128) << 16 | b as u128),
            None => match dune_number(&name.replace(['•', '.'], "")) {
                Some(n) => read(db, &key(b'N', &[&n.to_be_bytes()]))?.map(|b| b.try_into().map(u128::from_be_bytes).map_err(|_| "damaged token record")).transpose()?,
                None => None,
            },
        };
        let d = match id { Some(id) => read(db, &key(b'D', &[&id.to_be_bytes()]))?.map(|v| (id, v)), None => None };
        let Some((id, v)) = d else { return Ok(missing("no such Dune")) };
        return Ok(json(200, format!("{{{head},\"token\":{}}}", show(id, &Dune::from(&v)?))));
    }
    for (path, what) in [("drc20/addresses/", b'B'), ("drc20/transfers/", b'Y'), ("dunes/addresses/", b'A')] {
        let Some(a) = arg.strip_prefix(path) else { continue };
        let Some(o) = find_owner(a) else { return Ok(missing("not a Dogecoin address")) };
        let extra = format!(",\"address\":\"{}\"", owner_name(&o));
        return match what {
            b'B' => list("balances", extra, &key(b'B', &[&o]), &mut |k, v| {
                let t = token(db, &k[22..])?.ok_or("damaged database: missing token")?;
                let (total, moving) = balance_from(Some(v.to_vec()))?;
                Ok(format!("{{\"ticker\":{},\"decimals\":{},{}}}", q(&t.shown), t.decimals, amounts(total, moving)))
            }),
            b'Y' => list("transfers", extra, &key(b'Y', &[&o]), &mut |k, _| {
                let num: [u8; 8] = k[22..30].try_into().unwrap();
                let w = waiting_from(&read(db, &key(b'X', &[&num]))?.ok_or("damaged database: missing transfer")?)?;
                let r = crate::index::rec_by_num(db, u64::from_be_bytes(num))?.ok_or("damaged database: missing Doginal")?;
                Ok(format!("{{\"ticker\":{},\"amount_atomic\":\"{}\",\"transfer_inscription_id\":\"{}i0\",\"output\":\"{}:{}\"}}", q(&token(db, &w.tick)?.ok_or("damaged database: missing token")?.shown), w.amount, hex_rev(&r.first), hex_rev(&r.at), r.vout))
            }),
            _ => list("coins", extra, &key(b'A', &[&o]), &mut |k, _| {
                let (t, v): (Hash, u32) = (k[22..54].try_into().unwrap(), u32::from_be_bytes(k[54..58].try_into().unwrap()));
                let held = coin_from(&read(db, &coin_key(&t, v))?.ok_or("damaged database: missing coin")?)?.1;
                let held = held.into_iter().map(|(id, n)| { let d = dune(db, id)?; Ok(format!("{{\"dune\":{},\"dune_id\":\"{}:{}\",\"amount_atomic\":\"{n}\",\"divisibility\":{}}}", q(&d.name()), id >> 16, id & 0xffff, d.places)) }).collect::<Result<Vec<_>, String>>()?;
                Ok(format!("{{\"output\":\"{}:{v}\",\"dunes\":[{}]}}", hex_rev(&t), held.join(",")))
            }),
        };
    }
    Ok(missing("no such page"))
}


// ---------- the address index: unspent coins and history of one address ----------
// Answers only when the index is at Core's newest block (or one behind) and Core's waiting transactions were read in
// the last 30 seconds, so a wallet never builds a payment from coins that are already gone. `behind=ok` asks anyway.
fn addresses(sh: &Shared, rest: &str, query: &str) -> R {
    use crate::addrs::{addr_parse, Addr};
    let get = |k: &str| query.split('&').filter_map(|p| p.split_once('=')).find(|(n, _)| *n == k).map(|(_, v)| v);
    let Some(path) = sh.addrs.as_ref() else { return Ok(missing("the address index is off on this computer (ÐAWG --addresses yes)")) };
    let db = Db::open(path, false)?;
    db.exec("BEGIN")?;
    let h = tip(&db).map_err(|_| "the address index hasn't read any blocks yet".to_string())?.0;
    let core = sh.core_tip.load(Ordering::Relaxed).max(h);
    let from = db.int("SELECT v FROM meta WHERE k='history_from'", &[])?.unwrap_or(0);
    let mem = sh.mempool.as_ref().filter(|m| m.fresh());
    let head = format!("\"height\":{h},\"core_height\":{core},\"history_from\":{from},\"mempool\":{}", mem.is_some());
    if rest.is_empty() || rest == "-index" {
        return Ok(json(200, format!("{{\"service\":\"dawg-addresses\",{head}}}")));
    }
    let Some((a_text, what)) = rest.trim_start_matches('/').split_once('/') else { return Ok(missing("no such page")) };
    let Some(a) = addr_parse(a_text) else { return Ok(json(400, "{\"error\":\"not a Dogecoin address\"}".into())) };
    if get("behind") != Some("ok") {
        if core > h + 1 {
            return Ok(unsure(&format!("the address index is {} blocks behind", core - h)));
        }
        if mem.is_none() {
            return Ok(unsure("waiting transactions couldn't be read from Dogecoin Core just now"));
        }
    }
    let limit: usize = match get("limit").map_or(Some(if what == "utxos" { 2000 } else { 50 }), |l| l.parse().ok()) {
        Some(l) if (1..=5000).contains(&l) => l,
        _ => return Ok(json(400, "{\"error\":\"limit must be 1 to 5000\"}".into())),
    };
    let conf = |height: i64| (core as i64 - height + 1).max(0);
    let empty = std::collections::HashMap::new();
    let guard = mem.map(|m| m.txs.lock().unwrap());
    let txs = guard.as_deref().unwrap_or(&empty);
    // spent by a waiting transaction
    let mut spent = std::collections::HashSet::new();
    for t in txs.values() {
        for x in &t.tx.ins {
            spent.insert(crate::addrs::key(&x.prev, x.vout));
        }
    }
    let coin_json = |txid: &Hash, vout: u32, value: u64, height: Option<i64>| {
        format!("{{\"txid\":\"{}\",\"vout\":{vout},\"value\":{value},\"height\":{},\"confirmations\":{}}}", hex_rev(txid),
                height.map_or("null".into(), |h| h.to_string()), height.map_or(0, conf))
    };
    match what {
        "utxos" => {
            let mut out = vec![];
            let mut more = false;
            db.each("SELECT k, value, height FROM utxo WHERE addr=? ORDER BY height, k LIMIT ?", &[V::B(&a), V::I(limit as i64 + 1)], |s| {
                let k = s.b(0);
                if out.len() == limit {
                    more = true;
                    return Ok(());
                }
                let kk: [u8; 36] = k.as_slice().try_into().map_err(|_| "damaged address database")?;
                if !spent.contains(&kk) {
                    out.push(coin_json(&kk[..32].try_into().unwrap(), u32::from_be_bytes(kk[32..].try_into().unwrap()), s.i(1) as u64, Some(s.i(2))));
                }
                Ok(())
            })?;
            for (id, t) in txs {
                for (n, (oa, v)) in t.outs.iter().enumerate() {
                    if *oa == Some(a) && !spent.contains(&crate::addrs::key(id, n as u32)) && out.len() < limit {
                        out.push(coin_json(id, n as u32, *v, None));
                    }
                }
            }
            Ok(json(200, format!("{{\"address\":{},{head},\"utxos\":[{}],\"more\":{more}}}", q(a_text), out.join(","))))
        }
        "history" => {
            let mut lines = vec![];
            // waiting transactions first: what this address gains or loses in each
            let addr_of_coin = |k: &[u8; 36]| -> Result<Option<(Addr, u64)>, String> {
                let id: Hash = k[..32].try_into().unwrap();
                if let Some(t) = txs.get(&id) {
                    let n = u32::from_be_bytes(k[32..].try_into().unwrap()) as usize;
                    return Ok(t.outs.get(n).and_then(|(oa, v)| oa.map(|x| (x, *v))));
                }
                let mut r = None;
                db.each("SELECT addr, value FROM utxo WHERE k=?", &[V::B(k)], |s| { r = s.b(0).try_into().ok().map(|x: Addr| (x, s.i(1) as u64)); Ok(()) })?;
                Ok(r)
            };
            let mut waiting: Vec<(u64, String)> = vec![];
            for (id, t) in txs {
                let mut d: i64 = t.outs.iter().filter(|(oa, _)| *oa == Some(a)).map(|(_, v)| *v as i64).sum();
                let mut touched = d != 0 || t.outs.iter().any(|(oa, _)| *oa == Some(a));
                for x in &t.tx.ins {
                    if let Some((xa, v)) = addr_of_coin(&crate::addrs::key(&x.prev, x.vout))? {
                        if xa == a {
                            d -= v as i64;
                            touched = true;
                        }
                    }
                }
                if touched {
                    waiting.push((t.seen, format!("{{\"txid\":\"{}\",\"height\":null,\"delta\":{d},\"time\":{},\"confirmations\":0}}", hex_rev(id), t.seen)));
                }
            }
            waiting.sort_by(|x, y| y.0.cmp(&x.0));
            lines.extend(waiting.into_iter().map(|(_, l)| l).take(limit));
            let left = limit.saturating_sub(lines.len());
            db.each("SELECT hist.height, hist.txid, hist.delta, blocks.time FROM hist LEFT JOIN blocks ON blocks.height=hist.height WHERE addr=? ORDER BY hist.height DESC, hist.txid LIMIT ?",
                    &[V::B(&a), V::I(left as i64)], |s| {
                let id: Hash = s.b(1).try_into().map_err(|_| "damaged address database")?;
                lines.push(format!("{{\"txid\":\"{}\",\"height\":{},\"delta\":{},\"time\":{},\"confirmations\":{}}}", hex_rev(&id), s.i(0), s.i(2), s.i(3), conf(s.i(0))));
                Ok(())
            })?;
            Ok(json(200, format!("{{\"address\":{},{head},\"history\":[{}]}}", q(a_text), lines.join(","))))
        }
        _ => Ok(missing("no such page")),
    }
}



// ---------- the DogeWorld feed (docs/protocol/DAWG-1.md §7) ----------
const WORLD_MAX_RECORD: u64 = 30_000;

fn lower_hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn outs_json(raw: &[u8], t: &Tx) -> Vec<String> {
    t.outs.iter().map(|o| format!("[{},{}]", q(&owner_name(&crate::tokens::owner(&raw[o.script.0..o.script.1]))), o.value)).collect()
}

/// One block for the world engine: every Doginal made (`ins`) or moved (`mv`) in it, in order. A ÐAWG Protocol record
/// (JSON or text, up to 30,000 bytes) comes with its content and the outputs of its own transactions (for fees); any other
/// Doginal only with its holder, which is all the engine needs of it.
fn world(sh: &Shared, rest: &str) -> R {
    let db = Db::open(&sh.db, false)?;
    db.exec("BEGIN")?;
    let Some(from) = db.int("SELECT v FROM meta WHERE k='world_from'", &[])? else {
        return Ok(missing("the DogeWorld feed is off here (start ÐAWG with --world-from BLOCK)"));
    };
    let (top, _) = tip(&db)?;
    if rest == "status" {
        return Ok(json(200, format!("{{\"from\":{from},\"height\":{top},\"core_height\":{}}}", sh.core_tip.load(Ordering::Relaxed).max(top))));
    }
    let Some(h) = rest.strip_prefix("block/").and_then(|n| n.parse::<u32>().ok()) else { return Ok(missing("no such page")) };
    if (h as i64) < from {
        return Ok(missing("before the DogeWorld feed starts"));
    }
    if h > top {
        return Ok(unsure("ÐAWG hasn't reached this block yet"));
    }
    let mut rpc = Rpc::new(&sh.conf);
    on_chain(&db, &mut rpc)?;
    let block = |n: u32| -> Result<Option<(Vec<u8>, i64)>, String> {
        let mut b = None;
        db.each("SELECT hash, time FROM blocks WHERE height=?", &[V::I(n as i64)], |s| { b = Some((s.b(0), s.i(1))); Ok(()) })?;
        Ok(b)
    };
    let (hash, time) = block(h)?.ok_or("damaged database: missing block")?;
    let prev = match block(h.wrapping_sub(1))? { Some((p, _)) => q(&hex_rev(&p.try_into().map_err(|_| "damaged database")?)), None => "null".into() };
    let mut rows = vec![];
    db.each("SELECT num, new, owner FROM wfeed WHERE height=? ORDER BY seq", &[V::I(h as i64)], |s| { rows.push((s.i(0) as u64, s.i(1) == 1, s.b(2))); Ok(()) })?;
    let mut items = Vec::with_capacity(rows.len());
    for (num, new, o) in rows {
        let r = crate::index::rec_by_num(&db, num)?.ok_or("damaged database: missing Doginal")?;
        let id = format!("{}i0", hex_rev(&r.first));
        let to = if o.len() == 21 { owner_name(&o.try_into().unwrap()) } else { String::new() };
        if !new {
            items.push(format!("{{\"k\":\"mv\",\"id\":\"{id}\",\"to\":{}}}", q(&to)));
            continue;
        }
        let (raw, t) = fetch(&mut rpc, &r.first)?;
        let s0 = t.ins[0].script;
        let kind = first_kind(&raw[s0.0..s0.1]).and_then(|k| String::from_utf8(k).ok()).unwrap_or_default();
        let base = kind.split(';').next().unwrap_or("").trim().to_ascii_lowercase();
        let (mut data, mut outs) = (String::new(), vec![]);
        if (base == "application/json" || base == "text/plain") && r.body <= WORLD_MAX_RECORD {
            data = lower_hex(&load(&mut rpc, &r)?.body);
            // Fees are paid in the inscription's own transactions: the one its first part spends, and every part.
            let (craw, ct) = fetch(&mut rpc, &t.ins[0].prev)?;
            outs.extend(outs_json(&craw, &ct));
            let mut parts = vec![];
            let mut at = r.last;
            for _ in 0..r.parts {
                let (praw, pt) = fetch(&mut rpc, &at)?;
                let back = pt.ins[0].prev;
                parts.push(outs_json(&praw, &pt));
                if at == r.first {
                    break;
                }
                at = back;
            }
            for p in parts.into_iter().rev() {
                outs.extend(p);
            }
        }
        items.push(format!("{{\"k\":\"ins\",\"id\":\"{id}\",\"ct\":{},\"data\":\"{data}\",\"to\":{},\"outs\":[{}]}}", q(&kind), q(&to), outs.join(",")));
    }
    let hash: Hash = hash.try_into().map_err(|_| "damaged database")?;
    Ok(json(200, format!("{{\"h\":{h},\"hash\":\"{}\",\"prev\":{prev},\"t\":{time},\"items\":[{}]}}", hex_rev(&hash), items.join(","))))
}
