//! ÐAWG: a small Doginals indexer. See README.md.
mod chain;
mod compare;
mod db;
mod envelope;
mod index;
mod json;
mod rpc;
mod server;
mod tokens;

use chain::{parse_block, Block, Hash, Tx};
use index::{checked_tx, Index, Lookup, FIRST_HEIGHT, UNDO};
use rpc::{Conf, Rpc, E};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::mpsc::{sync_channel, Receiver};
use std::sync::Arc;
use std::time::{Duration, Instant};

const HELP: &str = "ÐAWG, a small Doginals indexer

  dawg run --conf /path/to/dogecoin.conf --data /path/to/folder [--port 8090] [--threads 3] [--stop-at BLOCK]
      Reads blocks from your own Dogecoin Core and answers questions on this computer only.
  dawg compare --data /path/to/folder [--ord http://127.0.0.1:8080] [--sample 500]
      Checks ÐAWG's answers against an ord-dogecoin indexer. Reads only; changes nothing.
  dawg status [--port 8090]";

pub fn log(m: &str) {
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs());
    println!("[{:02}:{:02}:{:02} UTC] {m}", t / 3600 % 24, t / 60 % 60, t % 60);
}

struct FromCore {
    rpc: Rpc,
    cache: HashMap<Hash, Tx>,
}

impl Lookup for FromCore {
    fn tx(&mut self, id: &Hash) -> Result<Tx, String> {
        if let Some(t) = self.cache.get(id) {
            return Ok(t.clone());
        }
        let raw = self.rpc.raw_tx(id).map_err(|e| match e {
            E::Core(-5, _) => "Dogecoin Core has no transaction index. Add txindex=1 to dogecoin.conf and restart it with -reindex".to_string(),
            e => e.to_string(),
        })?;
        let t = checked_tx(&raw, id)?;
        if self.cache.len() > 5000 {
            self.cache.clear();
        }
        self.cache.insert(*id, t.clone());
        Ok(t)
    }
}

type Fetched = Result<Block, String>;

/// Several connections fetch and check blocks at once: helper n takes every nth block, so they come back in order.
fn fetcher(conf: &Conf, from: u32, to: u32, by: u32, stop: Arc<AtomicBool>) -> Receiver<Fetched> {
    let (tx, rx) = sync_channel(8);
    let conf = conf.clone();
    std::thread::spawn(move || {
        let mut rpc = Rpc::new(&conf);
        for h in (from..=to).step_by(by as usize) {
            if stop.load(Ordering::Relaxed) {
                return;
            }
            let r = rpc.block_hash(h).and_then(|x| Ok((x, rpc.raw_block(&x)?))).map_err(|e| e.to_string())
                .and_then(|(x, raw)| parse_block(raw, &x).map_err(|e| format!("block {h}: {e}")));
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
    let threads = a.num("threads", 3)?.clamp(1, 16);
    let stop_at = a.num("stop-at", u32::MAX)?;
    let first = a.num("first-height", FIRST_HEIGHT)?; // for tests
    // Holding the port also stops a second ÐAWG from using the same database by mistake.
    let l = std::net::TcpListener::bind(("127.0.0.1", port as u16)).map_err(|e| format!("port {port} on this computer: {e}. Is ÐAWG already running?"))?;
    let mut ix = Index::open(&path, first)?;
    let sh = Arc::new(server::Shared { db: path.clone(), conf: conf.clone(), core_tip: AtomicU32::new(0) });
    let s2 = sh.clone();
    std::thread::spawn(move || server::serve(l, s2));
    log(&format!("ÐAWG {} ready on 127.0.0.1:{port}; {} Doginals so far, next block {}", env!("CARGO_PKG_VERSION"), ix.total(), ix.next_height()));
    let mut rpc = Rpc::new(&conf);
    let mut look = FromCore { rpc: Rpc::new(&conf), cache: HashMap::new() };
    let mut waiting = String::new();
    loop {
        match advance(&mut ix, &mut rpc, &mut look, &conf, &sh, threads, stop_at) {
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
            }
        }
    }
}

/// Moves forward as far as it can in one go. Ok(false) when there is nothing to do.
fn advance(ix: &mut Index, rpc: &mut Rpc, look: &mut FromCore, conf: &Conf, sh: &server::Shared, threads: u32, stop_at: u32) -> Result<bool, String> {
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
            look.cache.clear();
            return Ok(true);
        }
    }
    let from = ix.next_height();
    let to = tip.min(stop_at);
    if from > to {
        return Ok(false);
    }
    let stop = Arc::new(AtomicBool::new(false));
    let by = threads.min(to - from + 1);
    let lines: Vec<_> = (0..by).map(|i| fetcher(conf, from + i, to, by, stop.clone())).collect();
    let (mut saved, mut told, mut last) = (Instant::now(), Instant::now(), from);
    let r = (|| {
        for h in from..=to {
            let b = lines[((h - from) % by) as usize].recv().map_err(|_| "a block helper stopped")??;
            if ix.height.is_some() && b.prev != ix.hash {
                break; // replaced while we were reading: the next round takes the old block back
            }
            ix.apply(&b, h, h as u64 + UNDO as u64 > tip as u64, look).map_err(|e| format!("block {h}: {e}"))?;
            if ix.pending() > 400_000 || saved.elapsed() > Duration::from_secs(60) {
                ix.flush()?;
                saved = Instant::now();
            }
            if told.elapsed() > Duration::from_secs(30) {
                let speed = (h - last) as f64 / told.elapsed().as_secs_f64();
                log(&format!("block {h} of {tip} · {} Doginals · {speed:.0} blocks a second", ix.total()));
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
        "compare" => compare::run(a.need("data").unwrap_or(""), a.0.get("ord").map_or("http://127.0.0.1:8080", |s| s), a.num("sample", 500).unwrap_or(500)),
        "status" => a.num("port", 8090).and_then(|p| compare::get(&format!("127.0.0.1:{p}"), "/status")).map(|(_, b)| println!("{b}")),
        _ => { println!("{HELP}"); Ok(()) }
    };
    if let Err(e) = r {
        eprintln!("{e}");
        std::process::exit(1);
    }
}
