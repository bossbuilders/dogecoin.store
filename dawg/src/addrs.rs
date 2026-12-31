//! Address index (optional, `--addresses yes`): every address's unspent coins, and its history.
//!
//! It reads the chain from block 0 in its own database (`addresses.sqlite`), apart from the Doginal index, so turning it
//! on or off never touches the Doginals already read. It is what lets a wallet ask its own trusted node for a balance
//! instead of a third party.
//!
//! * Addresses: ordinary (D…), script (9…/A…), and old pay-to-public-key coins, shown under the key's ordinary address.
//!   Other outputs (bare multisig, OP_RETURN, unusual scripts) have no address and aren't kept.
//! * History is one line per transaction and address: what that address gained or lost in it. It can start at a later
//!   block (`--address-history-from`) to save room; unspent coins are always complete.
//! * Coins made since the last save are kept in memory, so most coins that are spent soon after never touch the disk.
//! * The newest blocks can be taken back if the network replaces them, like the Doginal index.
use crate::chain::{base58check, sha256, Block, Hash};
use crate::db::{Db, V};
use crate::index::UNDO;
use std::collections::{HashMap, HashSet};

pub type Addr = [u8; 21]; // version byte + 20-byte hash
pub type Key = [u8; 36]; // txid + output number (big-endian)

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Out {
    pub addr: Addr,
    pub value: u64,
    pub height: u32,
}

pub fn key(txid: &Hash, vout: u32) -> Key {
    let mut k = [0; 36];
    k[..32].copy_from_slice(txid);
    k[32..].copy_from_slice(&vout.to_be_bytes());
    k
}

/// The address an output pays, as version + hash: ordinary, script, or the key of an old pay-to-public-key coin.
pub fn addr_of(script: &[u8]) -> Option<Addr> {
    let mut a = [0u8; 21];
    match script {
        [0x76, 0xa9, 20, h @ .., 0x88, 0xac] if h.len() == 20 => {
            a[0] = 30;
            a[1..].copy_from_slice(h);
        }
        [0xa9, 20, h @ .., 0x87] if h.len() == 20 => {
            a[0] = 22;
            a[1..].copy_from_slice(h);
        }
        [33, k @ .., 0xac] if k.len() == 33 && (k[0] == 2 || k[0] == 3) => {
            a[0] = 30;
            a[1..].copy_from_slice(&hash160(k));
        }
        [65, k @ .., 0xac] if k.len() == 65 && k[0] == 4 => {
            a[0] = 30;
            a[1..].copy_from_slice(&hash160(k));
        }
        _ => return None,
    }
    Some(a)
}

#[allow(dead_code)]
pub fn addr_text(a: &Addr) -> String {
    base58check(a[0], &a[1..])
}

pub fn addr_parse(s: &str) -> Option<Addr> {
    let (v, h) = crate::chain::unbase58check(s)?;
    if (v != 30 && v != 22) || h.len() != 20 {
        return None;
    }
    let mut a = [0; 21];
    a[0] = v;
    a[1..].copy_from_slice(&h);
    Some(a)
}

const SCHEMA: i64 = 1;

pub struct Addrs {
    pub db: Db,
    pub height: Option<u32>,
    pub hash: Hash,
    hist_from: u32,
    first: u32,
    added: HashMap<Key, Out>,        // made since the last save and not spent yet
    spent: Vec<(Key, Addr)>,         // saved coins spent since the last save
    spent_now: HashSet<Key>,         // the same, to look up quickly
    hist: Vec<(Addr, u32, Hash, i64)>,
    blocks: Vec<(u32, Hash, u32)>,
    undo: Vec<(u32, Vec<u8>)>,
}

impl Addrs {
    pub fn open(path: &str, hist_from: u32, first: u32) -> Result<Addrs, String> {
        let db = Db::open(path, true)?;
        db.exec("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-300000; PRAGMA wal_autocheckpoint=20000;
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS blocks(height INTEGER PRIMARY KEY, hash BLOB NOT NULL, time INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS utxo(k BLOB PRIMARY KEY, addr BLOB NOT NULL, value INTEGER NOT NULL, height INTEGER NOT NULL) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS utxo_addr ON utxo(addr);
            CREATE TABLE IF NOT EXISTS hist(addr BLOB NOT NULL, height INTEGER NOT NULL, txid BLOB NOT NULL, delta INTEGER NOT NULL, PRIMARY KEY(addr, height, txid)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS undo(height INTEGER PRIMARY KEY, notes BLOB NOT NULL);")?;
        db.exec(&format!("INSERT OR IGNORE INTO meta VALUES('schema',{SCHEMA}),('history_from',{hist_from}),('first_height',{first})"))?;
        if db.int("SELECT v FROM meta WHERE k='schema'", &[])? != Some(SCHEMA) {
            return Err("this address database was made by a different ÐAWG version. Delete addresses.sqlite to start it again".into());
        }
        if db.int("SELECT v FROM meta WHERE k='history_from'", &[])? != Some(hist_from as i64) {
            return Err("this address database keeps history from a different block. Delete addresses.sqlite to start it again".into());
        }
        if db.int("SELECT v FROM meta WHERE k='first_height'", &[])? != Some(first as i64) {
            return Err("this address database starts at a different block".into());
        }
        let mut a = Addrs { db, height: None, hash: [0; 32], hist_from, first, added: HashMap::new(), spent: vec![], spent_now: HashSet::new(), hist: vec![], blocks: vec![], undo: vec![] };
        a.load_tip()?;
        Ok(a)
    }

    fn load_tip(&mut self) -> Result<(), String> {
        let mut t = None;
        self.db.each("SELECT height, hash FROM blocks ORDER BY height DESC LIMIT 1", &[], |s| {
            t = Some((s.i(0) as u32, s.b(1).try_into().map_err(|_| "damaged address database")?));
            Ok(())
        })?;
        (self.height, self.hash) = t.map_or((None, [0; 32]), |(h, x)| (Some(h), x));
        Ok(())
    }

    pub fn next_height(&self) -> u32 {
        self.height.map_or(self.first, |h| h + 1)
    }

    pub fn pending(&self) -> usize {
        self.added.len() + self.spent.len() + self.hist.len()
    }

    fn saved(&self, k: &Key) -> Result<Option<Out>, String> {
        let mut o = None;
        self.db.each("SELECT addr, value, height FROM utxo WHERE k=?", &[V::B(k)], |s| {
            o = Some(Out { addr: s.b(0).try_into().map_err(|_| "damaged address database")?, value: s.i(1) as u64, height: s.i(2) as u32 });
            Ok(())
        })?;
        Ok(o)
    }

    pub fn apply(&mut self, b: &Block, height: u32, keep_undo: bool) -> Result<(), String> {
        if height != self.next_height() || self.height.is_some() && b.prev != self.hash {
            return Err("blocks out of order".into());
        }
        let mut made: Vec<Key> = vec![];
        let mut gone: Vec<(Key, Out)> = vec![];
        for t in &b.txs {
            let mut delta: Vec<(Addr, i64)> = vec![];
            let mut add = |a: Addr, d: i64| match delta.iter_mut().find(|(x, _)| *x == a) {
                Some(e) => e.1 += d,
                None => delta.push((a, d)),
            };
            if !t.is_coinbase() {
                for x in &t.ins {
                    let k = key(&x.prev, x.vout);
                    if let Some(o) = self.added.remove(&k) {
                        add(o.addr, -(o.value as i64));
                        if o.height != height {
                            gone.push((k, o)); // made in an earlier block that wasn't saved yet
                        }
                    } else if !self.spent_now.contains(&k) {
                        if let Some(o) = self.saved(&k)? {
                            add(o.addr, -(o.value as i64));
                            self.spent.push((k, o.addr));
                            self.spent_now.insert(k);
                            gone.push((k, o));
                        }
                    }
                }
            }
            for (n, o) in t.outs.iter().enumerate() {
                if let Some(a) = addr_of(&b.raw[o.script.0..o.script.1]) {
                    let k = key(&t.txid, n as u32);
                    self.added.insert(k, Out { addr: a, value: o.value, height });
                    made.push(k);
                    add(a, o.value as i64);
                }
            }
            if height >= self.hist_from {
                for (a, d) in delta {
                    self.hist.push((a, height, t.txid, d));
                }
            }
        }
        if keep_undo {
            let mut n = Vec::with_capacity(8 + made.len() * 36 + gone.len() * 69);
            n.extend((made.len() as u32).to_le_bytes());
            for k in &made {
                n.extend(k);
            }
            for (k, o) in &gone {
                n.extend(k);
                n.extend(o.addr);
                n.extend(o.value.to_le_bytes());
                n.extend(o.height.to_le_bytes());
            }
            self.undo.push((height, n));
        }
        self.blocks.push((height, b.hash, b.time));
        (self.height, self.hash) = (Some(height), b.hash);
        Ok(())
    }

    pub fn flush(&mut self) -> Result<(), String> {
        if self.blocks.is_empty() {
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
        self.added.clear();
        self.spent.clear();
        self.spent_now.clear();
        self.hist.clear();
        self.blocks.clear();
        self.undo.clear();
        Ok(())
    }

    fn write(&mut self) -> Result<(), String> {
        let db = &self.db;
        // sorted, so the disk is written in order
        self.spent.sort_unstable();
        let mut s = db.prep("DELETE FROM utxo WHERE k=?")?;
        for (k, _) in &self.spent {
            s.run(&[V::B(k)])?;
        }
        let mut add: Vec<(&Key, &Out)> = self.added.iter().collect();
        add.sort_unstable_by_key(|(k, _)| **k);
        // REPLACE: in the chain's first years a coinbase could repeat an earlier transaction id; the newer coin wins
        let mut s = db.prep("INSERT OR REPLACE INTO utxo VALUES(?,?,?,?)")?;
        for (k, o) in add {
            s.run(&[V::B(k), V::B(&o.addr), V::I(o.value as i64), V::I(o.height as i64)])?;
        }
        let mut s = db.prep("INSERT OR REPLACE INTO hist VALUES(?,?,?,?)")?;
        for (a, h, t, d) in &self.hist {
            s.run(&[V::B(a), V::I(*h as i64), V::B(t), V::I(*d)])?;
        }
        let mut s = db.prep("INSERT INTO blocks VALUES(?,?,?)")?;
        for (h, x, t) in &self.blocks {
            s.run(&[V::I(*h as i64), V::B(x), V::I(*t as i64)])?;
        }
        let mut s = db.prep("INSERT OR REPLACE INTO undo VALUES(?,?)")?;
        for (h, n) in &self.undo {
            s.run(&[V::I(*h as i64), V::B(n)])?;
        }
        let h = self.height.unwrap_or(0) as i64;
        db.prep("DELETE FROM undo WHERE height<=?")?.run(&[V::I(h - UNDO as i64)])?;
        Ok(())
    }

    /// Takes back the newest block, because the network replaced it.
    pub fn undo_block(&mut self) -> Result<(), String> {
        self.flush()?;
        let h = self.height.ok_or("nothing to undo")?;
        let mut notes = None;
        self.db.each("SELECT notes FROM undo WHERE height=?", &[V::I(h as i64)], |s| { notes = Some(s.b(0)); Ok(()) })?;
        let n = notes.ok_or("the network replaced more blocks than the address index can undo; delete addresses.sqlite to read again")?;
        let count = u32::from_le_bytes(n.get(..4).ok_or("damaged undo notes")?.try_into().unwrap()) as usize;
        let made_end = 4 + count * 36;
        if n.len() < made_end || (n.len() - made_end) % 69 != 0 {
            return Err("damaged undo notes".into());
        }
        self.db.exec("BEGIN IMMEDIATE")?;
        let r = (|| {
            let mut del = self.db.prep("DELETE FROM utxo WHERE k=?")?;
            for k in n[4..made_end].chunks_exact(36) {
                del.run(&[V::B(k)])?;
            }
            let mut put = self.db.prep("INSERT OR REPLACE INTO utxo VALUES(?,?,?,?)")?;
            for e in n[made_end..].chunks_exact(69) {
                let value = u64::from_le_bytes(e[57..65].try_into().unwrap());
                let height = u32::from_le_bytes(e[65..69].try_into().unwrap());
                put.run(&[V::B(&e[..36]), V::B(&e[36..57]), V::I(value as i64), V::I(height as i64)])?;
            }
            self.db.prep("DELETE FROM hist WHERE height=?")?.run(&[V::I(h as i64)])?;
            self.db.prep("DELETE FROM blocks WHERE height=?")?.run(&[V::I(h as i64)])?;
            self.db.prep("DELETE FROM undo WHERE height=?")?.run(&[V::I(h as i64)])
        })();
        match r {
            Ok(()) => self.db.exec("COMMIT")?,
            Err(e) => {
                let _ = self.db.exec("ROLLBACK");
                return Err(e);
            }
        }
        self.load_tip()
    }
}

// ---------- RIPEMD-160 (for pay-to-public-key coins), from the specification ----------
pub fn hash160(data: &[u8]) -> [u8; 20] {
    ripemd160(&sha256(data))
}

fn ripemd160(msg: &[u8]) -> [u8; 20] {
    const RL: [usize; 80] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 7, 4, 13, 1, 10, 6, 15, 3, 12, 0, 9, 5, 2, 14, 11, 8, 3, 10, 14, 4, 9, 15, 8, 1, 2, 7, 0, 6, 13, 11, 5, 12, 1, 9, 11, 10, 0, 8, 12, 4, 13, 3, 7, 15, 14, 5, 6, 2, 4, 0, 5, 9, 7, 12, 2, 10, 14, 1, 3, 8, 11, 6, 15, 13];
    const RR: [usize; 80] = [5, 14, 7, 0, 9, 2, 11, 4, 13, 6, 15, 8, 1, 10, 3, 12, 6, 11, 3, 7, 0, 13, 5, 10, 14, 15, 8, 12, 4, 9, 1, 2, 15, 5, 1, 3, 7, 14, 6, 9, 11, 8, 12, 2, 10, 0, 4, 13, 8, 6, 4, 1, 3, 11, 15, 0, 5, 12, 2, 13, 9, 7, 10, 14, 12, 15, 10, 4, 1, 5, 8, 7, 6, 2, 13, 14, 0, 3, 9, 11];
    const SL: [u32; 80] = [11, 14, 15, 12, 5, 8, 7, 9, 11, 13, 14, 15, 6, 7, 9, 8, 7, 6, 8, 13, 11, 9, 7, 15, 7, 12, 15, 9, 11, 7, 13, 12, 11, 13, 6, 7, 14, 9, 13, 15, 14, 8, 13, 6, 5, 12, 7, 5, 11, 12, 14, 15, 14, 15, 9, 8, 9, 14, 5, 6, 8, 6, 5, 12, 9, 15, 5, 11, 6, 8, 13, 12, 5, 12, 13, 14, 11, 8, 5, 6];
    const SR: [u32; 80] = [8, 9, 9, 11, 13, 15, 15, 5, 7, 7, 8, 11, 14, 14, 12, 6, 9, 13, 15, 7, 12, 8, 9, 11, 7, 7, 12, 7, 6, 15, 13, 11, 9, 7, 15, 11, 8, 6, 6, 14, 12, 13, 5, 14, 13, 13, 7, 5, 15, 5, 8, 11, 14, 14, 6, 14, 6, 9, 12, 9, 12, 5, 15, 8, 8, 5, 12, 9, 12, 5, 14, 6, 8, 13, 6, 5, 15, 13, 11, 11];
    const KL: [u32; 5] = [0, 0x5a827999, 0x6ed9eba1, 0x8f1bbcdc, 0xa953fd4e];
    const KR: [u32; 5] = [0x50a28be6, 0x5c4dd124, 0x6d703ef3, 0x7a6d76e9, 0];
    fn f(j: usize, x: u32, y: u32, z: u32) -> u32 {
        match j / 16 {
            0 => x ^ y ^ z,
            1 => (x & y) | (!x & z),
            2 => (x | !y) ^ z,
            3 => (x & z) | (y & !z),
            _ => x ^ (y | !z),
        }
    }
    let mut h: [u32; 5] = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0];
    let mut m = msg.to_vec();
    let bits = (msg.len() as u64).wrapping_mul(8);
    m.push(0x80);
    while m.len() % 64 != 56 {
        m.push(0);
    }
    m.extend(bits.to_le_bytes());
    for block in m.chunks_exact(64) {
        let x: Vec<u32> = block.chunks_exact(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())).collect();
        let (mut al, mut bl, mut cl, mut dl, mut el) = (h[0], h[1], h[2], h[3], h[4]);
        let (mut ar, mut br, mut cr, mut dr, mut er) = (h[0], h[1], h[2], h[3], h[4]);
        for j in 0..80 {
            let t = al.wrapping_add(f(j, bl, cl, dl)).wrapping_add(x[RL[j]]).wrapping_add(KL[j / 16]).rotate_left(SL[j]).wrapping_add(el);
            (al, el, dl, cl, bl) = (el, dl, cl.rotate_left(10), bl, t);
            let t = ar.wrapping_add(f(79 - j, br, cr, dr)).wrapping_add(x[RR[j]]).wrapping_add(KR[j / 16]).rotate_left(SR[j]).wrapping_add(er);
            (ar, er, dr, cr, br) = (er, dr, cr.rotate_left(10), br, t);
        }
        let t = h[1].wrapping_add(cl).wrapping_add(dr);
        h[1] = h[2].wrapping_add(dl).wrapping_add(er);
        h[2] = h[3].wrapping_add(el).wrapping_add(ar);
        h[3] = h[4].wrapping_add(al).wrapping_add(br);
        h[4] = h[0].wrapping_add(bl).wrapping_add(cr);
        h[0] = t;
    }
    let mut out = [0; 20];
    for (i, w) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&w.to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ripemd_vectors() {
        let hx = |b: &[u8]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
        assert_eq!(hx(&ripemd160(b"")), "9c1185a5c5e9fc54612808977ee8f548b2258d31");
        assert_eq!(hx(&ripemd160(b"abc")), "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc");
        assert_eq!(hx(&ripemd160(&b"a".repeat(1_000_000))), "52783243c1697bdbe16d37f97f68f08325dc1528");
    }
    #[test]
    fn addresses_of_scripts() {
        let h = [7u8; 20];
        let p2pkh = [&[0x76, 0xa9, 20][..], &h, &[0x88, 0xac]].concat();
        assert_eq!(addr_of(&p2pkh).unwrap()[0], 30);
        let p2sh = [&[0xa9, 20][..], &h, &[0x87]].concat();
        assert_eq!(addr_of(&p2sh).unwrap()[0], 22);
        assert!(addr_of(&[0x6a, 1, 1]).is_none());
        let a = addr_of(&p2pkh).unwrap();
        assert_eq!(addr_parse(&addr_text(&a)), Some(a));
    }
}
