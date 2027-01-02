//! DRC-20 and Dunes balances, by the same rules as ord-dogecoin `94d0cc8`.
//!
//! Everything is kept as small key → value pairs, so one mechanism saves it, undoes it and survives a crash.
use crate::chain::{base58check, sha256, Block, Hash, Tx};
use crate::db::{Db, V};
use crate::envelope::{assemble, pushes_std, Std};
use crate::json::{field, object, Val};
use std::collections::{BTreeMap, HashMap, HashSet};

// ---------- storage ----------
#[derive(Default)]
pub struct Kv {
    pub over: HashMap<Vec<u8>, Option<Vec<u8>>>,
    pub notes: Option<Vec<u8>>,
    noted: HashSet<Vec<u8>>,
}

pub fn read(db: &Db, k: &[u8]) -> Result<Option<Vec<u8>>, String> {
    let mut r = None;
    db.each("SELECT v FROM tokens WHERE k=?", &[V::B(k)], |s| { r = Some(s.b(0)); Ok(()) })?;
    Ok(r)
}

/// Every pair whose key starts with `prefix`, in order.
pub fn scan(db: &Db, prefix: &[u8], after: &[u8], limit: u32, mut f: impl FnMut(Vec<u8>, Vec<u8>) -> Result<(), String>) -> Result<(), String> {
    let mut end = prefix.to_vec();
    end.extend([0xff; 80]); // longer than any key
    let from = if after.is_empty() { prefix } else { after };
    let sql = format!("SELECT k,v FROM tokens WHERE k{}? AND k<? ORDER BY k LIMIT ?", if after.is_empty() { ">=" } else { ">" });
    db.each(&sql, &[V::B(from), V::B(&end), V::I(limit as i64)], |s| f(s.b(0), s.b(1)))
}

pub fn count(db: &Db, prefix: &[u8]) -> Result<u64, String> {
    let mut end = prefix.to_vec();
    end.extend([0xff; 80]);
    Ok(db.int("SELECT count(*) FROM tokens WHERE k>=? AND k<?", &[V::B(prefix), V::B(&end)])?.unwrap_or(0) as u64)
}

impl Kv {
    pub fn start_block(&mut self, keep_undo: bool) {
        self.notes = keep_undo.then(Vec::new);
        self.noted.clear();
    }
    pub fn get(&self, db: &Db, k: &[u8]) -> Result<Option<Vec<u8>>, String> {
        match self.over.get(k) {
            Some(v) => Ok(v.clone()),
            None => read(db, k),
        }
    }
    pub fn put(&mut self, db: &Db, k: Vec<u8>, v: Option<Vec<u8>>) -> Result<(), String> {
        if self.notes.is_some() && !self.noted.contains(&k) {
            let old = self.get(db, &k)?;
            let n = self.notes.as_mut().unwrap();
            n.push(old.is_some() as u8);
            for part in [&k, old.as_ref().unwrap_or(&vec![])] {
                n.extend((part.len() as u32).to_le_bytes());
                n.extend(part.iter());
            }
            self.noted.insert(k.clone());
        }
        self.over.insert(k, v);
        Ok(())
    }
    /// Puts back what a block changed.
    pub fn undo(&mut self, db: &Db, notes: &[u8]) -> Result<(), String> {
        self.notes = None;
        let mut p = 0;
        let mut take = |n: usize| -> Result<&[u8], String> {
            let s = notes.get(p..p + n).ok_or("damaged undo notes")?;
            p += n;
            Ok(s)
        };
        while let Ok(had) = take(1) {
            let had = had[0] == 1;
            let mut part = || -> Result<Vec<u8>, String> {
                let n = u32::from_le_bytes(take(4)?.try_into().unwrap()) as usize;
                Ok(take(n)?.to_vec())
            };
            let (k, v) = (part()?, part()?);
            self.put(db, k, had.then_some(v))?;
        }
        Ok(())
    }
    pub fn write(&self, db: &Db) -> Result<(), String> {
        let mut ks: Vec<_> = self.over.iter().collect();
        ks.sort_unstable_by_key(|(k, _)| *k);
        let mut put = db.prep("INSERT INTO tokens VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v")?;
        let mut del = db.prep("DELETE FROM tokens WHERE k=?")?;
        for (k, v) in ks {
            match v {
                Some(v) => put.run(&[V::B(k), V::B(v)])?,
                None => del.run(&[V::B(k)])?,
            }
        }
        Ok(())
    }
}

pub struct W(pub Vec<u8>);
impl W {
    pub fn n(&mut self, mut n: u128) -> &mut W {
        while n > 127 {
            self.0.push(n as u8 | 128);
            n >>= 7;
        }
        self.0.push(n as u8);
        self
    }
    fn o(&mut self, n: Option<u128>) -> &mut W {
        match n { Some(n) => self.n(1).n(n), None => self.n(0) }
    }
    pub fn b(&mut self, b: &[u8]) -> &mut W {
        self.n(b.len() as u128);
        self.0.extend(b);
        self
    }
}
pub struct Rd<'a>(pub &'a [u8]);
impl Rd<'_> {
    pub fn n(&mut self) -> Result<u128, String> {
        let mut n = 0u128;
        for i in 0..19 {
            let (b, rest) = self.0.split_first().ok_or("damaged token record")?;
            self.0 = rest;
            n |= ((*b & 127) as u128) << (7 * i);
            if *b < 128 {
                return Ok(n);
            }
        }
        Err("damaged token record".into())
    }
    fn o(&mut self) -> Result<Option<u128>, String> {
        Ok(if self.n()? == 1 { Some(self.n()?) } else { None })
    }
    pub fn b(&mut self) -> Result<Vec<u8>, String> {
        let n = self.n()? as usize;
        let s = self.0.get(..n).ok_or("damaged token record")?.to_vec();
        self.0 = &self.0[n..];
        Ok(s)
    }
}

// ---------- owners ----------
/// Who a coin belongs to: an ordinary address, a script address, or any other script.
pub type Owner = [u8; 21];

pub fn owner(script: &[u8]) -> Owner {
    let mut o = [0; 21];
    let h = sha256(script);
    let (k, h): (u8, &[u8]) = match script {
        [0x76, 0xa9, 20, h @ .., 0x88, 0xac] if h.len() == 20 => (b'p', h),
        [0xa9, 20, h @ .., 0x87] if h.len() == 20 => (b's', h),
        _ => (b'x', &h[..20]),
    };
    o[0] = k;
    o[1..].copy_from_slice(h);
    o
}

pub fn owner_name(o: &Owner) -> String {
    match o[0] {
        b'p' => base58check(30, &o[1..]),
        b's' => base58check(22, &o[1..]),
        _ => format!("script-{}", o[1..].iter().map(|b| format!("{b:02x}")).collect::<String>()),
    }
}

pub fn key(kind: u8, parts: &[&[u8]]) -> Vec<u8> {
    let mut k = vec![kind];
    parts.iter().for_each(|p| k.extend(*p));
    k
}
// T name                  a DRC-20 token            B owner name       a DRC-20 balance
// H len name owner        someone holding it        X doginal          a DRC-20 transfer waiting to be sent
// Y owner doginal         the same, by owner        D id               a Dune
// n, m, h                 names: see names.rs       r, i, q            recovery records: see idents.rs
// N dune-number           its id                    C txid vout        Dunes on a coin
// A owner txid vout       the same, by owner        S                  counters
pub fn holder_key(tick: &[u8]) -> Vec<u8> {
    key(b'H', &[&[tick.len() as u8], tick])
}
pub fn coin_key(t: &Hash, vout: u32) -> Vec<u8> {
    key(b'C', &[t, &vout.to_be_bytes()])
}

// ---------- DRC-20 ----------
/// A plain decimal number as written in a message: `int` / 10^`scale`. `int` is None when it's beyond any possible amount.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Dec {
    int: Option<u128>,
    scale: u32,
}

fn dec(s: &str) -> Option<Dec> {
    if s.is_empty() || s.starts_with('.') || s.ends_with('.') || s.starts_with('_') {
        return None;
    }
    let (mut int, mut scale, mut dot) = (Some(0u128), 0u64, false);
    for c in s.bytes() {
        match c {
            b'0'..=b'9' => {
                int = int.and_then(|n| n.checked_mul(10)?.checked_add((c - b'0') as u128));
                scale += dot as u64;
            }
            b'_' => {} // the reference's number reader skips these
            b'.' if !dot => dot = true,
            _ => return None,
        }
    }
    (scale <= 18).then_some(Dec { int, scale: scale as u32 })
}

const P10: fn(u32) -> u128 = |n| 10u128.pow(n);

impl Dec {
    /// The amount in the token's smallest units; None if it isn't whole or is beyond any possible amount.
    fn units(self, decimals: u32) -> Option<u128> {
        let int = self.int?;
        if self.scale <= decimals {
            return int.checked_mul(P10(decimals - self.scale));
        }
        let d = P10(self.scale - decimals);
        (int % d == 0).then(|| int / d)
    }
    /// Above zero and at most 2^64-1, the most a token may have.
    fn sane(self) -> bool {
        self.int.is_some_and(|i| i > 0 && i <= u64::MAX as u128 * P10(self.scale))
    }
}

#[derive(Debug, PartialEq)]
pub enum Op {
    Deploy { tick: String, max: String, lim: Option<String>, dec: Option<String> },
    Mint { tick: String, amt: String },
    Transfer { tick: String, amt: String },
}

pub fn drc20_op(kind: &[u8], body: &[u8]) -> Option<Op> {
    let body = std::str::from_utf8(body).ok()?;
    let kind = std::str::from_utf8(kind).ok()?;
    if body.len() < 40 || !(kind.starts_with("text/plain") || kind.starts_with("application/json")) {
        return None;
    }
    let o = object(body)?;
    let text = |k: &str| match field(&o, k) { Some(Val::Text(s)) => Some(s.clone()), _ => None };
    // Some(None): left out, which is allowed. None: there, but not text, which spoils the message.
    let maybe = |k: &str| match field(&o, k) { None | Some(Val::Null) => Some(None), Some(Val::Text(s)) => Some(Some(s.clone())), _ => None };
    if text("p")? != "drc-20" {
        return None;
    }
    let tick = text("tick")?;
    match text("op")?.as_str() {
        "deploy" => Some(Op::Deploy { tick, max: text("max")?, lim: maybe("lim")?, dec: maybe("dec")? }),
        "mint" => Some(Op::Mint { tick, amt: text("amt")? }),
        "transfer" => Some(Op::Transfer { tick, amt: text("amt")? }),
        _ => None,
    }
}

/// Names are exactly 4 bytes, and capital letters don't matter.
pub fn tick_key(t: &str) -> Option<Vec<u8>> {
    (t.len() == 4).then(|| t.to_lowercase().into_bytes())
}

#[derive(Clone, Debug, PartialEq)]
pub struct Token {
    pub shown: String,
    pub deploy: u64,
    pub supply: u128,
    pub limit: u128,
    pub decimals: u32,
    pub minted: u128,
    pub by: Owner,
    pub height: u32,
    pub time: u32,
    pub last_mint: u32,
}

impl Token {
    fn bytes(&self) -> Vec<u8> {
        let mut w = W(vec![]);
        w.b(self.shown.as_bytes()).n(self.deploy as u128).n(self.supply).n(self.limit).n(self.decimals as u128).n(self.minted);
        w.b(&self.by).n(self.height as u128).n(self.time as u128).n(self.last_mint as u128);
        w.0
    }
    pub fn from(b: &[u8]) -> Result<Token, String> {
        let mut r = Rd(b);
        let bad = |_| "damaged token record".to_string();
        Ok(Token {
            shown: String::from_utf8(r.b()?).map_err(bad)?, deploy: r.n()? as u64, supply: r.n()?, limit: r.n()?, decimals: r.n()? as u32, minted: r.n()?,
            by: r.b()?.try_into().map_err(|_| "damaged token record")?, height: r.n()? as u32, time: r.n()? as u32, last_mint: r.n()? as u32,
        })
    }
}

/// (everything held, the part of it waiting in transfer Doginals)
pub fn balance_from(b: Option<Vec<u8>>) -> Result<(u128, u128), String> {
    match b {
        Some(b) => { let mut r = Rd(&b); Ok((r.n()?, r.n()?)) }
        None => Ok((0, 0)),
    }
}

pub struct Waiting {
    pub amount: u128,
    pub tick: Vec<u8>,
    pub owner: Owner,
}

pub fn waiting_from(b: &[u8]) -> Result<Waiting, String> {
    let mut r = Rd(b);
    Ok(Waiting { amount: r.n()?, tick: r.b()?, owner: r.b()?.try_into().map_err(|_| "damaged token record")? })
}

/// Something a block did with a Doginal that can matter to DRC-20.
pub struct Event {
    pub tx: usize,
    pub num: u64,
    pub new: bool,
    /// Who receives it, or None when it went to the miner instead of to one of its transaction's outputs.
    pub to: Option<Owner>,
}

pub struct Ledger<'a> {
    pub db: &'a Db,
    pub kv: &'a mut Kv,
    pub height: u32,
}

impl Ledger<'_> {
    fn get(&self, k: &[u8]) -> Result<Option<Vec<u8>>, String> {
        self.kv.get(self.db, k)
    }
    fn put(&mut self, k: Vec<u8>, v: Option<Vec<u8>>) -> Result<(), String> {
        self.kv.put(self.db, k, v)
    }
    fn token(&self, tick: &[u8]) -> Result<Option<Token>, String> {
        self.get(&key(b'T', &[tick]))?.map(|b| Token::from(&b)).transpose()
    }
    fn balance(&self, o: &Owner, tick: &[u8]) -> Result<(u128, u128), String> {
        balance_from(self.get(&key(b'B', &[o, tick]))?)
    }
    fn set_balance(&mut self, o: &Owner, tick: &[u8], was: u128, (total, moving): (u128, u128)) -> Result<(), String> {
        let v = (total > 0).then(|| { let mut w = W(vec![]); w.n(total).n(moving); w.0 });
        self.put(key(b'B', &[o, tick]), v)?;
        if (was > 0) != (total > 0) {
            let mut k = holder_key(tick);
            k.extend(o);
            self.put(k, (total > 0).then(Vec::new))?;
        }
        Ok(())
    }

    /// Runs one block's DRC-20 messages, in the order of its transactions. Returns new waiting transfers.
    pub fn drc20(&mut self, b: &Block, mut events: Vec<Event>) -> Result<Vec<u64>, String> {
        events.sort_by_key(|e| e.tx); // keeps the order within a transaction
        let mut made = vec![];
        for e in events {
            if !e.new {
                self.send(e.num, e.to)?;
                continue;
            }
            let Some(to) = e.to else { continue };
            let s = b.txs[e.tx].ins[0].script;
            let Some(op) = assemble(&[&b.raw[s.0..s.1]]).and_then(|c| drc20_op(&c.kind, &c.body)) else { continue };
            // A None inside means the rules refuse the message; it then changes nothing.
            match op {
                Op::Deploy { tick, max, lim, dec } => { self.deploy(b, e.num, to, &tick, &max, lim, dec)?; }
                Op::Mint { tick, amt } => { self.mint(to, &tick, &amt)?; }
                Op::Transfer { tick, amt } => made.extend(self.prepare(e.num, to, &tick, &amt)?),
            }
        }
        Ok(made)
    }

    #[allow(clippy::too_many_arguments)]
    fn deploy(&mut self, b: &Block, num: u64, by: Owner, name: &str, max: &str, lim: Option<String>, places: Option<String>) -> Result<Option<()>, String> {
        let Some(tick) = tick_key(name) else { return Ok(None) };
        if self.token(&tick)?.is_some() {
            return Ok(None);
        }
        let t = (|| {
            let decimals = match places { Some(p) => dec(&p)?.units(0).filter(|d| *d <= 18)? as u32, None => 18 };
            let (max, lim) = (dec(max)?, dec(lim.as_deref().unwrap_or(max))?);
            if !max.sane() || !lim.sane() {
                return None;
            }
            Some(Token { shown: name.into(), deploy: num, supply: max.units(decimals)?, limit: lim.units(decimals)?, decimals, minted: 0, by, height: self.height, time: b.time, last_mint: self.height })
        })();
        match t {
            Some(t) => self.put(key(b'T', &[&tick]), Some(t.bytes())).map(Some),
            None => Ok(None),
        }
    }

    fn mint(&mut self, to: Owner, name: &str, amt: &str) -> Result<Option<()>, String> {
        let Some(tick) = tick_key(name) else { return Ok(None) };
        let Some(mut t) = self.token(&tick)? else { return Ok(None) };
        let Some(amt) = dec(amt).filter(|d| d.scale <= t.decimals).and_then(|d| d.units(t.decimals)).filter(|a| *a > 0 && *a <= t.limit) else { return Ok(None) };
        if t.minted >= t.supply {
            return Ok(None);
        }
        let amt = amt.min(t.supply - t.minted); // the last mint gets what's left
        let (total, moving) = self.balance(&to, &tick)?;
        self.set_balance(&to, &tick, total, (total.checked_add(amt).ok_or("impossible DRC-20 balance")?, moving))?;
        t.minted += amt;
        t.last_mint = self.height;
        self.put(key(b'T', &[&tick]), Some(t.bytes())).map(Some)
    }

    /// A new transfer Doginal: sets the amount aside until the Doginal is sent on.
    fn prepare(&mut self, num: u64, by: Owner, name: &str, amt: &str) -> Result<Option<u64>, String> {
        let Some(tick) = tick_key(name) else { return Ok(None) };
        let Some(t) = self.token(&tick)? else { return Ok(None) };
        let Some(amt) = dec(amt).filter(|d| d.scale <= t.decimals).and_then(|d| d.units(t.decimals)).filter(|a| *a > 0 && *a <= t.supply) else { return Ok(None) };
        let (total, moving) = self.balance(&by, &tick)?;
        if total - moving < amt {
            return Ok(None);
        }
        self.set_balance(&by, &tick, total, (total, moving + amt))?;
        let mut w = W(vec![]);
        w.n(amt).b(&tick).b(&by);
        self.put(key(b'X', &[&num.to_be_bytes()]), Some(w.0))?;
        self.put(key(b'Y', &[&by, &num.to_be_bytes()]), Some(vec![]))?;
        Ok(Some(num))
    }

    /// The first time a transfer Doginal moves, its amount moves with it. Sent to the miner by mistake, it goes back.
    fn send(&mut self, num: u64, to: Option<Owner>) -> Result<(), String> {
        let k = key(b'X', &[&num.to_be_bytes()]);
        let Some(v) = self.get(&k)? else { return Ok(()) };
        let Waiting { amount, tick, owner } = waiting_from(&v)?;
        let (total, moving) = self.balance(&owner, &tick)?;
        let less = |n: u128| n.checked_sub(amount).ok_or("damaged database: a DRC-20 balance is too small");
        self.set_balance(&owner, &tick, total, (less(total)?, less(moving)?))?;
        let to = to.unwrap_or(owner);
        let (total, moving) = self.balance(&to, &tick)?;
        self.set_balance(&to, &tick, total, (total.checked_add(amount).ok_or("impossible DRC-20 balance")?, moving))?;
        self.put(k, None)?;
        self.put(key(b'Y', &[&owner, &num.to_be_bytes()]), None)
    }
}

// ---------- Dunes ----------
const CLAIM: u128 = 1 << 48;
const RESERVED: u128 = 6402364363415443603228541259936211926;
pub const FIRST_DUNE: u32 = 5_084_000;
const SHRINK: u32 = 175_000; // every so many blocks, names may be one letter shorter

fn steps(n: u32) -> u128 {
    (0..n).fold(0, |s, _| s * 26 + 26)
}

/// The shortest name (as a number) that may be made at a block.
fn minimum(height: u32) -> u128 {
    minimum_at(height, SHRINK)
}

fn minimum_at(height: u32, pace: u32) -> u128 {
    let at = height.saturating_add(1);
    if at < FIRST_DUNE {
        return steps(12);
    }
    if at >= FIRST_DUNE + pace * 12 {
        return 0;
    }
    let p = at - FIRST_DUNE;
    let len = 12 - p / pace;
    let (hi, lo) = (steps(len), steps(len - 1));
    hi - (hi - lo) * (p % pace) as u128 / pace as u128
}

pub fn dune_name(mut n: u128) -> String {
    let mut s = vec![];
    // One more than the largest number doesn't fit, so the first letter is worked out before adding.
    loop {
        s.push(b'A' + (n % 26) as u8);
        n /= 26;
        if n == 0 {
            break;
        }
        n -= 1;
    }
    s.reverse();
    String::from_utf8(s).unwrap()
}

pub fn dune_number(s: &str) -> Option<u128> {
    let mut x = 0u128;
    for (i, c) in s.bytes().enumerate() {
        if i > 0 {
            x = x.checked_add(1)?;
        }
        x = x.checked_mul(26)?.checked_add(c.checked_sub(b'A').filter(|c| *c < 26)? as u128)?;
    }
    (!s.is_empty()).then_some(x)
}

pub fn spaced(name: &str, spacers: u32) -> String {
    let n = name.len();
    name.chars().enumerate().flat_map(|(i, c)| [Some(c), (i + 1 < n && i < 32 && spacers >> i & 1 == 1).then_some('•')]).flatten().collect()
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Terms {
    pub cap: Option<u128>,
    pub limit: Option<u128>,
    pub height: (Option<u64>, Option<u64>),
    pub offset: (Option<u64>, Option<u64>),
}

#[derive(Clone, Debug, Default, PartialEq)]
struct Etch {
    dune: Option<u128>,
    places: Option<u8>,
    spacers: Option<u32>,
    symbol: Option<char>,
    terms: Option<Terms>,
    turbo: bool,
}

#[derive(Clone, Debug, Default, PartialEq)]
struct Stone {
    /// Broken in a way that burns the Dunes it was moving.
    broken: bool,
    pointer: Option<u32>,
    /// (dune id or 0 for the one being made, amount, output)
    edicts: Vec<(u128, u128, u128)>,
    etch: Option<Etch>,
}

fn varints(mut b: &[u8]) -> Vec<u128> {
    let mut out = vec![];
    while !b.is_empty() {
        let mut n = 0u128;
        loop {
            let Some((c, rest)) = b.split_first() else { break };
            b = rest;
            n = n.saturating_mul(128);
            if *c < 128 {
                n = n.saturating_add(*c as u128);
                break;
            }
            n = n.saturating_add(*c as u128 - 127);
        }
        out.push(n);
    }
    out
}

/// The message after OP_RETURN "D", or None. A script that's cut off in the wrong place hides the message, as in the reference.
fn payload(raw: &[u8], t: &Tx) -> Option<Vec<u8>> {
    if !t.outs.iter().any(|o| raw[o.script.0..o.script.1].first() == Some(&0x6a)) {
        return None;
    }
    for o in &t.outs {
        let mut p = pushes_std(&raw[o.script.0..o.script.1]);
        match p.next() {
            Some(Std::Bad) => return None,
            Some(Std::Op(0x6a)) => {}
            _ => continue,
        }
        match p.next() {
            Some(Std::Bad) => return None,
            Some(Std::Push(b"D")) => {}
            _ => continue,
        }
        let mut out = vec![];
        for x in p {
            match x {
                Std::Bad => return None,
                Std::Push(d) => out.extend(d),
                Std::Op(_) => {}
            }
        }
        return Some(out);
    }
    None
}

fn stone(raw: &[u8], t: &Tx) -> Option<Stone> {
    let v = varints(&payload(raw, t)?);
    let mut f: BTreeMap<u128, u128> = BTreeMap::new();
    let mut s = Stone::default();
    let mut i = 0;
    while i < v.len() {
        if v[i] == 0 {
            let mut id = 0u128;
            for c in v[i + 1..].chunks_exact(3) {
                id = id.saturating_add(c[0]);
                if id >> 16 > u64::MAX as u128 || id >> 16 == 0 && id > 0 || c[2] > t.outs.len() as u128 {
                    s.broken = true;
                } else {
                    s.edicts.push((id, c[1], c[2]));
                }
            }
            break;
        }
        let Some(x) = v.get(i + 1) else { break };
        f.entry(v[i]).or_insert(*x); // the first of a repeated tag counts
        i += 2;
    }
    let mut take = |tag: u128| f.remove(&tag);
    s.pointer = take(12).and_then(|p| p.try_into().ok());
    let places = take(1).and_then(|p| u8::try_from(p).ok()).filter(|p| *p <= 38);
    let limit = take(6).map(|l| l.min(u64::MAX as u128));
    let dune = take(4);
    let cap = take(20);
    let premine = take(22).unwrap_or(0);
    if premine > 0 {
        s.edicts.push((0, premine, 1));
    }
    let spacers = take(3).and_then(|x| u32::try_from(x).ok()).filter(|x| *x <= 0x07ff_ffff);
    let symbol = take(5).and_then(|x| u32::try_from(x).ok()).and_then(char::from_u32);
    let mut n64 = |tag| take(tag).and_then(|x| u64::try_from(x).ok());
    let height = (n64(14), n64(18));
    let offset = (n64(16), n64(8));
    let flags = take(2).unwrap_or(0);
    if flags & 1 != 0 {
        s.etch = Some(Etch { dune, places, spacers, symbol, terms: (flags & 2 != 0).then_some(Terms { cap, limit, height, offset }), turbo: flags & 4 != 0 });
    }
    let too_many = cap.unwrap_or(0).checked_mul(limit.unwrap_or(0)).and_then(|x| x.checked_add(premine)).is_none();
    s.broken |= too_many || flags & !7 != 0 || f.keys().any(|t| t % 2 == 0);
    Some(s)
}

#[derive(Clone, Debug, PartialEq)]
pub struct Dune {
    pub etching: Hash,
    pub block: u32,
    pub number: u64,
    pub dune: u128,
    pub spacers: u32,
    pub places: u8,
    pub symbol: Option<char>,
    pub premine: u128,
    pub supply: u128,
    pub burned: u128,
    pub mints: u128,
    pub time: u32,
    pub turbo: bool,
    pub terms: Option<Terms>,
}

impl Dune {
    fn bytes(&self) -> Vec<u8> {
        let mut w = W(self.etching.to_vec());
        w.n(self.block as u128).n(self.number as u128).n(self.dune).n(self.spacers as u128).n(self.places as u128).o(self.symbol.map(|c| c as u128));
        w.n(self.premine).n(self.supply).n(self.burned).n(self.mints).n(self.time as u128).n(self.turbo as u128).n(self.terms.is_some() as u128);
        if let Some(t) = self.terms {
            w.o(t.cap).o(t.limit);
            for x in [t.height.0, t.height.1, t.offset.0, t.offset.1] {
                w.o(x.map(|x| x as u128));
            }
        }
        w.0
    }
    pub fn from(b: &[u8]) -> Result<Dune, String> {
        let etching = b.get(..32).ok_or("damaged token record")?.try_into().unwrap();
        let mut r = Rd(&b[32..]);
        let mut d = Dune {
            etching, block: r.n()? as u32, number: r.n()? as u64, dune: r.n()?, spacers: r.n()? as u32, places: r.n()? as u8, symbol: r.o()?.and_then(|c| char::from_u32(c as u32)),
            premine: r.n()?, supply: r.n()?, burned: r.n()?, mints: r.n()?, time: r.n()? as u32, turbo: r.n()? == 1, terms: None,
        };
        if r.n()? == 1 {
            let (cap, limit) = (r.o()?, r.o()?);
            let mut x = || Ok::<_, String>(r.o()?.map(|x| x as u64));
            d.terms = Some(Terms { cap, limit, height: (x()?, x()?), offset: (x()?, x()?) });
        }
        Ok(d)
    }
    pub fn name(&self) -> String {
        spaced(&dune_name(self.dune), self.spacers)
    }
    /// How much one mint gives at a block, or None when minting isn't open.
    pub fn mintable(&self, height: u64) -> Option<u128> {
        let t = self.terms?;
        let rel = |o: Option<u64>| o.map(|o| (self.block as u64).saturating_add(o));
        let start = rel(t.offset.0).into_iter().chain(t.height.0).max();
        let end = rel(t.offset.1).into_iter().chain(t.height.1).min();
        let open = start.is_none_or(|s| height >= s) && end.is_none_or(|e| height < e) && self.mints < t.cap.unwrap_or(u128::MAX);
        open.then(|| t.limit.unwrap_or(0))
    }
}

pub fn coin_from(b: &[u8]) -> Result<(Owner, Vec<(u128, u128)>), String> {
    let mut r = Rd(b);
    let o = r.b()?.try_into().map_err(|_| "damaged token record")?;
    let mut v = vec![];
    while !r.0.is_empty() {
        v.push((r.n()?, r.n()?));
    }
    Ok((o, v))
}

impl Ledger<'_> {
    pub fn dune(&self, id: u128) -> Result<Option<Dune>, String> {
        self.get(&key(b'D', &[&id.to_be_bytes()]))?.map(|b| Dune::from(&b)).transpose()
    }
    fn set_dune(&mut self, id: u128, d: &Dune) -> Result<(), String> {
        self.put(key(b'D', &[&id.to_be_bytes()]), Some(d.bytes()))
    }

    /// Follows Dunes through one transaction. `holds(txid, vout)` is a quick "certainly not" for coins without any.
    /// Returns the coins that now hold Dunes.
    pub fn dunes(&mut self, b: &Block, index: usize, holds: &dyn Fn(&Hash, u32) -> bool) -> Result<Vec<u32>, String> {
        let t = &b.txs[index];
        let script = |v: usize| &b.raw[t.outs[v].script.0..t.outs[v].script.1];
        let is_return = |v: usize| script(v).first() == Some(&0x6a);
        let mut loose: BTreeMap<u128, u128> = BTreeMap::new();
        for x in t.ins.iter().filter(|x| holds(&x.prev, x.vout)) {
            let k = coin_key(&x.prev, x.vout);
            if let Some(v) = self.get(&k)? {
                let (o, held) = coin_from(&v)?;
                for (id, n) in held {
                    let e = loose.entry(id).or_default();
                    *e = e.wrapping_add(n);
                }
                self.put(k, None)?;
                self.put(key(b'A', &[&o, &x.prev, &x.vout.to_be_bytes()]), None)?;
            }
        }
        let stone = stone(&b.raw, t);
        if stone.is_none() && loose.is_empty() {
            return Ok(vec![]);
        }
        let s = stone.unwrap_or_default();
        let mut given: Vec<BTreeMap<u128, u128>> = vec![BTreeMap::new(); t.outs.len()];
        let mut fresh = match s.etch {
            Some(e) => self.etch(b, index, &e, s.broken)?,
            None => None,
        };
        if !s.broken {
            let mut pots: BTreeMap<u128, (u128, u128)> = BTreeMap::new(); // dune id → (one mint, what's left of it)
            for (id, ..) in &s.edicts {
                if id & CLAIM != 0 {
                    let id = id ^ CLAIM;
                    if let Some(n) = self.dune(id)?.and_then(|d| d.mintable(self.height as u64)) {
                        pots.insert(id, (n, n));
                    }
                }
            }
            for (id, amount, out) in s.edicts {
                let Some(out) = usize::try_from(out).ok().filter(|o| *o < t.outs.len()) else { continue };
                let (left, id) = if id == 0 {
                    let Some((id, left, premine)) = fresh.as_mut().map(|(i, l, d)| (i, l, &mut d.premine)) else { continue };
                    *premine = premine.wrapping_add(amount);
                    (left, *id)
                } else if id & CLAIM != 0 {
                    let Some((_, left)) = pots.get_mut(&(id ^ CLAIM)) else { continue };
                    (left, id ^ CLAIM)
                } else {
                    let Some(left) = loose.get_mut(&id) else { continue };
                    (left, id)
                };
                let n = if amount == 0 { *left } else { amount.min(*left) };
                if n > 0 {
                    *left -= n;
                    let e = given[out].entry(id).or_default();
                    *e = e.wrapping_add(n);
                }
            }
            for (id, (all, left)) in pots {
                if all > left {
                    let mut d = self.dune(id)?.ok_or("damaged database: missing Dune")?;
                    d.supply = d.supply.wrapping_add(all - left);
                    d.mints += 1;
                    self.set_dune(id, &d)?;
                }
            }
        }
        if let Some((id, left, mut d)) = fresh {
            d.supply = u128::MAX.wrapping_sub(left).wrapping_sub(d.premine);
            self.set_dune(id, &d)?;
        }
        let mut burned: BTreeMap<u128, u128> = BTreeMap::new();
        let mut burn = |id: u128, n: u128| { let e = burned.entry(id).or_default(); *e = e.wrapping_add(n) };
        let rest = if s.broken { None } else {
            s.pointer.map(|p| p as usize).filter(|p| *p < given.len()).or_else(|| (0..t.outs.len()).find(|v| !is_return(*v)))
        };
        for (id, n) in loose.into_iter().filter(|(_, n)| *n > 0) {
            match rest {
                Some(v) => { let e = given[v].entry(id).or_default(); *e = e.wrapping_add(n) }
                None => burn(id, n),
            }
        }
        let mut coins = vec![];
        for (v, g) in given.into_iter().enumerate().filter(|(_, g)| !g.is_empty()) {
            if is_return(v) {
                g.into_iter().for_each(|(id, n)| burn(id, n));
                continue;
            }
            let o = owner(script(v));
            let mut w = W(vec![]);
            w.b(&o);
            g.into_iter().for_each(|(id, n)| { w.n(id).n(n); });
            self.put(coin_key(&t.txid, v as u32), Some(w.0))?;
            self.put(key(b'A', &[&o, &t.txid, &(v as u32).to_be_bytes()]), Some(vec![]))?;
            coins.push(v as u32);
        }
        for (id, n) in burned {
            let mut d = self.dune(id)?.ok_or("damaged database: missing Dune")?;
            d.burned = d.burned.wrapping_add(n);
            self.set_dune(id, &d)?;
        }
        Ok(coins)
    }

    /// Makes a new Dune if its name is allowed and free. Returns (id, not yet given out, record).
    fn etch(&mut self, b: &Block, index: usize, e: &Etch, broken: bool) -> Result<Option<(u128, u128, Dune)>, String> {
        let (mut count, mut reserved) = self.counters()?;
        let dune = match e.dune {
            Some(d) if d < minimum(self.height) || d >= RESERVED || self.get(&key(b'N', &[&d.to_be_bytes()]))?.is_some() => return Ok(None),
            Some(d) => d,
            None => {
                reserved += 1;
                RESERVED + reserved - 1
            }
        };
        let made = u16::try_from(index).is_ok();
        count += made as u128;
        let mut w = W(vec![]);
        w.n(count).n(reserved);
        self.put(vec![b'S'], Some(w.0))?;
        if !made {
            return Ok(None);
        }
        let id = (self.height as u128) << 16 | index as u128;
        self.put(key(b'N', &[&dune.to_be_bytes()]), Some(id.to_be_bytes().to_vec()))?;
        let d = Dune {
            etching: b.txs[index].txid, block: self.height, number: count as u64 - 1, dune, spacers: e.spacers.unwrap_or(0), places: e.places.unwrap_or(0), symbol: e.symbol,
            premine: 0, supply: 0, burned: 0, mints: 0, time: b.time, turbo: e.turbo, terms: e.terms.filter(|_| !broken),
        };
        Ok(Some((id, u128::MAX, d)))
    }

    fn counters(&self) -> Result<(u128, u128), String> {
        match self.get(b"S")? {
            Some(b) => { let mut r = Rd(&b); Ok((r.n()?, r.n()?)) }
            None => Ok((0, 0)),
        }
    }
}

/// An amount with its decimal point, without trailing zeros.
pub fn shown(n: u128, places: u32) -> String {
    if places == 0 {
        return n.to_string();
    }
    let s = format!("{n:0>w$}", w = places as usize + 1);
    let (a, b) = s.split_at(s.len() - places as usize);
    let b = b.trim_end_matches('0');
    if b.is_empty() { a.into() } else { format!("{a}.{b}") }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dune_names_and_minimums_match_the_references_own_table() {
        // That table was written for Bitcoin's pace, ten times faster in blocks. Same formula, different pace.
        const PACE: u32 = 17_500;
        const END: u32 = FIRST_DUNE + PACE * 12;
        let at = |k: u32| FIRST_DUNE + PACE * k;
        for (h, want) in [(0, "AAAAAAAAAAAAA"), (FIRST_DUNE / 2, "AAAAAAAAAAAAA"), (FIRST_DUNE, "ZZYZXBRKWXVA"), (FIRST_DUNE + 1, "ZZXZUDIVTVQA"), (END - 1, "A"), (END, "A"), (u32::MAX, "A"),
            (at(0) - 1, "AAAAAAAAAAAAA"), (at(1) - 1, "AAAAAAAAAAAA"), (at(1), "ZZYZXBRKWXV"), (at(1) + 1, "ZZXZUDIVTVQ"), (at(2), "ZZYZXBRKWY"), (at(3), "ZZYZXBRKX"), (at(4), "ZZYZXBRL"),
            (at(5), "ZZYZXBS"), (at(6), "ZZYZXC"), (at(7), "ZZYZY"), (at(8) - 1, "AAAAA"), (at(8), "ZZZA"), (at(8) + 1, "ZZYA"), (at(9), "ZZZ"), (at(10) - 2, "AAC"), (at(10), "AAA"), (at(11) - 2, "AB")] {
            assert_eq!(dune_name(minimum_at(h, PACE)), want, "{h}");
            assert_eq!(dune_number(want), Some(minimum_at(h, PACE)));
        }
        // Dogecoin: 12 letters for the first 175,000 blocks, then one fewer each time.
        for (h, want) in [(FIRST_DUNE - 2, 13), (FIRST_DUNE, 12), (FIRST_DUNE + SHRINK - 2, 12), (FIRST_DUNE + SHRINK, 11), (6_510_568, 4), (FIRST_DUNE + SHRINK * 12, 1)] {
            assert_eq!(dune_name(minimum(h)).len(), want, "{h}");
        }
        assert_eq!(dune_name(u128::MAX), "BCGDENLQRQWDSLRUGSNLBTMFIJAV");
        assert_eq!(dune_number("BCGDENLQRQWDSLRUGSNLBTMFIJAV"), Some(u128::MAX));
        assert_eq!(dune_number("BCGDENLQRQWDSLRUGSNLBTMFIJAW"), None);
        assert_eq!(dune_name(RESERVED), "A".repeat(27));
        assert_eq!(spaced("ABCD", 0b101), "A•BC•D");
        assert_eq!(spaced("ABCD", 0b1000), "ABCD");
    }

    #[test]
    fn written_numbers() {
        let u = |s: &str, d: u32| dec(s).and_then(|x| x.units(d));
        assert_eq!(u("1000", 0), Some(1000));
        assert_eq!(u("1_000", 0), Some(1000));
        assert_eq!(u("0.5", 1), Some(5));
        assert_eq!(u("1.0", 0), Some(1));
        assert_eq!(u("1.5", 0), None);
        for bad in ["", ".5", "5.", "1e3", "-1", "+1", "1.2.3", "_1", "0x1", " 1", "1 ", "1.0000000000000000001", "١"] {
            assert!(dec(bad).is_none(), "{bad}");
        }
        assert!(dec("18446744073709551615").unwrap().sane() && !dec("18446744073709551616").unwrap().sane());
        assert!(dec("18446744073709551615.000").unwrap().sane() && !dec("18446744073709551615.001").unwrap().sane());
        assert!(!dec(&"9".repeat(60)).unwrap().sane() && !dec("0.0").unwrap().sane());
        assert_eq!(shown(1500, 3), "1.5");
        assert_eq!(shown(5, 18), "0.000000000000000005");
    }

    #[test]
    fn numbers_in_dune_messages() {
        assert_eq!(varints(&[0, 127, 128, 0, 128, 127]), [0, 127, 128, 255]);
        assert_eq!(varints(&[128]), [1]); // cut off
        assert_eq!(varints(&[0xff; 40]), [u128::MAX]);
    }
}
