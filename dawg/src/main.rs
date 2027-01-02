//! ÐAWG: a small Doginals indexer. See README.md.
mod addrs;
mod chain;
mod compare;
mod db;
mod envelope;
mod files;
mod index;
mod json;
mod mempool;
mod names;
mod notes;
mod rpc;
mod server;
mod tokens;

use chain::{hash_from_hex, hex_rev, parse_block, Block, Hash, Tx};
use files::{Files, Reader, Spot};
use index::{checked_tx, side_by_side, Index, Lookup, FIRST_HEIGHT, UNDO};
use notes::Notes;
use rpc::{Conf, Rpc, E};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::mpsc::{sync_channel, Receiver};
use std::sync::Arc;
use std::time::{Duration, Instant};

const HELP: &str = "ÐAWG, a small Doginals indexer

  dawg run --conf /path/to/dogecoin.conf --data /path/to/folder [--port 8090] [--threads 2] [--stop-at BLOCK] [--blocks FOLDER] [--notes yes|no]
           [--lookups 16]
           [--addresses yes|no] [--address-history-from BLOCK] [--address-memory MB]
      --addresses yes also keeps every address's unspent coins and history (from block 0, in its own file), so wallets
      can ask this computer for balances. It takes a day or more to catch up and tens of GB.
      --lookups is how many old coins it looks up on disk at once (1: one after another).
      Reads blocks from your own Dogecoin Core and answers questions on this computer only.
  dawg compare --data /path/to/folder [--ord http://127.0.0.1:8080] [--sample 500] [--conf /path/to/dogecoin.conf]
      Checks ÐAWG's answers against an ord-dogecoin indexer. Reads only; changes nothing.
      With --conf it can compare where Doginals are now even when the two aren't at the same block.
  dawg status [--port 8090]";

pub fn log(m: &str) {
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs());
    println!("[{:02}:{:02}:{:02} UTC] {m}", t / 3600 % 24, t / 60 % 60, t % 60);
}

type Coin = ([u8; 12], u32);

/// Amounts of coins from other blocks: from memory if recent, then from ÐAWG's own notes. Core is asked last, because a busy
/// Core can take most of a second to answer.
struct FromCore {
    rpc: Rpc,
    new: HashMap<Coin, u64>,
    old: HashMap<Coin, u64>,
    ready: HashMap<Coin, u64>, // looked up together, for the block being read
    at_once: usize,
    worth_it: usize,
    recent: usize,
    notes: Option<Arc<Notes>>,
    noted: u32,
    asked: u32,
    waited: Duration,
}

const RECENT: u32 = 1_500_000;

fn coin(id: &Hash, vout: u32) -> Coin {
    (id[..12].try_into().unwrap(), vout)
}

impl FromCore {
    fn new(conf: &Conf, recent: u32, notes: Option<Arc<Notes>>, at_once: usize, worth_it: usize) -> FromCore {
        FromCore { rpc: Rpc::new(conf), new: HashMap::new(), old: HashMap::new(), ready: HashMap::new(), at_once, worth_it, recent: recent as usize, notes, noted: 0, asked: 0, waited: Duration::ZERO }
    }
    fn remember_tx(&mut self, t: &Tx) {
        if self.new.len() + t.outs.len() > self.recent {
            self.old = std::mem::take(&mut self.new);
        }
        self.new.extend(t.outs.iter().enumerate().map(|(v, o)| (coin(&t.txid, v as u32), o.value)));
    }
}

/// Where a commit is. Only asked for names and what their holders say, so seldom that asking Core is fine.
impl names::Find for FromCore {
    fn find(&mut self, id: &Hash, vout: u32) -> Result<(u32, u32, Vec<u8>), String> {
        let odd = || format!("Core couldn't say where transaction {} is; trying again", hex_rev(id));
        let j = self.rpc.call("getrawtransaction", &format!("[\"{}\",1]", hex_rev(id))).map_err(|e| e.to_string())?;
        let hash = j.get("blockhash").str().and_then(|s| hash_from_hex(s).ok()).ok_or_else(odd)?;
        let h = self.rpc.call("getblockheader", &format!("[\"{}\",true]", hex_rev(&hash))).map_err(|e| e.to_string())?;
        let height = h.get("height").int().filter(|_| h.get("confirmations").int().is_some_and(|c| c > 0)).ok_or_else(odd)? as u32;
        let b = parse_block(self.rpc.raw_block(&hash).map_err(|e| e.to_string())?, &hash)?;
        let i = b.txs.iter().position(|t| t.txid == *id).ok_or_else(odd)?;
        let o = b.txs[i].outs.get(vout as usize).ok_or("spends a missing output")?;
        Ok((height, i as u32, b.raw[o.script.0..o.script.1].to_vec()))
    }
}

impl Lookup for FromCore {
    fn amount(&mut self, id: &Hash, vout: u32) -> Result<u64, String> {
        let k = coin(id, vout);
        if let Some(v) = self.ready.get(&k).or_else(|| self.new.get(&k)).or_else(|| self.old.get(&k)) {
            return Ok(*v);
        }
        if let Some(t) = self.notes.as_ref().and_then(|n| n.tx(id)) {
            self.noted += 1;
            self.remember_tx(&t);
            return Ok(t.outs.get(vout as usize).ok_or("spends a missing output")?.value);
        }
        let start = Instant::now();
        let raw = self.rpc.raw_tx(id).map_err(|e| match e {
            E::Core(-5, _) => "Dogecoin Core has no transaction index. Add txindex=1 to dogecoin.conf and restart it with -reindex".to_string(),
            e => e.to_string(),
        })?;
        self.asked += 1;
        self.waited += start.elapsed();
        let t = checked_tx(&raw, id)?;
        self.remember_tx(&t);
        Ok(t.outs.get(vout as usize).ok_or("spends a missing output")?.value)
    }
    fn prepare(&mut self, want: &[(Hash, u32)]) {
        self.ready.clear();
        let Some(notes) = self.notes.clone() else { return };
        let mut of: HashMap<Hash, Vec<u32>> = HashMap::new();
        for (id, v) in want {
            let k = coin(id, *v);
            if !self.new.contains_key(&k) && !self.old.contains_key(&k) {
                of.entry(*id).or_default().push(*v);
            }
        }
        if self.at_once < 2 || of.len() < self.worth_it {
            return;
        }
        let ids: Vec<Hash> = of.keys().copied().collect();
        // What the notes don't have is left for `amount`, which asks Core.
        for t in side_by_side(&mut vec![(); self.at_once], &ids, |_, id| notes.tx(id)) {
            self.noted += 1;
            for v in &of[&t.txid] {
                if let Some(o) = t.outs.get(*v as usize) {
                    self.ready.insert(coin(&t.txid, *v), o.value);
                }
            }
            self.remember_tx(&t);
        }
    }
    fn remember(&mut self, b: &Block) {
        b.txs.iter().for_each(|t| self.remember_tx(t));
    }
}

type Fetched = Result<Block, String>;

/// Where a helper gets its blocks.
enum Source {
    Core(Rpc),
    Disk { reader: Reader, spots: Arc<Vec<Spot>>, first: u32, core: Rpc }, // `first` is the height of the first spot
}

impl Source {
    fn get(&mut self, h: u32) -> Fetched {
        let (hash, raw) = match self {
            Source::Core(rpc) => rpc.block_hash(h).and_then(|x| Ok((x, rpc.raw_block(&x)?))).map_err(|e| e.to_string())?,
            Source::Disk { reader, spots, first, core } => {
                let s = &spots[(h - *first) as usize];
                match reader.block(s).and_then(|raw| parse_block(raw, &s.hash)) {
                    Ok(b) => return Ok(b),
                    Err(e) => {
                        log(&format!("block {h} on disk: {e}. Asking Core for it"));
                        (s.hash, core.raw_block(&s.hash).map_err(|e| e.to_string())?)
                    }
                }
            }
        };
        parse_block(raw, &hash).map_err(|e| format!("block {h}: {e}"))
    }
}

/// Several helpers fetch and check blocks at once: helper n takes every nth block, so they come back in order.
fn fetcher(mut source: Source, from: u32, to: u32, by: u32, stop: Arc<AtomicBool>) -> Receiver<Fetched> {
    let (tx, rx) = sync_channel(8);
    std::thread::spawn(move || {
        for h in (from..=to).step_by(by as usize) {
            if stop.load(Ordering::Relaxed) {
                return;
            }
            let r = source.get(h);
            let bad = r.is_err();
            if tx.send(r).is_err() || bad {
                return;
            }
        }
    });
    rx
}

struct Args(HashMap<String, String>);

impl Args {
    fn num(&self, k: &str, d: u32) -> Result<u32, String> {
        self.0.get(k).map_or(Ok(d), |v| v.parse().map_err(|_| format!("--{k} needs a whole number")))
    }
    fn need(&self, k: &str) -> Result<&str, String> {
        self.0.get(k).map(|s| s.as_str()).ok_or(format!("--{k} is needed\n\n{HELP}"))
    }
}

fn run(a: &Args) -> Result<(), String> {
    let conf = Conf::read(a.need("conf")?)?;
    let dir = a.need("data")?;
    std::fs::create_dir_all(dir).map_err(|e| format!("can't make {dir}: {e}"))?;
    let path = format!("{dir}/dawg.sqlite");
    let port = a.num("port", 8090)?;
    let threads = a.num("threads", 2)?.clamp(1, 16);
    let stop_at = a.num("stop-at", u32::MAX)?;
    let at_once = a.num("lookups", 16)?.clamp(1, 64) as usize;
    let worth_it = a.num("lookups-from", 8)? as usize; // below this many, one after another is as quick
    let first = a.num("first-height", FIRST_HEIGHT)?; // for tests
    // Holding the port also stops a second ÐAWG from using the same database by mistake.
    let l = std::net::TcpListener::bind(("127.0.0.1", port as u16)).map_err(|e| format!("port {port} on this computer: {e}. Is ÐAWG already running?"))?;
    let mut ix = Index::open(&path, first)?;
    (ix.at_once, ix.worth_it) = (at_once, worth_it);
    let with_addrs = a.0.get("addresses").is_some_and(|v| v == "yes");
    let addr_path = format!("{dir}/addresses.sqlite");
    let mempool = with_addrs.then(|| Arc::new(mempool::Mempool::default()));
    if let Some(m) = &mempool {
        let (m, c) = (m.clone(), conf.clone());
        std::thread::spawn(move || m.follow(c, Duration::from_millis(3000)));
    }
    let sh = Arc::new(server::Shared { db: path.clone(), conf: conf.clone(), core_tip: AtomicU32::new(0),
                                        addrs: with_addrs.then(|| addr_path.clone()), mempool });
    if with_addrs {
        let hist_from = a.num("address-history-from", 0)?;
        let memory_mb = a.num("address-memory", 1500)?.clamp(100, 64_000);
        let addr_first = a.num("address-first-height", 0)?; // for tests; on the real chain always block 0
        let mut ad = addrs::Addrs::open(&addr_path, hist_from, addr_first)?;
        let (c, sh3, blocks_dir) = (conf.clone(), sh.clone(), a.0.get("blocks").map_or_else(|| conf.blocks.clone(), |b| b.into()));
        log(&format!("address index on; next block {}", ad.next_height()));
        std::thread::spawn(move || {
            let mut rpc = Rpc::new(&c);
            let mut files = Files::open(&blocks_dir);
            let mut waiting = String::new();
            loop {
                match advance_addrs(&mut ad, &mut rpc, &mut files, &c, &sh3, threads, stop_at, memory_mb) {
                    Ok(true) => waiting.clear(),
                    Ok(false) => std::thread::sleep(Duration::from_millis(2000)),
                    Err(e) => {
                        if e != waiting {
                            log(&format!("address index: {e}"));
                            waiting = e;
                        }
                        drop(ad);
                        std::thread::sleep(Duration::from_secs(5));
                        ad = match addrs::Addrs::open(&addr_path, hist_from, addr_first) {
                            Ok(x) => x,
                            Err(e) => { log(&format!("address index stopped: {e}")); return; }
                        };
                    }
                }
            }
        });
    }
    let s2 = sh.clone();
    std::thread::spawn(move || server::serve(l, s2));
    log(&format!("ÐAWG {} ready on 127.0.0.1:{port}; {} Doginals so far, next block {}", env!("CARGO_PKG_VERSION"), ix.total(), ix.next_height()));
    let mut rpc = Rpc::new(&conf);
    let blocks = a.0.get("blocks").map_or_else(|| conf.blocks.clone(), |b| b.into());
    let mut files = Files::open(&blocks);
    match &files {
        Some(_) => log(&format!("reading blocks straight from {}", blocks.display())),
        None => log(&format!("no Core block files in {}, so asking Core for each block (slower). Use --blocks to say where they are", blocks.display())),
    }
    let notes = if files.is_some() && a.0.get("notes").is_none_or(|v| v != "no") {
        let (n, work) = Notes::open(&std::path::Path::new(dir).join("notes"), &blocks)?;
        std::thread::spawn(work);
        Some(n)
    } else { None };
    let mut look = FromCore::new(&conf, a.num("recent", RECENT)?, notes, at_once, worth_it);
    let mut waiting = String::new();
    loop {
        match advance(&mut ix, &mut rpc, &mut look, &mut files, &conf, &sh, threads, stop_at) {
            Ok(true) => waiting.clear(),
            Ok(false) => std::thread::sleep(Duration::from_millis(a.num("poll", 2000)?.max(20) as u64)),
            Err(e) => {
                if e != waiting {
                    log(&e);
                    waiting = e;
                }
                drop(ix);
                std::thread::sleep(Duration::from_secs(5));
                ix = Index::open(&path, first)?; // back to the last saved point
                (ix.at_once, ix.worth_it) = (at_once, worth_it);
            }
        }
    }
}

const AT_ONCE: u32 = 10_000;
const FROM_DISK: u32 = 50; // for fewer blocks than this, asking Core is quick enough

/// Moves forward as far as it can in one go. Ok(false) when there is nothing to do.
#[allow(clippy::too_many_arguments)]
fn advance(ix: &mut Index, rpc: &mut Rpc, look: &mut FromCore, files: &mut Option<Files>, conf: &Conf, sh: &server::Shared, threads: u32, stop_at: u32) -> Result<bool, String> {
    let e = |e: E| e.to_string();
    let (tip, tip_hash) = rpc.tip().map_err(e)?;
    sh.core_tip.store(tip, Ordering::Relaxed);
    if let Some(h) = ix.height {
        if h > tip {
            // Core restarted or is re-reading its blocks. Wait for it rather than undoing good work.
            return Ok(false);
        }
        let on = if h == tip { tip_hash } else { rpc.block_hash(h).map_err(e)? };
        if on != ix.hash {
            log(&format!("the network replaced block {h}; taking it back"));
            ix.undo_block()?;
            return Ok(true);
        }
    }
    let from = ix.next_height();
    let to = tip.min(stop_at).min(from.saturating_add(AT_ONCE - 1)); // then look again at how far Core is
    if from > to {
        return Ok(false);
    }
    let mut spots = None;
    if let Some(f) = files.as_mut().filter(|_| to - from >= FROM_DISK) {
        // Core names the last block and the one to start after; everything between comes from its files.
        let have = if ix.height.is_some() { ix.hash } else { rpc.block_hash(from - 1).map_err(e)? };
        let time = rpc.call("getblockheader", &format!("[\"{}\",true]", chain::hex_rev(&have))).map_err(e)?.get("time").int().unwrap_or(0) as u32;
        let last = if to == tip { tip_hash } else { rpc.block_hash(to).map_err(e)? };
        spots = f.route(&have, time, &last, to - from + 1, &log)?.map(Arc::new);
        match &spots {
            Some(s) => log(&format!("found all {} blocks on disk", s.len())),
            None => log("couldn't follow the blocks on disk this time, so asking Core for them"),
        }
    }
    let stop = Arc::new(AtomicBool::new(false));
    let by = threads.min(to - from + 1);
    let lines: Vec<_> = (0..by).map(|i| {
        let source = match (&spots, &files) {
            (Some(s), Some(f)) => Source::Disk { reader: Reader::new(f), spots: s.clone(), first: from, core: Rpc::new(conf) },
            _ => Source::Core(Rpc::new(conf)),
        };
        fetcher(source, from + i, to, by, stop.clone())
    }).collect();
    let (mut saved, mut told, mut last) = (Instant::now(), Instant::now(), from);
    let r = (|| {
        for h in from..=to {
            let b = lines[((h - from) % by) as usize].recv().map_err(|_| "a block helper stopped")??;
            if ix.height.is_some() && b.prev != ix.hash {
                break; // replaced while we were reading: the next round takes the old block back
            }
            if let (Some(n), Some(s)) = (&look.notes, &spots) {
                n.near.store(s[(h - from) as usize].file, Ordering::Relaxed);
            }
            ix.apply(&b, h, h as u64 + UNDO as u64 > tip as u64, look).map_err(|e| format!("block {h}: {e}"))?;
            if ix.pending() > 400_000 || saved.elapsed() > Duration::from_secs(60) {
                ix.flush()?;
                saved = Instant::now();
            }
            if told.elapsed() > Duration::from_secs(30) {
                let speed = (h - last) as f64 / told.elapsed().as_secs_f64();
                let noted = if look.noted > 0 { format!(" · {} old coins from notes", look.noted) } else { String::new() };
                let asked = if look.asked > 0 { format!(" · asked Core {} times, {} ms each", look.asked, look.waited.as_millis() / look.asked as u128) } else { String::new() };
                log(&format!("block {h} of {tip} · {} Doginals · {speed:.1} blocks a second{noted}{asked}", ix.total()));
                (look.noted, look.asked, look.waited) = (0, 0, Duration::ZERO);
                (told, last) = (Instant::now(), h);
            }
        }
        ix.flush()
    })();
    stop.store(true, Ordering::Relaxed);
    r?;
    if to - from > 10 {
        log(&format!("saved up to block {} · {} Doginals", ix.height.unwrap_or(0), ix.total()));
    }
    Ok(true)
}

/// The address index's own reading loop: the same steps as `advance`, from block 0, with no Doginal rules.
#[allow(clippy::too_many_arguments)]
fn advance_addrs(ad: &mut addrs::Addrs, rpc: &mut Rpc, files: &mut Option<Files>, conf: &Conf, sh: &server::Shared, threads: u32, stop_at: u32, memory_mb: u32) -> Result<bool, String> {
    let e = |e: E| e.to_string();
    let (tip, tip_hash) = rpc.tip().map_err(e)?;
    sh.core_tip.store(tip.max(sh.core_tip.load(Ordering::Relaxed)), Ordering::Relaxed);
    if let Some(h) = ad.height {
        if h > tip {
            return Ok(false);
        }
        let on = if h == tip { tip_hash } else { rpc.block_hash(h).map_err(e)? };
        if on != ad.hash {
            log(&format!("address index: the network replaced block {h}; taking it back"));
            ad.undo_block()?;
            return Ok(true);
        }
    }
    let from = ad.next_height();
    let to = tip.min(stop_at).min(from.saturating_add(AT_ONCE * 5 - 1));
    if from > to {
        return Ok(false);
    }
    let mut spots = None;
    if let Some(f) = files.as_mut().filter(|_| to - from >= FROM_DISK && (ad.height.is_some() || from > 0)) {
        let have = if ad.height.is_some() { ad.hash } else { rpc.block_hash(from - 1).map_err(e)? };
        let time = rpc.call("getblockheader", &format!("[\"{}\",true]", chain::hex_rev(&have))).map_err(e)?.get("time").int().unwrap_or(0) as u32;
        let last = if to == tip { tip_hash } else { rpc.block_hash(to).map_err(e)? };
        spots = f.route(&have, time, &last, to - from + 1, &|_| {})?.map(Arc::new);
    }
    let stop = Arc::new(AtomicBool::new(false));
    let by = threads.min(to - from + 1);
    let lines: Vec<_> = (0..by).map(|i| {
        let source = match (&spots, &files) {
            (Some(s), Some(f)) => Source::Disk { reader: Reader::new(f), spots: s.clone(), first: from, core: Rpc::new(conf) },
            _ => Source::Core(Rpc::new(conf)),
        };
        fetcher(source, from + i, to, by, stop.clone())
    }).collect();
    // about 160 bytes a coin kept in memory
    let max_pending = (memory_mb as usize) * 1_000_000 / 160;
    let (mut saved, mut told, mut last) = (Instant::now(), Instant::now(), from);
    let r = (|| {
        for h in from..=to {
            let b = lines[((h - from) % by) as usize].recv().map_err(|_| "a block helper stopped")??;
            if ad.height.is_some() && b.prev != ad.hash {
                break;
            }
            ad.apply(&b, h, h as u64 + UNDO as u64 > tip as u64).map_err(|e| format!("block {h}: {e}"))?;
            if ad.pending() > max_pending || saved.elapsed() > Duration::from_secs(120) {
                ad.flush()?;
                saved = Instant::now();
            }
            if told.elapsed() > Duration::from_secs(60) {
                let speed = (h - last) as f64 / told.elapsed().as_secs_f64();
                log(&format!("address index: block {h} of {tip} · {speed:.0} blocks a second"));
                (told, last) = (Instant::now(), h);
            }
        }
        ad.flush()
    })();
    stop.store(true, Ordering::Relaxed);
    r?;
    Ok(true)
}

fn main() {
    let mut it = std::env::args().skip(1);
    let cmd = it.next().unwrap_or_default();
    let mut m = HashMap::new();
    while let Some(k) = it.next() {
        match (k.strip_prefix("--"), it.next()) {
            (Some(k), Some(v)) => m.insert(k.to_string(), v),
            _ => { eprintln!("{HELP}"); std::process::exit(2) }
        };
    }
    let a = Args(m);
    let r = match cmd.as_str() {
        "run" => run(&a),
        "compare" => compare::run(a.need("data").unwrap_or(""), a.0.get("ord").map_or("http://127.0.0.1:8080", |s| s), a.num("sample", 500).unwrap_or(500), a.0.get("conf").map(|s| s.as_str())),
        "status" => a.num("port", 8090).and_then(|p| compare::get(&format!("127.0.0.1:{p}"), "/status")).map(|(_, b)| println!("{b}")),
        _ => { println!("{HELP}"); Ok(()) }
    };
    if let Err(e) = r {
        eprintln!("{e}");
        std::process::exit(1);
    }
}
