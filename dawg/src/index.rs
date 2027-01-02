//! Follows Doginals from coin to coin.
//!
//! Other indexers remember every coin on the chain. ÐAWG remembers only the coins that hold a Doginal, and asks Dogecoin
//! Core for an amount in the few cases where one is needed. The results must be identical.
//!
//! How a Doginal moves (the same rules as ord-dogecoin):
//!  * it sits at a fixed place (offset) inside a coin's koinu, and koinu flow first-in, first-out through a transaction;
//!  * a new Doginal lands on the first koinu of its transaction, unless a Doginal already sits there;
//!  * one that ends up in the fee goes to the block's coinbase, after the reward and the fees of earlier transactions;
//!  * a Doginal in several parts is followed through the transaction spent by each next part's first input;
//!  * numbers are given out in the order Doginals are placed.
use crate::chain::{hex_rev, parse_tx, Block, Hash, Tx};
use crate::db::{Db, V};
use crate::envelope::{first, may_start, next, Step};
use crate::names::{Find, Move, Registry};
use crate::tokens::{owner, scan, Event, Kv, Ledger, Owner, FIRST_DUNE};
use std::collections::{BTreeMap, HashMap};
use std::sync::atomic::{AtomicUsize, Ordering};

pub const FIRST_HEIGHT: u32 = 4_609_723; // the block of the first Doginal
const SUBSIDY: u64 = 10_000 * 100_000_000; // every block since 600,000
pub const UNDO: u32 = 2_000; // how many of the newest blocks can be undone
const SCHEMA: i64 = 2;

#[derive(Clone, Debug, PartialEq)]
pub struct Rec {
    pub first: Hash, // the transaction in its id
    pub last: Hash,  // the transaction that completed it
    pub height: u32,
    pub parts: u32,
    pub body: u64,
    pub at: Hash, // the coin holding it now
    pub vout: u32,
    pub off: u64,
    pub value: u64, // that coin's amount
    pub lost: bool, // the miner didn't collect it: gone for good
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Partial {
    first: Hash,
    left: u64,
    parts: u32,
    body: u64,
}

/// Amounts of coins made outside the block being read.
pub trait Lookup: Find {
    fn amount(&mut self, id: &Hash, vout: u32) -> Result<u64, String>;
    /// These will probably be asked for next, so they can be looked up side by side. Leaving any out changes nothing but the time.
    fn prepare(&mut self, _want: &[(Hash, u32)]) {}
    /// Called with every block, so recent amounts needn't be looked up.
    fn remember(&mut self, b: &Block);
}

/// "Probably have it / certainly don't": answers most questions without touching the disk.
struct Filter {
    bits: Vec<u64>,
    count: usize,
}

fn key64(h: &Hash, n: u32) -> u64 {
    let a = u64::from_le_bytes(h[..8].try_into().unwrap()) ^ (n as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15);
    let a = (a ^ a >> 30).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    let a = (a ^ a >> 27).wrapping_mul(0x94d0_49bb_1331_11eb);
    a ^ a >> 31
}

impl Filter {
    fn new(expect: usize) -> Filter {
        let bits = expect.max(1 << 20).saturating_mul(12).next_power_of_two();
        Filter { bits: vec![0; bits / 64], count: 0 }
    }
    // Four bits in one word, so a check costs one memory read.
    fn spot(&self, k: u64) -> (usize, u64) {
        let m = 1 << (k & 63) | 1 << (k >> 6 & 63) | 1 << (k >> 12 & 63) | 1 << (k >> 18 & 63);
        ((k >> 24) as usize & (self.bits.len() - 1), m)
    }
    fn add(&mut self, k: u64) {
        let (i, m) = self.spot(k);
        self.count += (self.bits[i] & m != m) as usize;
        self.bits[i] |= m;
    }
    fn has(&self, k: u64) -> bool {
        let (i, m) = self.spot(k);
        self.bits[i] & m == m
    }
    fn full(&self) -> bool {
        self.count > self.bits.len() * 64 / 10
    }
}

const PARTIAL_KEY: u32 = u32::MAX; // never a real output number
const DUNE_COIN: u32 = 1 << 31; // added to an output number: this coin holds Dunes

/// A DRC-20 transfer waiting in this Doginal.
fn waiting_key(num: u64) -> u64 {
    let mut h = [0; 32];
    h[..8].copy_from_slice(&num.to_le_bytes());
    key64(&h, u32::MAX - 1)
}

/// A name that may move.
fn named_key(num: u64) -> u64 {
    let mut h = [0; 32];
    h[..8].copy_from_slice(&num.to_le_bytes());
    key64(&h, u32::MAX - 2)
}

struct Flot {
    offset: u64,
    tx: usize, // the transaction in this block that moves or makes it
    num: Option<u64>, // None: new, gets its number when placed
    fresh: Option<(Partial, Hash)>,
}

/// Shares work out over up to `at_once` threads. Each has its own `T` to work with.
pub fn side_by_side<T: Send, I: Sync, R: Send>(tools: &mut [T], items: &[I], f: impl Fn(&mut T, &I) -> Option<R> + Sync) -> Vec<R> {
    let next = AtomicUsize::new(0);
    let n = tools.len().min(items.len().div_ceil(2));
    std::thread::scope(|s| {
        let all: Vec<_> = tools[..n].iter_mut().map(|t| {
            let (next, f) = (&next, &f);
            s.spawn(move || {
                let mut out = vec![];
                while let Some(x) = items.get(next.fetch_add(1, Ordering::Relaxed)) {
                    out.extend(f(t, x));
                }
                out
            })
        }).collect();
        all.into_iter().flat_map(|t| t.join().expect("a lookup stopped")).collect()
    })
}

pub struct Index {
    db: Db,
    path: String,
    /// How many things to look up on disk at once. An SSD answers many questions in the time of one.
    pub at_once: usize,
    pub worth_it: usize,
    readers: Vec<Db>,
    pub height: Option<u32>, // the last block applied
    pub hash: Hash,
    first_height: u32,
    next_num: u64,
    saved_num: u64, // numbers below this are on disk
    filter: Filter,
    // Changes not on disk yet:
    recs: HashMap<u64, Rec>,
    saved_at: HashMap<u64, (Hash, u32)>, // where the disk still says a changed Doginal is
    coins: HashMap<(Hash, u32), Vec<u64>>,
    partials: HashMap<Hash, Option<Partial>>,
    blocks: Vec<(u32, Hash, u32)>,
    undo: Vec<(u32, Vec<u8>, Vec<u8>)>,
    kv: Kv,
    events: Vec<Event>,
    moves: Vec<Move>,
    names: bool, // false: this folder was begun before ÐAWG kept names, so its list would be incomplete
    block_num: u64, // the first number this block can give out
    // Undo notes for the block being read:
    note: Option<Vec<u8>>,
    noted: std::collections::HashSet<u64>,
}

/// Only the first 8 bytes go in the lookup tables, to keep them small. Matches are always checked against the full hash.
fn short(h: &Hash) -> i64 {
    i64::from_le_bytes(h[..8].try_into().unwrap())
}

fn h32(v: Vec<u8>) -> Result<Hash, String> {
    v.try_into().map_err(|_| "damaged database: bad hash".to_string())
}

impl Rec {
    fn bytes(&self, o: &mut Vec<u8>) {
        o.extend(self.first);
        o.extend(self.last);
        o.extend(self.at);
        for v in [self.height as u64, self.parts as u64, self.body, self.vout as u64, self.off, self.value, self.lost as u64] {
            o.extend(v.to_le_bytes());
        }
    }
    const SIZE: usize = 96 + 56;
    fn from(b: &[u8]) -> Rec {
        let h = |i: usize| -> Hash { b[i * 32..i * 32 + 32].try_into().unwrap() };
        let n = |i: usize| u64::from_le_bytes(b[96 + i * 8..104 + i * 8].try_into().unwrap());
        Rec { first: h(0), last: h(1), at: h(2), height: n(0) as u32, parts: n(1) as u32, body: n(2), vout: n(3) as u32, off: n(4), value: n(5), lost: n(6) != 0 }
    }
}

const REC_COLS: &str = "txid,last,height,parts,body,at,vout,off,value,lost";

fn rec_from(s: &crate::db::Stmt, c: i32) -> Result<Rec, String> {
    let first = h32(s.b(c))?;
    let or = |v: Vec<u8>, d: Hash| if v.is_empty() { Ok(d) } else { h32(v) };
    let last = or(s.b(c + 1), first)?;
    Ok(Rec {
        first, last, height: s.i(c + 2) as u32, parts: s.i(c + 3) as u32, body: s.i(c + 4) as u64, at: or(s.b(c + 5), last)?,
        vout: s.i(c + 6) as u32, off: s.i(c + 7) as u64, value: s.i(c + 8) as u64, lost: s.i(c + 9) != 0,
    })
}

/// Reads one Doginal straight from disk by number, or by the transaction in its id.
pub fn rec_by_num(db: &Db, num: u64) -> Result<Option<Rec>, String> {
    let mut r = None;
    db.each(&format!("SELECT {REC_COLS} FROM doginals WHERE num=?"), &[V::I(num as i64)], |s| { r = Some(rec_from(s, 0)?); Ok(()) })?;
    Ok(r)
}

pub fn rec_by_id(db: &Db, id: &Hash) -> Result<Option<(u64, Rec)>, String> {
    let mut nums = vec![];
    db.each("SELECT num FROM ids WHERE h=?", &[V::I(short(id))], |s| { nums.push(s.i(0) as u64); Ok(()) })?;
    for n in nums {
        if let Some(r) = rec_by_num(db, n)?.filter(|r| r.first == *id) {
            return Ok(Some((n, r)));
        }
    }
    Ok(None)
}

/// The Doginals a coin holds, straight from disk, in the order they sit in it.
pub fn on_coin(db: &Db, at: &Hash, vout: u32) -> Result<Vec<(u64, Rec)>, String> {
    let mut nums = vec![];
    db.each("SELECT num FROM coins WHERE h=? AND vout=?", &[V::I(short(at)), V::I(vout as i64)], |s| { nums.push(s.i(0) as u64); Ok(()) })?;
    let mut v = vec![];
    for n in nums {
        let r = rec_by_num(db, n)?.ok_or("damaged database: a coin points at a missing Doginal")?;
        if r.at == *at && r.vout == vout && !r.lost {
            v.push((n, r));
        }
    }
    v.sort_by_key(|(_, r)| r.off);
    Ok(v)
}

impl Index {
    pub fn open(path: &str, first_height: u32) -> Result<Index, String> {
        let db = Db::open(path, true)?;
        db.exec("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-400000; PRAGMA wal_autocheckpoint=20000;
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS blocks(height INTEGER PRIMARY KEY, hash BLOB NOT NULL, time INTEGER NOT NULL);
            -- `last` and `at` are left out when they equal the column they'd repeat (most rows)
            CREATE TABLE IF NOT EXISTS doginals(num INTEGER PRIMARY KEY, txid BLOB NOT NULL, last BLOB, height INTEGER NOT NULL, parts INTEGER NOT NULL,
                body INTEGER NOT NULL, at BLOB, vout INTEGER NOT NULL, off INTEGER NOT NULL, value INTEGER NOT NULL, lost INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS ids(h INTEGER NOT NULL, num INTEGER NOT NULL, PRIMARY KEY(h, num)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS coins(h INTEGER NOT NULL, vout INTEGER NOT NULL, num INTEGER NOT NULL, PRIMARY KEY(h, vout, num)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS partials(txid BLOB PRIMARY KEY, first BLOB NOT NULL, left BLOB NOT NULL, parts INTEGER NOT NULL, body INTEGER NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS tokens(k BLOB PRIMARY KEY, v BLOB NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS undo(height INTEGER PRIMARY KEY, notes BLOB NOT NULL, tokens BLOB NOT NULL);")?;
        db.exec(&format!("INSERT OR IGNORE INTO meta VALUES('schema',{SCHEMA}),('first_height',{first_height}),('next',0)"))?;
        if db.int("SELECT v FROM meta WHERE k='schema'", &[])? != Some(SCHEMA) {
            return Err("this database was made by a different ÐAWG version. Delete its data folder to start again".into());
        }
        if db.int("SELECT v FROM meta WHERE k='first_height'", &[])? != Some(first_height as i64) {
            return Err("this database starts at a different block".into());
        }
        let next_num = db.int("SELECT v FROM meta WHERE k='next'", &[])?.unwrap_or(0) as u64;
        let mut ix = Index {
            height: None, hash: [0; 32], first_height, next_num, saved_num: next_num, filter: Filter::new(0), recs: HashMap::new(), saved_at: HashMap::new(),
            coins: HashMap::new(), partials: HashMap::new(), blocks: vec![], undo: vec![], kv: Kv::default(), events: vec![], moves: vec![], names: false, block_num: 0, note: None, noted: Default::default(), db,
            path: path.into(), at_once: 1, worth_it: 8, readers: vec![],
        };
        ix.load_tip()?;
        if ix.height.is_none() {
            ix.db.exec("INSERT OR IGNORE INTO meta VALUES('names',1)")?;
        }
        ix.names = ix.db.int("SELECT v FROM meta WHERE k='names'", &[])? == Some(1);
        ix.load_filter()?;
        Ok(ix)
    }

    fn load_tip(&mut self) -> Result<(), String> {
        let mut t = None;
        self.db.each("SELECT height, hash FROM blocks ORDER BY height DESC LIMIT 1", &[], |s| { t = Some((s.i(0) as u32, h32(s.b(1))?)); Ok(()) })?;
        (self.height, self.hash) = t.map_or((None, [0; 32]), |(h, x)| (Some(h), x));
        Ok(())
    }

    fn load_filter(&mut self) -> Result<(), String> {
        let n = self.db.int("SELECT (SELECT count(*) FROM coins) + (SELECT count(*) FROM partials) + (SELECT count(*) FROM tokens WHERE k>=x'43' AND k<x'44') + (SELECT count(*) FROM tokens WHERE k>=x'58' AND k<x'59') + (SELECT count(*) FROM tokens WHERE k>=x'6d' AND k<x'6e')", &[])?.unwrap_or(0) as usize;
        let mut f = Filter::new(n * 2);
        // `coins` holds the first 8 bytes, which is all the filter uses.
        self.db.each("SELECT h, vout FROM coins", &[], |s| {
            let mut h = [0; 32];
            h[..8].copy_from_slice(&s.i(0).to_le_bytes());
            f.add(key64(&h, s.i(1) as u32));
            Ok(())
        })?;
        self.db.each("SELECT txid FROM partials", &[], |s| { f.add(key64(&h32(s.b(0))?, PARTIAL_KEY)); Ok(()) })?;
        scan(&self.db, b"C", b"", u32::MAX, |k, _| {
            f.add(key64(&h32(k[1..33].to_vec())?, u32::from_be_bytes(k[33..37].try_into().unwrap()) | DUNE_COIN));
            Ok(())
        })?;
        scan(&self.db, b"X", b"", u32::MAX, |k, _| { f.add(waiting_key(u64::from_be_bytes(k[1..9].try_into().unwrap()))); Ok(()) })?;
        scan(&self.db, b"m", b"", u32::MAX, |k, _| { f.add(named_key(u64::from_be_bytes(k[1..9].try_into().unwrap()))); Ok(()) })?;
        self.filter = f;
        Ok(())
    }

    pub fn next_height(&self) -> u32 {
        self.height.map_or(self.first_height, |h| h + 1)
    }
    pub fn total(&self) -> u64 {
        self.next_num
    }
    pub fn pending(&self) -> usize {
        self.recs.len() + self.blocks.len() + self.partials.len() + self.kv.over.len()
    }

    fn rec(&self, num: u64) -> Result<Rec, String> {
        match self.recs.get(&num) {
            Some(r) => Ok(r.clone()),
            None => rec_by_num(&self.db, num)?.ok_or("damaged database: missing Doginal".into()),
        }
    }

    fn on(&self, at: &Hash, vout: u32) -> Result<Vec<(u64, Rec)>, String> {
        if !self.filter.has(key64(at, vout)) {
            return Ok(vec![]);
        }
        let mut v: Vec<(u64, Rec)> = on_coin(&self.db, at, vout)?.into_iter().filter(|(n, _)| !self.recs.contains_key(n)).collect();
        for n in self.coins.get(&(*at, vout)).into_iter().flatten() {
            v.push((*n, self.recs[n].clone()));
        }
        v.sort_by_key(|(_, r)| r.off);
        Ok(v)
    }

    fn partial(&self, id: &Hash) -> Result<Option<Partial>, String> {
        if !self.filter.has(key64(id, PARTIAL_KEY)) {
            return Ok(None);
        }
        if let Some(p) = self.partials.get(id) {
            return Ok(*p);
        }
        let mut r = None;
        self.db.each("SELECT first,left,parts,body FROM partials WHERE txid=?", &[V::B(id)], |s| {
            let left = s.b(1).try_into().map_err(|_| "damaged database: bad part count")?;
            r = Some(Partial { first: h32(s.b(0))?, left: u64::from_le_bytes(left), parts: s.i(2) as u32, body: s.i(3) as u64 });
            Ok(())
        })?;
        Ok(r)
    }

    // Undo notes: 'D' num had-one? old record · 'P' txid had-one? old partial. Read back newest first.
    fn note_rec(&mut self, num: u64, old: Option<&Rec>) {
        if self.note.is_some() && self.noted.insert(num) {
            let n = self.note.as_mut().unwrap();
            let mut e = vec![b'D'];
            e.extend(num.to_le_bytes());
            e.push(old.is_some() as u8);
            match old { Some(r) => r.bytes(&mut e), None => e.resize(10 + Rec::SIZE, 0) }
            n.extend(e);
        }
    }

    fn set_partial(&mut self, id: &Hash, p: Option<Partial>) -> Result<(), String> {
        let old = self.partial(id)?;
        if let Some(n) = self.note.as_mut() {
            n.push(b'P');
            n.extend(id);
            n.push(old.is_some() as u8);
            let o = old.unwrap_or(Partial { first: [0; 32], left: 0, parts: 0, body: 0 });
            n.extend(o.first);
            for v in [o.left, o.parts as u64, o.body] {
                n.extend(v.to_le_bytes());
            }
        }
        if p.is_some() {
            self.filter.add(key64(id, PARTIAL_KEY));
        }
        self.partials.insert(*id, p);
        Ok(())
    }

    /// Puts a Doginal's record in the pending changes, keeping the coin lookups in step.
    fn set_rec(&mut self, num: u64, new: Option<Rec>) -> Result<(), String> {
        let old = match self.recs.remove(&num) {
            Some(r) => Some(r),
            None if num >= self.saved_num => None,
            None => {
                let r = rec_by_num(&self.db, num)?;
                if let Some(r) = r.as_ref().filter(|r| !r.lost) {
                    self.saved_at.insert(num, (r.at, r.vout));
                }
                None
            }
        };
        if let Some(r) = old.filter(|r| !r.lost) {
            if let Some(v) = self.coins.get_mut(&(r.at, r.vout)) {
                v.retain(|n| *n != num);
                if v.is_empty() {
                    self.coins.remove(&(r.at, r.vout));
                }
            }
        }
        if let Some(r) = new {
            if !r.lost {
                self.filter.add(key64(&r.at, r.vout));
                self.coins.entry((r.at, r.vout)).or_default().push(num);
            }
            self.recs.insert(num, r);
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn place(&mut self, f: Flot, to: Option<Owner>, now: Option<Owner>, height: u32, at: Hash, vout: u32, off: u64, value: u64, lost: bool) -> Result<(), String> {
        let (num, mut r) = match (f.num, f.fresh) {
            (Some(n), _) => {
                let r = self.rec(n)?;
                // Only the first move of a one-part Doginal can carry a DRC-20 transfer.
                if r.at == r.first && (n >= self.block_num || self.filter.has(waiting_key(n))) {
                    self.events.push(Event { tx: f.tx, num: n, new: false, to });
                }
                if self.names && (n >= self.block_num || self.filter.has(named_key(n))) {
                    self.moves.push(Move { tx: f.tx, num: n, new: false, to: now });
                }
                self.note_rec(n, Some(&r));
                (n, r)
            }
            (None, Some((p, last))) => {
                let n = self.next_num;
                self.next_num += 1;
                self.note_rec(n, None);
                if f.tx > 0 && p.parts == 1 {
                    self.events.push(Event { tx: f.tx, num: n, new: true, to });
                    if self.names {
                        self.moves.push(Move { tx: f.tx, num: n, new: true, to: now });
                    }
                }
                (n, Rec { first: p.first, last, height, parts: p.parts, body: p.body, at, vout, off, value, lost })
            }
            _ => unreachable!(),
        };
        (r.at, r.vout, r.off, r.value, r.lost) = (at, vout, off, value, lost);
        self.set_rec(num, Some(r))
    }

    /// Applies one block. `keep_undo` is set for recent blocks, which the network may still replace.
    /// On an error nothing can be trusted any more: the caller must drop this Index and open it again.
    pub fn apply(&mut self, b: &Block, height: u32, keep_undo: bool, look: &mut dyn Lookup) -> Result<(), String> {
        if height != self.next_height() || self.height.is_some() && b.prev != self.hash {
            return Err("blocks out of order".into());
        }
        if self.filter.full() {
            self.flush()?;
            self.load_filter()?;
        }
        self.note = keep_undo.then(|| { let mut v = Vec::new(); v.extend(self.next_num.to_le_bytes()); v });
        self.noted.clear();
        self.kv.start_block(keep_undo);
        self.events.clear();
        self.moves.clear();
        self.block_num = self.next_num;
        let mut to_fee: Vec<(usize, Flot)> = vec![];
        let inside: HashMap<Hash, usize> = b.txs.iter().enumerate().map(|(i, t)| (t.txid, i)).collect();
        if self.at_once > 1 {
            self.ahead(b, &inside, look);
        }
        for i in 1..b.txs.len() {
            self.apply_tx(b, i, height, look, &mut to_fee)?;
        }
        // Doginals spent as fees sit after the reward and the fees of the transactions before theirs.
        let mut late = vec![];
        if let Some(last) = to_fee.iter().map(|(i, _)| *i).max() {
            if self.at_once > 1 {
                let ins = b.txs[1..=last].iter().flat_map(|t| &t.ins);
                look.prepare(&ins.filter(|x| !inside.contains_key(&x.prev)).map(|x| (x.prev, x.vout)).collect::<Vec<_>>());
            }
            let mut before = BTreeMap::new();
            let mut fees = SUBSIDY;
            for (i, t) in b.txs.iter().enumerate().take(last + 1).skip(1) {
                before.insert(i, fees);
                let mut inp = 0u64;
                for x in &t.ins {
                    inp += match inside.get(&x.prev) {
                        Some(j) => b.txs[*j].outs.get(x.vout as usize).ok_or("spends a missing output")?.value,
                        None => look.amount(&x.prev, x.vout)?,
                    };
                }
                fees += inp.checked_sub(t.outs.iter().map(|o| o.value).sum()).ok_or("a transaction spends more than it has")?;
            }
            for (i, mut f) in to_fee {
                f.offset += before[&i];
                late.push(f);
            }
        }
        let mut own = self.reveal(b, 0, &[])?;
        own.extend(late);
        for f in self.spread(b, 0, own, height)? {
            self.place(f, None, None, height, [0; 32], u32::MAX, 0, 0, true)?;
        }
        self.apply_tokens(b, height)?;
        if !self.moves.is_empty() {
            let Index { db, kv, moves, filter, .. } = self;
            for n in (Registry { db, kv, height }).block(b, std::mem::take(moves), look)? {
                filter.add(named_key(n));
            }
        }
        if let Some(n) = self.note.take() {
            self.undo.push((height, n, self.kv.notes.take().unwrap_or_default()));
        }
        look.remember(b);
        self.blocks.push((height, b.hash, b.time));
        (self.height, self.hash) = (Some(height), b.hash);
        Ok(())
    }

    /// Looks up, many at a time, what this block will probably need from the disk. It decides nothing: `apply_tx` asks
    /// again for everything, and finds most of it in memory. So a wrong guess or a failed read costs time and no more.
    fn ahead(&mut self, b: &Block, inside: &HashMap<Hash, usize>, look: &mut dyn Lookup) {
        let (mut amounts, mut held) = (vec![], vec![]);
        for t in &b.txs[1..] {
            let holds = |x: &crate::chain::TxIn| self.filter.has(key64(&x.prev, x.vout));
            // Amounts only matter for the coins in front of the last one that holds something.
            let Some(last) = t.ins.iter().rposition(holds) else { continue };
            for x in &t.ins[..=last] {
                if inside.contains_key(&x.prev) {
                    continue;
                }
                if holds(x) { held.push((x.prev, x.vout)) } else { amounts.push((x.prev, x.vout)) }
            }
        }
        look.prepare(&amounts);
        if held.len() < self.worth_it {
            return;
        }
        while self.readers.len() < self.at_once {
            match Db::open(&self.path, false) {
                Ok(d) => self.readers.push(d),
                Err(_) => break,
            }
        }
        // Reading the rows leaves them in the computer's own memory, where the real lookup finds them.
        side_by_side(&mut self.readers, &held, |db, (at, vout)| on_coin(db, at, *vout).err().map(|_| ()));
    }

    fn apply_tokens(&mut self, b: &Block, height: u32) -> Result<(), String> {
        let Index { db, kv, filter, events, .. } = self;
        let mut l = Ledger { db, kv, height };
        for n in l.drc20(b, std::mem::take(events))? {
            filter.add(waiting_key(n));
        }
        if height >= FIRST_DUNE {
            for i in 0..b.txs.len() {
                for v in l.dunes(b, i, &|t, v| filter.has(key64(t, v | DUNE_COIN)))? {
                    filter.add(key64(&b.txs[i].txid, v | DUNE_COIN));
                }
            }
        }
        Ok(())
    }

    fn apply_tx(&mut self, b: &Block, i: usize, height: u32, look: &mut dyn Lookup, to_fee: &mut Vec<(usize, Flot)>) -> Result<(), String> {
        let t = &b.txs[i];
        let mut flots = vec![];
        let mut held: Vec<(usize, Vec<(u64, Rec)>)> = vec![];
        for (k, x) in t.ins.iter().enumerate() {
            let v = self.on(&x.prev, x.vout)?;
            if !v.is_empty() {
                held.push((k, v));
            }
        }
        if let Some(last) = held.last().map(|(k, _)| *k) {
            let mut before = 0u64;
            let mut h = held.into_iter().peekable();
            for (k, x) in t.ins.iter().enumerate().take(last + 1) {
                if h.peek().is_some_and(|(j, _)| *j == k) {
                    let (_, v) = h.next().unwrap();
                    let value = v[0].1.value;
                    flots.extend(v.into_iter().map(|(n, r)| Flot { offset: before + r.off, tx: i, num: Some(n), fresh: None }));
                    before += value;
                } else {
                    before += match b.txs[..i].iter().rev().find(|p| p.txid == x.prev) {
                        Some(p) => p.outs.get(x.vout as usize).ok_or("spends a missing output")?.value,
                        None => look.amount(&x.prev, x.vout)?,
                    };
                }
            }
        }
        flots.extend(self.reveal(b, i, &flots)?);
        if flots.is_empty() {
            return Ok(());
        }
        let total: u64 = t.outs.iter().map(|o| o.value).sum();
        for mut f in self.spread(b, i, flots, height)? {
            f.offset -= total;
            to_fee.push((i, f));
        }
        Ok(())
    }

    /// Looks for a new (or continued) Doginal in a transaction's first input.
    fn reveal(&mut self, b: &Block, i: usize, held: &[Flot]) -> Result<Vec<Flot>, String> {
        if held.iter().any(|f| f.offset == 0) {
            return Ok(vec![]);
        }
        let t = &b.txs[i];
        let x = &t.ins[0];
        let script = &b.raw[x.script.0..x.script.1];
        let open = self.partial(&x.prev)?;
        let step = match open {
            // An unfinished Doginal takes the next spend of any output of its last part; if that isn't the next part, the
            // spend isn't a Doginal at all, and the unfinished one keeps waiting.
            Some(p) => next(script, p.left),
            None if may_start(script) => first(script),
            None => return Ok(vec![]),
        };
        let had = open.unwrap_or(Partial { first: t.txid, left: 0, parts: 0, body: 0 });
        let grown = |left, body| Partial { first: had.first, left, parts: had.parts + 1, body: had.body + body };
        match step {
            Step::No => Ok(vec![]),
            Step::More { left, body } => {
                if open.is_some() {
                    self.set_partial(&x.prev, None)?;
                }
                self.set_partial(&t.txid, Some(grown(left, body)))?;
                Ok(vec![])
            }
            Step::Done { body } => {
                if open.is_some() {
                    self.set_partial(&x.prev, None)?;
                }
                Ok(vec![Flot { offset: 0, tx: i, num: None, fresh: Some((grown(0, body), t.txid)) }])
            }
        }
    }

    /// Places Doginals in a transaction's outputs; returns the ones that fall past the end.
    fn spread(&mut self, b: &Block, i: usize, mut flots: Vec<Flot>, height: u32) -> Result<Vec<Flot>, String> {
        let t = &b.txs[i];
        flots.sort_by_key(|f| f.offset);
        let mut it = flots.into_iter().peekable();
        let mut start = 0u64;
        for (v, o) in t.outs.iter().enumerate() {
            let end = start + o.value;
            while it.peek().is_some_and(|f| f.offset < end) {
                let f = it.next().unwrap();
                let off = f.offset - start;
                let now = owner(&b.raw[o.script.0..o.script.1]);
                let own = (f.tx == i).then_some(now);
                self.place(f, own, Some(now), height, t.txid, v as u32, off, o.value, false)?;
            }
            start = end;
        }
        Ok(it.collect())
    }

    /// Writes everything pending in one step: after a crash or power cut the database is at the old point or the new one.
    pub fn flush(&mut self) -> Result<(), String> {
        if self.blocks.is_empty() && self.recs.is_empty() && self.partials.is_empty() {
            return Ok(());
        }
        self.db.exec("BEGIN IMMEDIATE")?;
        let r = self.write();
        match r {
            Ok(()) => self.db.exec("COMMIT")?,
            Err(e) => {
                let _ = self.db.exec("ROLLBACK");
                return Err(e);
            }
        }
        self.recs.clear();
        self.saved_at.clear();
        self.coins.clear();
        self.partials.clear();
        self.blocks.clear();
        self.undo.clear();
        self.kv.over.clear();
        self.saved_num = self.next_num;
        Ok(())
    }

    fn write(&mut self) -> Result<(), String> {
        let db = &self.db;
        let mut nums: Vec<u64> = self.recs.keys().copied().collect();
        nums.sort_unstable();
        // Sorted, so the disk is written in order instead of jumping around.
        let mut del: Vec<(i64, i64, i64)> = vec![];
        let mut add: Vec<(i64, i64, i64)> = vec![];
        let mut ids: Vec<(i64, i64)> = vec![];
        {
            let mut ins = db.prep(&format!("INSERT INTO doginals(num,{REC_COLS}) VALUES(?,?,?,?,?,?,?,?,?,?,?)"))?;
            let mut upd = db.prep("UPDATE doginals SET at=?, vout=?, off=?, value=?, lost=? WHERE num=?")?;
            for n in nums {
                let r = &self.recs[&n];
                let at = if r.at == r.last { V::Null } else { V::B(&r.at) };
                let rest = [V::I(r.vout as i64), V::I(r.off as i64), V::I(r.value as i64), V::I(r.lost as i64)];
                let [vo, of, va, lo] = rest;
                if n < self.saved_num {
                    upd.run(&[at, vo, of, va, lo, V::I(n as i64)])?;
                } else {
                    let last = if r.last == r.first { V::Null } else { V::B(&r.last) };
                    ins.run(&[V::I(n as i64), V::B(&r.first), last, V::I(r.height as i64), V::I(r.parts as i64), V::I(r.body as i64), at, vo, of, va, lo])?;
                    ids.push((short(&r.first), n as i64));
                }
                let new = (!r.lost).then_some((r.at, r.vout));
                let old = self.saved_at.get(&n).copied();
                if new != old {
                    del.extend(old.map(|(h, v)| (short(&h), v as i64, n as i64)));
                    add.extend(new.map(|(h, v)| (short(&h), v as i64, n as i64)));
                }
            }
            for v in [&mut del, &mut add] {
                v.sort_unstable();
            }
            ids.sort_unstable();
            let mut s = db.prep("DELETE FROM coins WHERE h=? AND vout=? AND num=?")?;
            for (h, v, n) in del {
                s.run(&[V::I(h), V::I(v), V::I(n)])?;
            }
            // OR IGNORE: two coins can share a short key; the full hash in `doginals` tells them apart
            let mut s = db.prep("INSERT OR IGNORE INTO coins VALUES(?,?,?)")?;
            for (h, v, n) in add {
                s.run(&[V::I(h), V::I(v), V::I(n)])?;
            }
            let mut s = db.prep("INSERT INTO ids VALUES(?,?)")?;
            for (h, n) in ids {
                s.run(&[V::I(h), V::I(n)])?;
            }
            let mut put = db.prep("INSERT OR REPLACE INTO partials VALUES(?,?,?,?,?)")?;
            let mut rm = db.prep("DELETE FROM partials WHERE txid=?")?;
            for (id, p) in &self.partials {
                match p {
                    Some(p) => put.run(&[V::B(id), V::B(&p.first), V::B(&p.left.to_le_bytes()), V::I(p.parts as i64), V::I(p.body as i64)])?,
                    None => rm.run(&[V::B(id)])?,
                }
            }
            let mut s = db.prep("INSERT INTO blocks VALUES(?,?,?)")?;
            for (h, x, t) in &self.blocks {
                s.run(&[V::I(*h as i64), V::B(x), V::I(*t as i64)])?;
            }
            self.kv.write(db)?;
            let mut s = db.prep("INSERT INTO undo VALUES(?,?,?)")?;
            for (h, n, t) in &self.undo {
                s.run(&[V::I(*h as i64), V::B(n), V::B(t)])?;
            }
            db.prep("UPDATE meta SET v=? WHERE k='next'")?.run(&[V::I(self.next_num as i64)])?;
            let h = self.height.unwrap_or(0) as i64;
            db.prep("DELETE FROM undo WHERE height<=?")?.run(&[V::I(h - UNDO as i64)])?;
        }
        Ok(())
    }

    /// Takes back the newest block, because the network replaced it.
    pub fn undo_block(&mut self) -> Result<(), String> {
        self.flush()?;
        let h = self.height.ok_or("nothing to undo")?;
        let mut notes = None;
        self.db.each("SELECT notes, tokens FROM undo WHERE height=?", &[V::I(h as i64)], |s| { notes = Some((s.b(0), s.b(1))); Ok(()) })?;
        let (notes, tokens) = notes.ok_or("the network replaced more blocks than ÐAWG can undo; it has to index again from the start")?;
        let next_num = u64::from_le_bytes(notes.get(..8).ok_or("damaged undo notes")?.try_into().unwrap());
        let mut items = vec![];
        let mut p = 8;
        while p < notes.len() {
            let len = if notes[p] == b'D' { 10 + Rec::SIZE } else { 34 + 56 };
            items.push(notes.get(p..p + len).ok_or("damaged undo notes")?);
            p += len;
        }
        self.note = None;
        for e in items.into_iter().rev() {
            if e[0] == b'D' {
                let num = u64::from_le_bytes(e[1..9].try_into().unwrap());
                let old = (e[9] == 1).then(|| Rec::from(&e[10..]));
                self.set_rec(num, old)?;
            } else {
                let n = |i: usize| u64::from_le_bytes(e[66 + i * 8..74 + i * 8].try_into().unwrap());
                let old = (e[33] == 1).then(|| Partial { first: e[34..66].try_into().unwrap(), left: n(0), parts: n(1) as u32, body: n(2) });
                self.set_partial(&e[1..33].try_into().unwrap(), old)?;
            }
        }
        self.kv.undo(&self.db, &tokens)?;
        // Coins and transfers that are back must be found again when they're spent, even if ÐAWG was restarted since.
        for (k, _) in self.kv.over.iter().filter(|(_, v)| v.is_some()) {
            match k[0] {
                b'C' => self.filter.add(key64(&h32(k[1..33].to_vec())?, u32::from_be_bytes(k[33..37].try_into().unwrap()) | DUNE_COIN)),
                b'X' => self.filter.add(waiting_key(u64::from_be_bytes(k[1..9].try_into().unwrap()))),
                b'm' => self.filter.add(named_key(u64::from_be_bytes(k[1..9].try_into().unwrap()))),
                _ => {}
            }
        }
        self.next_num = next_num;
        // Doginals made in that block go away completely; the rest is written like any other change, in the same step.
        self.db.exec("BEGIN IMMEDIATE")?;
        let r = (|| {
            for (n, (at, vout)) in self.saved_at.iter().filter(|(n, _)| **n >= next_num) {
                self.db.prep("DELETE FROM coins WHERE h=? AND vout=? AND num=?")?.run(&[V::I(short(at)), V::I(*vout as i64), V::I(*n as i64)])?;
            }
            let mut gone = vec![];
            self.db.each("SELECT txid,num FROM doginals WHERE num>=?", &[V::I(next_num as i64)], |s| { gone.push((h32(s.b(0))?, s.i(1))); Ok(()) })?;
            for (t, n) in gone {
                self.db.prep("DELETE FROM ids WHERE h=? AND num=?")?.run(&[V::I(short(&t)), V::I(n)])?;
            }
            self.db.prep("DELETE FROM doginals WHERE num>=?")?.run(&[V::I(next_num as i64)])?;
            self.db.prep("DELETE FROM blocks WHERE height=?")?.run(&[V::I(h as i64)])?;
            self.db.prep("DELETE FROM undo WHERE height=?")?.run(&[V::I(h as i64)])?;
            self.write()
        })();
        if let Err(e) = r {
            let _ = self.db.exec("ROLLBACK");
            return Err(e);
        }
        self.db.exec("COMMIT")?;
        self.recs.clear();
        self.saved_at.clear();
        self.coins.clear();
        self.partials.clear();
        self.kv.over.clear();
        self.saved_num = self.next_num;
        self.load_tip()
    }
}

/// A transaction from Core, checked to really be the one asked for.
pub fn checked_tx(raw: &[u8], id: &Hash) -> Result<Tx, String> {
    let t = parse_tx(raw)?;
    if t.txid != *id {
        return Err(format!("Dogecoin Core sent a different transaction than {}", hex_rev(id)));
    }
    Ok(t)
}
