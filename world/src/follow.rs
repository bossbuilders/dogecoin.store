//! `dworld follow`: runs the world on the real chain. Reads each block's DogeWorld feed from ÐAWG (on the same computer),
//! keeps a copy of every block read, and answers questions about the world on 127.0.0.1 for the Ðnode program.
//!
//! When the network replaces a block, the copy is cut back to where the chains agree and the world is run again from
//! its start: the engine never undoes anything, so its state is always exactly "genesis plus these blocks".
//! It answers only when it's at ÐAWG's newest block (or one behind), so a wallet never acts on an old picture.

use crate::engine::{cit_json, ent_json, exec_json, Block, Rules, World};
use crate::json::{self, canon, quote, Value};
use crate::report;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, RwLock};
use std::time::Duration;

const MAX_CLIENTS: usize = 32;

pub struct Shared {
    pub world: RwLock<World>,
    pub feed_height: AtomicU64, // ÐAWG's newest block, last time we asked
    pub hashes: RwLock<Vec<String>>, // hash of every block applied, from the start block
}

fn q(s: &str) -> String {
    let mut o = String::new();
    quote(s, &mut o);
    o
}

pub fn log(m: &str) {
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs());
    println!("[{:02}:{:02}:{:02} UTC] {m}", t / 3600 % 24, t / 60 % 60, t % 60);
}

// ---------- asking ÐAWG ----------
/// GET on this computer. (status, body)
pub fn get(base: &str, path: &str) -> Result<(u16, Vec<u8>), String> {
    let hostport = base.strip_prefix("http://").ok_or("--dawg must be http://127.0.0.1:PORT")?.trim_end_matches('/');
    let mut s = TcpStream::connect(hostport).map_err(|e| format!("ÐAWG at {hostport}: {e}"))?;
    s.set_read_timeout(Some(Duration::from_secs(120))).ok();
    write!(s, "GET {path} HTTP/1.1\r\nHost: {hostport}\r\nConnection: close\r\n\r\n").map_err(|e| e.to_string())?;
    let mut all = vec![];
    s.take(64 << 20).read_to_end(&mut all).map_err(|e| e.to_string())?;
    let end = all.windows(4).position(|w| w == b"\r\n\r\n").ok_or("ÐAWG sent half an answer")?;
    let head = String::from_utf8_lossy(&all[..end]);
    let code = head.split(' ').nth(1).and_then(|c| c.parse().ok()).ok_or("ÐAWG sent an odd answer")?;
    Ok((code, all[end + 4..].to_vec()))
}

// ---------- the copy of blocks read ----------
fn read_copy(path: &str) -> Vec<String> {
    std::fs::read_to_string(path).map(|t| t.lines().filter(|l| !l.trim().is_empty()).map(String::from).collect()).unwrap_or_default()
}

fn write_copy(path: &str, lines: &[String]) -> Result<(), String> {
    let tmp = format!("{path}.new");
    let mut f = std::fs::File::create(&tmp).map_err(|e| format!("{tmp}: {e}"))?;
    for l in lines {
        writeln!(f, "{l}").map_err(|e| e.to_string())?;
    }
    f.sync_all().map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, path).map_err(|e| e.to_string())
}

fn hash_of(line: &str) -> Result<(String, Option<String>), String> {
    let v = json::parse(line)?;
    Ok((v.str("hash").ok_or("no hash")?.to_string(), v.str("prev").map(String::from)))
}

/// The world from genesis plus the copied blocks; the copy is cut where it stops making sense (a damaged line, a gap).
fn rebuild(rules: &Rules, lines: &mut Vec<String>) -> Result<(World, Vec<String>), String> {
    let mut w = World::new(rules.clone())?;
    let mut hashes: Vec<String> = vec![];
    let mut keep = 0;
    for l in lines.iter() {
        let ok = (|| -> Result<String, String> {
            let (h, prev) = hash_of(l)?;
            if let (Some(last), Some(p)) = (hashes.last(), &prev) {
                if last != p {
                    return Err("blocks don't follow on".into());
                }
            }
            w.apply(&Block::from_json(l)?)?;
            Ok(h)
        })();
        match ok {
            Ok(h) => {
                hashes.push(h);
                keep += 1;
            }
            Err(e) => {
                log(&format!("the saved copy stops making sense at line {}: {e}; reading again from there", keep + 1));
                break;
            }
        }
    }
    lines.truncate(keep);
    Ok((w, hashes))
}

pub struct Follower {
    pub rules: Rules,
    pub dawg: String,
    pub copy: String,
    pub sh: Arc<Shared>,
    lines: Vec<String>,
}

impl Follower {
    pub fn open(genesis: &str, dawg: &str, dir: &str) -> Result<Follower, String> {
        let rules = Rules::from_json(genesis)?;
        std::fs::create_dir_all(dir).map_err(|e| format!("{dir}: {e}"))?;
        let marker = format!("{dir}/genesis.sha256");
        match std::fs::read_to_string(&marker) {
            Ok(h) if h.trim() != rules.genesis_hash => {
                return Err(format!("{dir} belongs to a world with genesis {}, not {}. Use another folder", h.trim(), rules.genesis_hash))
            }
            Ok(_) => {}
            Err(_) => std::fs::write(&marker, &rules.genesis_hash).map_err(|e| e.to_string())?,
        }
        let copy = format!("{dir}/blocks.jsonl");
        let mut lines = read_copy(&copy);
        let (w, hashes) = rebuild(&rules, &mut lines)?;
        log(&format!("world {} (genesis {}), start block {}, {} blocks read so far", rules.world, &rules.genesis_hash[..12], rules.start_height, lines.len()));
        let sh = Arc::new(Shared { world: RwLock::new(w), feed_height: AtomicU64::new(0), hashes: RwLock::new(hashes) });
        Ok(Follower { rules, dawg: dawg.into(), copy, sh, lines })
    }

    /// Reads what it can. Ok(false) when there was nothing new.
    pub fn step(&mut self) -> Result<bool, String> {
        let (code, body) = get(&self.dawg, "/api/v1/world/status")?;
        if code != 200 {
            return Err(format!("ÐAWG's DogeWorld feed isn't on ({}). Start ÐAWG with --world-from {}", String::from_utf8_lossy(&body), self.rules.start_height));
        }
        let st = json::parse(std::str::from_utf8(&body).map_err(|_| "odd status")?)?;
        if st.int("from") != Some(self.rules.start_height as i64) {
            return Err(format!("ÐAWG keeps the feed from block {:?}, but this world starts at {}", st.int("from"), self.rules.start_height));
        }
        let top = st.int("height").unwrap_or(0).max(0) as u64;
        self.sh.feed_height.store(top, Ordering::Relaxed);
        let mut moved = false;
        loop {
            let next = self.rules.start_height + self.lines.len() as u64;
            if next > top {
                // At the newest block: make sure the last one is still the network's.
                if let Some(last) = self.lines.last() {
                    let h = next - 1;
                    let (code, body) = get(&self.dawg, &format!("/api/v1/world/block/{h}"))?;
                    if code == 200 && hash_of(std::str::from_utf8(&body).map_err(|_| "odd block")?)?.0 != hash_of(last)?.0 {
                        self.back(1)?;
                        moved = true;
                        continue;
                    }
                }
                break;
            }
            let (code, body) = get(&self.dawg, &format!("/api/v1/world/block/{next}"))?;
            if code == 503 {
                break; // ÐAWG is catching up or the network just replaced blocks: look again soon
            }
            if code != 200 {
                return Err(format!("ÐAWG answered {code} for block {next}"));
            }
            let line = String::from_utf8(body).map_err(|_| "odd block")?;
            let (_, prev) = hash_of(&line)?;
            if let (Some(last), Some(p)) = (self.lines.last(), &prev) {
                if &hash_of(last)?.0 != p {
                    self.back(1)?; // the network replaced our newest block: step back and compare again
                    moved = true;
                    continue;
                }
            }
            let b = Block::from_json(&line)?;
            {
                let mut w = self.sh.world.write().unwrap();
                if let Some(d) = w.apply(&b)? {
                    log(&format!("day {} closed at block {}: root {}", d.day, d.height, d.root));
                }
            }
            self.sh.hashes.write().unwrap().push(hash_of(&line)?.0);
            self.lines.push(line);
            moved = true;
            if self.lines.len() % 500 == 0 {
                write_copy(&self.copy, &self.lines)?;
            }
        }
        if moved {
            write_copy(&self.copy, &self.lines)?;
        }
        Ok(moved)
    }

    fn back(&mut self, n: usize) -> Result<(), String> {
        let keep = self.lines.len().saturating_sub(n);
        log(&format!("the network replaced block {}; running the world again from its start", self.rules.start_height + keep as u64));
        self.lines.truncate(keep);
        let (w, hashes) = rebuild(&self.rules, &mut self.lines)?;
        *self.sh.world.write().unwrap() = w;
        *self.sh.hashes.write().unwrap() = hashes;
        write_copy(&self.copy, &self.lines)
    }
}

// ---------- answering ----------
pub struct Reply(pub u16, pub String);

fn ok(s: String) -> Reply {
    Reply(200, s)
}
fn err(code: u16, why: &str) -> Reply {
    Reply(code, format!("{{\"error\":{}}}", q(why)))
}

pub fn serve(l: TcpListener, sh: Arc<Shared>) {
    let busy = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    for s in l.incoming().flatten() {
        let (sh, busy) = (sh.clone(), busy.clone());
        if busy.fetch_add(1, Ordering::SeqCst) >= MAX_CLIENTS {
            busy.fetch_sub(1, Ordering::SeqCst);
            continue;
        }
        std::thread::spawn(move || {
            let _ = client(s, &sh);
            busy.fetch_sub(1, Ordering::SeqCst);
        });
    }
}

fn client(s: TcpStream, sh: &Shared) -> std::io::Result<()> {
    s.set_read_timeout(Some(Duration::from_secs(10)))?;
    let mut r = BufReader::new(s).take(16 << 10);
    let mut line = String::new();
    r.read_line(&mut line)?;
    let mut h = String::new();
    while r.read_line(&mut h)? > 2 {
        h.clear();
    }
    let mut p = line.split(' ');
    let (method, path) = (p.next().unwrap_or(""), p.next().unwrap_or(""));
    let Reply(code, body) = if method == "GET" { answer(sh, path) } else { err(405, "read only") };
    let word = match code { 200 => "OK", 400 => "Bad Request", 404 => "Not Found", 405 => "Method Not Allowed", _ => "Service Unavailable" };
    let mut s = r.into_inner().into_inner();
    write!(s, "HTTP/1.1 {code} {word}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n{body}", body.len())?;
    s.flush()
}

fn is_addr_like(a: &str) -> bool {
    (25..=40).contains(&a.len()) && a.bytes().all(|c| c.is_ascii_alphanumeric())
}

pub fn answer(sh: &Shared, path: &str) -> Reply {
    let (path, query) = path.split_once('?').unwrap_or((path, ""));
    let Some(rest) = path.strip_prefix("/world/v1/") else { return err(404, "no such page") };
    let w = sh.world.read().unwrap();
    let feed = sh.feed_height.load(Ordering::Relaxed);
    let height = w.height;
    let behind = match height { Some(h) => feed.saturating_sub(h), None => feed.saturating_sub(w.rules.start_height).saturating_add(1) };
    let fees = w.rules.genesis.get("fees").map_or("{}".into(), canon);
    if rest == "status" {
        let last = w.days.last().map_or("null".into(), |d| format!("{{\"day\":{},\"height\":{},\"root\":\"{}\",\"events\":\"{}\"}}", d.day, d.height, d.root, d.events));
        return ok(format!(
            "{{\"service\":\"dworld\",\"version\":\"{}\",\"world\":{},\"genesis\":\"{}\",\"start_height\":{},\"day_blocks\":{},\"height\":{},\"feed_height\":{feed},\"behind\":{behind},\"ready\":{},\"root\":\"{}\",\"issuer\":{},\"fee_address\":{},\"fees\":{fees},\"executives\":{},\"enterprises\":{},\"citizens\":{},\"places\":{},\"fees_koinu\":{},\"days\":{},\"last_day\":{last}}}",
            env!("CARGO_PKG_VERSION"), q(&w.rules.world), w.rules.genesis_hash, w.rules.start_height, w.rules.day_blocks,
            height.map_or("null".into(), |h| h.to_string()), behind <= 1 && height.is_some(), w.root(), q(&w.issuer), q(&w.rules.fee_address),
            w.executives.len(), w.enterprises.len(), w.citizens.len(), w.places.len(), w.fees_paid, w.days.len()
        ));
    }
    if height.is_none() || behind > 1 {
        return err(503, "the world is catching up with the chain");
    }
    let head = format!("\"height\":{},\"root\":\"{}\"", height.unwrap(), w.root());
    if let Some(key) = rest.strip_prefix("state/") {
        if key.is_empty() || key.len() > 120 {
            return err(400, "bad key");
        }
        return ok(report::get(&w, key));
    }
    if rest == "days" {
        let from = query.strip_prefix("from=").and_then(|n| n.parse::<u64>().ok()).unwrap_or(0);
        let d: Vec<String> = w.days.iter().filter(|d| d.day >= from).take(500)
            .map(|d| format!("{{\"day\":{},\"height\":{},\"root\":\"{}\",\"events\":\"{}\"}}", d.day, d.height, d.root, d.events)).collect();
        return ok(format!("{{{head},\"days\":[{}]}}", d.join(",")));
    }
    if let Some(a) = rest.strip_prefix("address/") {
        if !is_addr_like(a) {
            return err(400, "not an address");
        }
        let holds = |id: &str| w.holders.get(id).is_some_and(|h| h == a);
        let execs: Vec<String> = w.executives.values().filter(|e| holds(&e.card) || e.wallet.as_deref() == Some(a)).map(|e| {
            let mut j = exec_json(e);
            if let Value::Obj(m) = &mut j {
                m.push(("holder".into(), json::s(w.holders.get(&e.card).map_or("", |h| h))));
            }
            canon(&j)
        }).collect();
        let ents: Vec<String> = w.enterprises.iter().filter(|(id, e)| holds(id) || e.wallet.as_deref() == Some(a)).map(|(id, e)| {
            let mut j = ent_json(e);
            if let Value::Obj(m) = &mut j {
                m.push(("holder".into(), json::s(w.holders.get(id).map_or("", |h| h))));
            }
            canon(&j)
        }).collect();
        let cit = w.citizens.get(a).map_or("null".into(), |c| canon(&cit_json(c)));
        let nonce = w.nonces.get(a).copied().unwrap_or(0);
        return ok(format!("{{{head},\"address\":{},\"citizen\":{cit},\"nonce\":{nonce},\"executives\":[{}],\"enterprises\":[{}]}}", q(a), execs.join(","), ents.join(",")));
    }
    if let Some(id) = rest.strip_prefix("rejected/") {
        if id.len() > 80 {
            return err(400, "bad id");
        }
        let r: Vec<String> = w.rejected.iter().filter(|r| r.id == id).take(500)
            .map(|r| format!("{{\"height\":{},\"index\":{},\"reason\":{}}}", r.height, r.index.map_or("null".into(), |i| i.to_string()), q(&r.reason))).collect();
        let seen = w.holders.contains_key(id);
        return ok(format!("{{{head},\"id\":{},\"seen\":{seen},\"rejected\":[{}]}}", q(id), r.join(",")));
    }
    if rest == "places" {
        let p: Vec<String> = w.places.values().map(|p| canon(&crate::engine::place_json(p))).collect();
        return ok(format!("{{{head},\"places\":[{}]}}", p.join(",")));
    }
    if rest == "enterprises" {
        let e: Vec<String> = w.enterprises.iter().take(2000).map(|(id, e)| {
            let mut j = ent_json(e);
            if let Value::Obj(m) = &mut j {
                m.push(("holder".into(), json::s(w.holders.get(id).map_or("", |h| h))));
            }
            canon(&j)
        }).collect();
        return ok(format!("{{{head},\"enterprises\":[{}]}}", e.join(",")));
    }
    err(404, "no such page")
}

pub fn run(genesis_path: &str, dawg: &str, dir: &str, port: u16, poll_ms: u64) -> Result<(), String> {
    let genesis = std::fs::read_to_string(genesis_path).map_err(|e| format!("{genesis_path}: {e}"))?;
    let l = TcpListener::bind(("127.0.0.1", port)).map_err(|e| format!("port {port} on this computer: {e}. Is dworld already running?"))?;
    let mut f = Follower::open(&genesis, dawg, dir)?;
    let sh = f.sh.clone();
    std::thread::spawn(move || serve(l, sh));
    log(&format!("dworld {} ready on 127.0.0.1:{port}", env!("CARGO_PKG_VERSION")));
    let mut waiting = String::new();
    loop {
        match f.step() {
            Ok(true) => waiting.clear(),
            Ok(false) => std::thread::sleep(Duration::from_millis(poll_ms)),
            Err(e) => {
                if e != waiting {
                    log(&e);
                    waiting = e;
                }
                std::thread::sleep(Duration::from_secs(5));
            }
        }
    }
}
