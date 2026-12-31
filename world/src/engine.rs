//! The ÐWorld Engine, phase 1: identities and registries.
//!
//! A pure function of (genesis rules, every Dogecoin block in order). Nothing here reads a clock, a file, the network or
//! a random number generator, and every collection is ordered, so the same blocks give the same state on any computer.
//!
//! Blocks come from an indexer (ÐAWG) as plain records: the inscriptions each block creates, with the outputs of the
//! transaction that carries them, and the inscriptions that move. See docs/protocol/DAWG-1.md.

use crate::hash::{hex, is_address, sha256, unhex};
use crate::json::{self, canon, obj, s, Value};
use crate::merkle;
use crate::secp;
use std::collections::BTreeMap;

/// The label every ÐAWG Protocol inscription carries.
pub const PROTOCOL: &str = "dawg";
pub const MAX_RECORD: usize = 30_000;
const LEVELS: [&str; 5] = ["world", "nation", "region", "city", "district"];

#[derive(Debug, Clone)]
pub struct Rules {
    pub world: String,
    pub issuer: String,
    pub fee_address: String,
    pub start_height: u64,
    pub day_blocks: u64,
    pub fees: BTreeMap<String, u64>,
    pub default_fee: u64,
    pub industries: BTreeMap<String, String>, // code -> name
    pub genesis: Value,
    pub genesis_hash: String,
}

impl Rules {
    pub fn from_json(text: &str) -> Result<Rules, String> {
        let g = json::parse(text)?;
        if g.str("p") != Some(PROTOCOL) || g.str("op") != Some("genesis") || g.int("v") != Some(1) {
            return Err("not a ÐAWG Protocol genesis record".into());
        }
        let addr = |k: &str| -> Result<String, String> {
            let a = g.str(k).ok_or(format!("genesis needs {k}"))?;
            if !is_address(a) {
                return Err(format!("{k} isn't a Dogecoin address (set it before starting the world)"));
            }
            Ok(a.to_string())
        };
        let mut fees = BTreeMap::new();
        let mut default_fee = None;
        if let Some(Value::Obj(m)) = g.get("fees") {
            for (k, v) in m {
                let f = v.as_int().filter(|f| *f >= 0).ok_or("fees must be whole koinu")? as u64;
                if k == "default" {
                    default_fee = Some(f);
                } else {
                    fees.insert(k.clone(), f);
                }
            }
        }
        let mut industries = BTreeMap::new();
        for i in g.arr("industries").ok_or("genesis needs industries")? {
            let (code, name) = (i.str("code").ok_or("industry code")?, i.str("name").ok_or("industry name")?);
            if industries.values().any(|n: &String| n == name) || industries.insert(code.to_string(), name.to_string()).is_some() {
                return Err(format!("industry {code} or {name} is listed twice"));
            }
        }
        let day_blocks = g.int("day_blocks").filter(|d| *d > 0).ok_or("day_blocks")? as u64;
        Ok(Rules {
            world: g.str("world").ok_or("genesis needs world")?.to_string(),
            issuer: addr("issuer")?,
            fee_address: addr("fee_address")?,
            start_height: g.int("start_height").filter(|h| *h >= 0).ok_or("start_height")? as u64,
            day_blocks,
            fees,
            default_fee: default_fee.ok_or("fees need a default")?,
            industries,
            genesis_hash: hex(&sha256(canon(&g).as_bytes())),
            genesis: g,
        })
    }
    pub fn fee(&self, action: &str) -> u64 {
        *self.fees.get(action).unwrap_or(&self.default_fee)
    }
}

#[derive(Debug, Clone)]
pub struct Executive {
    pub n: i64,
    pub card: String,
    pub collection: String,
    pub record: Value, // what the collection list says about it: traits, base stats, rarity, dna
    pub history: Vec<Value>,
    pub wallet: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Enterprise {
    pub n: i64,
    pub charter: String,
    pub industry: String,
    pub name: String,
    pub record: Value,
    pub registered: Option<u64>,
    pub history: Vec<Value>,
    pub wallet: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Citizen {
    pub address: String,
    pub name: String,
    pub since: u64,
}

#[derive(Debug, Clone)]
pub struct Place {
    pub level: String,
    pub id: String,
    pub name: String,
    pub parent: Option<String>,
    pub parcels: Vec<String>,
    pub since: u64,
}

/// One input block, as the indexer gives it.
#[derive(Debug, Clone)]
pub struct Block {
    pub height: u64,
    pub hash: String,
    pub time: i64,
    pub items: Vec<Item>,
}

#[derive(Debug, Clone)]
pub enum Item {
    /// A new inscription: id, content type, content, the address holding it, and the outputs of its transaction.
    Ins { id: String, ct: String, data: Vec<u8>, to: String, outs: Vec<(String, u64)> },
    /// An inscription moved to a new holder.
    Mv { id: String, to: String },
}

fn is_inscription_id(s: &str) -> bool {
    match s.split_once('i') {
        Some((t, n)) => t.len() == 64 && unhex(t).is_some() && !n.is_empty() && n.len() <= 6 && n.bytes().all(|c| c.is_ascii_digit()) && (n == "0" || !n.starts_with('0')),
        None => false,
    }
}

fn is_slug(s: &str) -> bool {
    !s.is_empty() && s.len() <= 40 && s.bytes().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
}

impl Block {
    pub fn from_json(line: &str) -> Result<Block, String> {
        let v = json::parse(line)?;
        let height = v.int("h").filter(|h| *h >= 0).ok_or("block needs h")? as u64;
        let hash = v.str("hash").filter(|h| h.len() == 64 && unhex(h).is_some()).ok_or("block needs hash")?.to_string();
        let time = v.int("t").ok_or("block needs t")?;
        let mut items = vec![];
        for it in v.arr("items").ok_or("block needs items")? {
            let id = it.str("id").filter(|i| is_inscription_id(i)).ok_or("item needs a valid inscription id")?.to_string();
            let to = it.str("to").unwrap_or("").to_string();
            match it.str("k") {
                Some("ins") => {
                    let data = unhex(it.str("data").ok_or("ins needs data")?).ok_or("data must be lower-case hex")?;
                    let mut outs = vec![];
                    for o in it.arr("outs").unwrap_or(&[]) {
                        match o {
                            Value::Arr(p) if p.len() == 2 => {
                                let a = p[0].as_str().ok_or("output address")?.to_string();
                                let k = p[1].as_int().filter(|k| *k >= 0).ok_or("output value")? as u64;
                                outs.push((a, k));
                            }
                            _ => return Err("outs are [address, koinu] pairs".into()),
                        }
                    }
                    items.push(Item::Ins { id, ct: it.str("ct").unwrap_or("").to_string(), data, to, outs });
                }
                Some("mv") => items.push(Item::Mv { id, to }),
                _ => return Err("item k must be ins or mv".into()),
            }
        }
        Ok(Block { height, hash, time, items })
    }
}

/// Why an inscription or action didn't change the world. Kept for players and tests, never part of the state.
#[derive(Debug, Clone, PartialEq)]
pub struct Rejection {
    pub height: u64,
    pub id: String,
    pub index: Option<usize>,
    pub reason: String,
}

#[derive(Debug, Clone)]
pub struct DayRoot {
    pub day: u64,
    pub height: u64,
    pub root: String,
    pub events: String,
}

pub struct World {
    pub rules: Rules,
    pub issuer: String,
    pub height: Option<u64>,
    pub holders: BTreeMap<String, String>,
    pub executives: BTreeMap<i64, Executive>,
    pub exec_by_card: BTreeMap<String, i64>,
    pub collections: BTreeMap<String, Value>,
    pub enterprises: BTreeMap<String, Enterprise>,
    pub ent_numbers: BTreeMap<i64, String>,
    pub citizens: BTreeMap<String, Citizen>,
    pub places: BTreeMap<String, Place>,
    pub nonces: BTreeMap<String, i64>,
    pub fees_paid: u64,
    pub events: [u8; 32],
    pub event_count: u64,
    pub days: Vec<DayRoot>,
    pub rejected: Vec<Rejection>,
}

type R<T> = Result<T, String>;

impl World {
    pub fn new(rules: Rules) -> R<World> {
        let issuer = rules.issuer.clone();
        let mut w = World {
            issuer,
            height: None,
            holders: BTreeMap::new(),
            executives: BTreeMap::new(),
            exec_by_card: BTreeMap::new(),
            collections: BTreeMap::new(),
            enterprises: BTreeMap::new(),
            ent_numbers: BTreeMap::new(),
            citizens: BTreeMap::new(),
            places: BTreeMap::new(),
            nonces: BTreeMap::new(),
            fees_paid: 0,
            events: sha256(rules.genesis_hash.as_bytes()),
            event_count: 0,
            days: vec![],
            rejected: vec![],
            rules,
        };
        // Places named in the genesis record exist from the start.
        let start = w.rules.start_height;
        for g in w.rules.genesis.arr("geography").map(|a| a.to_vec()).unwrap_or_default() {
            w.add_place(&g, start).map_err(|e| format!("genesis geography: {e}"))?;
        }
        Ok(w)
    }

    fn event(&mut self, e: Value) {
        let mut d = self.events.to_vec();
        d.extend_from_slice(canon(&e).as_bytes());
        self.events = sha256(&d);
        self.event_count += 1;
    }

    fn reject(&mut self, height: u64, id: &str, index: Option<usize>, reason: &str) {
        self.rejected.push(Rejection { height, id: id.into(), index, reason: reason.into() });
    }

    pub fn day_of(&self, height: u64) -> u64 {
        (height - self.rules.start_height) / self.rules.day_blocks
    }

    /// Apply one block. Blocks must come one after another with no gaps, starting at the genesis height.
    pub fn apply(&mut self, b: &Block) -> R<Option<DayRoot>> {
        let want = self.height.map_or(self.rules.start_height, |h| h + 1);
        if b.height != want {
            return Err(format!("expected block {want}, got {}: the world needs every block in order", b.height));
        }
        for it in &b.items {
            match it {
                Item::Ins { id, ct, data, to, outs } => {
                    if self.holders.contains_key(id) {
                        self.reject(b.height, id, None, "inscription seen before");
                        continue;
                    }
                    self.holders.insert(id.clone(), to.clone());
                    self.record(b, id, ct, data, to, outs);
                }
                Item::Mv { id, to } => self.moved(b.height, id, to),
            }
        }
        self.height = Some(b.height);
        let closes = (b.height - self.rules.start_height + 1) % self.rules.day_blocks == 0;
        if closes {
            let d = DayRoot { day: self.day_of(b.height), height: b.height, root: self.root(), events: hex(&self.events) };
            self.days.push(d.clone());
            return Ok(Some(d));
        }
        Ok(None)
    }

    fn moved(&mut self, height: u64, id: &str, to: &str) {
        let Some(old) = self.holders.get(id).cloned() else { return };
        if old == to {
            return;
        }
        self.holders.insert(id.to_string(), to.to_string());
        if let Some(n) = self.exec_by_card.get(id).copied() {
            let e = obj(vec![("h", Value::Int(height as i64)), ("e", s("moved")), ("to", s(to))]);
            self.executives.get_mut(&n).unwrap().history.push(e.clone());
            self.event(obj(vec![("exec", Value::Int(n)), ("ev", e)]));
        }
        if let Some(ent) = self.enterprises.get_mut(id) {
            let e = obj(vec![("h", Value::Int(height as i64)), ("e", s("moved")), ("to", s(to))]);
            ent.history.push(e.clone());
            self.event(obj(vec![("ent", s(id)), ("ev", e)]));
        }
    }

    fn record(&mut self, b: &Block, id: &str, ct: &str, data: &[u8], to: &str, outs: &[(String, u64)]) {
        let base = ct.split(';').next().unwrap_or("").trim();
        if base != "application/json" && base != "text/plain" {
            return;
        }
        if data.len() > MAX_RECORD {
            return;
        }
        let Ok(text) = std::str::from_utf8(data) else { return };
        let Ok(v) = json::parse(text) else { return };
        if v.str("p") != Some(PROTOCOL) {
            return; // someone else's inscription: only its holder matters
        }
        if v.int("v") != Some(1) {
            return self.reject(b.height, id, None, "unknown protocol version");
        }
        let op = v.str("op").unwrap_or("").to_string();
        let r = match op.as_str() {
            "col" | "key" | "geo" | "ent" => self.issuer_record(b.height, id, &op, &v, to),
            "act" => {
                self.actions(b, id, &v, outs);
                Ok(())
            }
            "genesis" => Err("the genesis record is read at the start, not from blocks".into()),
            _ => Err(format!("unknown op {op:?}")),
        };
        if let Err(e) = r {
            self.reject(b.height, id, None, &e);
        }
    }

    /// Records only the issuer can make. The signature covers "DAWG-1\n" + the canonical record without `sig`.
    fn issuer_record(&mut self, height: u64, id: &str, op: &str, v: &Value, to: &str) -> R<()> {
        let sig = v.str("sig").ok_or("no signature")?;
        let msg = format!("DAWG-1\n{}", canon(&v.without("sig")));
        if !secp::verify_message(&self.issuer, &msg, sig) {
            return Err("not signed by the world's issuer".into());
        }
        if v.str("world") != Some(self.rules.world.as_str()) {
            return Err("for another world".into());
        }
        match op {
            "key" => {
                let new = v.str("new").filter(|a| is_address(a)).ok_or("key needs a new address")?;
                self.issuer = new.to_string();
                self.event(obj(vec![("op", s("key")), ("id", s(id)), ("new", s(new))]));
                Ok(())
            }
            "geo" => self.add_place(v, height).map(|_| ()),
            "col" => self.collection(height, id, v),
            "ent" => self.charter(height, id, v, to),
            _ => unreachable!(),
        }
    }

    fn add_place(&mut self, v: &Value, height: u64) -> R<()> {
        let level = v.str("level").ok_or("place needs a level")?;
        let depth = LEVELS.iter().position(|l| *l == level).ok_or("unknown level")?;
        let id = v.str("id").filter(|i| is_slug(i)).ok_or("place id: lower-case letters, digits and -, up to 40")?;
        if self.places.contains_key(id) {
            return Err("that place exists".into());
        }
        let name = v.str("name").filter(|n| !n.is_empty() && n.chars().count() <= 60).ok_or("place name, up to 60 characters")?;
        let parent = match (depth, v.str("parent")) {
            (0, None) => None,
            (0, Some(_)) => return Err("a world has no parent".into()),
            (_, Some(p)) => {
                let pl = self.places.get(p).ok_or("parent place doesn't exist")?;
                if pl.level != LEVELS[depth - 1] {
                    return Err(format!("a {level} belongs to a {}", LEVELS[depth - 1]));
                }
                Some(p.to_string())
            }
            (_, None) => return Err("place needs a parent".into()),
        };
        if depth == 0 && id != self.rules.world {
            return Err("the world's id is set by the genesis record".into());
        }
        let mut parcels = vec![];
        for p in v.arr("parcels").unwrap_or(&[]) {
            let p = p.as_str().filter(|p| is_inscription_id(p)).ok_or("parcels are inscription ids")?;
            if depth != 4 {
                return Err("only districts hold parcels".into());
            }
            if self.places.values().any(|x| x.parcels.iter().any(|q| q == p)) || parcels.iter().any(|q: &String| q == p) {
                return Err("a parcel can be in one district only".into());
            }
            parcels.push(p.to_string());
        }
        let place = Place { level: level.into(), id: id.into(), name: name.into(), parent, parcels, since: height };
        self.event(obj(vec![("op", s("geo")), ("place", place_json(&place))]));
        self.places.insert(id.to_string(), place);
        Ok(())
    }

    fn collection(&mut self, height: u64, id: &str, v: &Value) -> R<()> {
        if v.str("kind") != Some("exec") {
            return Err("phase 1 knows executive collections only".into());
        }
        let name = v.str("name").filter(|n| n.chars().count() <= 60).ok_or("collection name")?;
        let items = v.arr("items").ok_or("collection needs items")?;
        let mut added = 0;
        for (i, it) in items.iter().enumerate() {
            let n = it.int("n").filter(|n| (1..=99_999).contains(n));
            let card = it.str("id").filter(|c| is_inscription_id(c));
            let (Some(n), Some(card)) = (n, card) else {
                self.reject(height, id, Some(i), "item needs n (1 to 99999) and an inscription id");
                continue;
            };
            if !self.holders.contains_key(card) {
                self.reject(height, id, Some(i), "the card must be inscribed before the list names it");
                continue;
            }
            if self.executives.contains_key(&n) || self.exec_by_card.contains_key(card) {
                self.reject(height, id, Some(i), "number or card already registered");
                continue;
            }
            let record = it.without("n").without("id");
            let ev = obj(vec![("h", Value::Int(height as i64)), ("e", s("registered")), ("collection", s(id))]);
            let ex = Executive { n, card: card.into(), collection: id.into(), record, history: vec![ev], wallet: None };
            self.event(obj(vec![("op", s("col")), ("exec", exec_json(&ex))]));
            self.exec_by_card.insert(card.into(), n);
            self.executives.insert(n, ex);
            added += 1;
        }
        self.collections.insert(id.into(), obj(vec![("name", s(name)), ("kind", s("exec")), ("h", Value::Int(height as i64)), ("added", Value::Int(added))]));
        Ok(())
    }

    fn charter(&mut self, height: u64, id: &str, v: &Value, to: &str) -> R<()> {
        let n = v.int("n").filter(|n| *n >= 1).ok_or("charter needs a number")?;
        if self.ent_numbers.contains_key(&n) {
            return Err("that enterprise number exists".into());
        }
        let industry = v.str("industry").ok_or("charter needs an industry")?;
        if !self.rules.industries.contains_key(industry) {
            return Err("industry isn't in the registry".into());
        }
        let name = v.str("name").filter(|x| !x.is_empty() && x.chars().count() <= 60).ok_or("enterprise name, up to 60 characters")?;
        for f in v.arr("founders").unwrap_or(&[]) {
            let f = f.as_str().ok_or("founders are executive card ids")?;
            if !self.exec_by_card.contains_key(f) {
                return Err("a founding executive isn't registered".into());
            }
        }
        if let Some(p) = v.str("plot") {
            if !self.places.values().any(|x| x.parcels.iter().any(|q| q == p)) {
                return Err("the plot isn't a parcel of any district".into());
            }
        }
        let record = v.without("sig").without("p").without("v").without("op").without("world");
        let ev = obj(vec![("h", Value::Int(height as i64)), ("e", s("chartered")), ("to", s(to))]);
        let e = Enterprise { n, charter: id.into(), industry: industry.into(), name: name.into(), record, registered: None, history: vec![ev], wallet: None };
        self.event(obj(vec![("op", s("ent")), ("ent", ent_json(&e))]));
        self.ent_numbers.insert(n, id.into());
        self.enterprises.insert(id.into(), e);
        Ok(())
    }

    /// A batch of signed actions. Each must be paid for, in the same transaction, to the world's fee address.
    fn actions(&mut self, b: &Block, id: &str, v: &Value, outs: &[(String, u64)]) {
        let paid: u64 = outs.iter().filter(|(a, _)| *a == self.rules.fee_address).map(|(_, k)| *k).sum();
        let mut used = 0u64;
        let Some(acts) = v.arr("acts") else {
            return self.reject(b.height, id, None, "a batch needs acts");
        };
        for (i, a) in acts.iter().enumerate() {
            match self.action(b, a, paid - used.min(paid)) {
                Ok(fee) => {
                    used += fee;
                    self.fees_paid += fee;
                }
                Err(e) => self.reject(b.height, id, Some(i), &e),
            }
        }
    }

    /// Checks and applies one action; returns the fee it used.
    fn action(&mut self, b: &Block, a: &Value, left: u64) -> R<u64> {
        let name = a.str("action").ok_or("action needs a name")?.to_string();
        let by = a.str("by").filter(|x| is_address(x)).ok_or("action needs by (an address)")?.to_string();
        let nonce = a.int("nonce").filter(|n| *n >= 1).ok_or("action needs a nonce")?;
        let ts = a.int("ts").ok_or("action needs ts")?;
        if ts > b.time + 7_200 || ts < b.time - 3 * 86_400 {
            return Err("action time too far from the block's time".into());
        }
        let shared = crate::hash::unbase58check(&by).is_some_and(|(v, _)| v == 22);
        if shared {
            // a shared wallet: its script, and at least M members' signatures over the action without `sigs`
            if a.get("sig").is_some() {
                return Err("a shared wallet's action has sigs, not sig".into());
            }
            let redeem = a.str("redeem").and_then(crate::hash::unhex).ok_or("a shared wallet's action needs its redeem script")?;
            let Some(Value::Obj(pairs)) = a.get("sigs") else {
                return Err("a shared wallet's action needs sigs".into());
            };
            let mut sigs = Vec::new();
            for (k, v) in pairs {
                sigs.push((k.clone(), v.as_str().ok_or("each signature is text")?.to_string()));
            }
            let msg = format!("DOGE-ACTION:v1\n{}", canon(&a.without("sigs")));
            crate::shared::signed(&by, &redeem, &msg, &sigs)?;
        } else {
            if a.get("redeem").is_some() || a.get("sigs").is_some() {
                return Err("redeem and sigs are for shared wallets".into());
            }
            let sig = a.str("sig").ok_or("action needs sig")?;
            let msg = format!("DOGE-ACTION:v1\n{}", canon(&a.without("sig")));
            if !secp::verify_message(&by, &msg, sig) {
                return Err("signature doesn't match by".into());
            }
        }
        if self.nonces.get(&by).is_some_and(|last| nonce <= *last) {
            return Err("nonce already used (each action needs a higher one)".into());
        }
        let fee = self.rules.fee(&name);
        if fee > left {
            return Err("fee not paid in this transaction".into());
        }
        match name.as_str() {
            "citizen.register" => {
                if self.citizens.contains_key(&by) {
                    return Err("already a citizen".into());
                }
                let cname = a.str("name").unwrap_or("");
                if cname.chars().count() > 40 {
                    return Err("name up to 40 characters".into());
                }
                let c = Citizen { address: by.clone(), name: cname.into(), since: b.height };
                self.event(obj(vec![("act", s(&name)), ("cit", cit_json(&c))]));
                self.citizens.insert(by.clone(), c);
            }
            "ent.register" => {
                let ch = a.str("charter").ok_or("ent.register needs charter")?;
                let holder = self.holders.get(ch).cloned();
                let e = self.enterprises.get_mut(ch).ok_or("no valid charter with that id")?;
                if e.registered.is_some() {
                    return Err("enterprise already registered".into());
                }
                if holder.as_deref() != Some(by.as_str()) {
                    return Err("only the charter's holder can register it".into());
                }
                e.registered = Some(b.height);
                let ev = obj(vec![("h", Value::Int(b.height as i64)), ("e", s("registered")), ("by", s(&by))]);
                e.history.push(ev.clone());
                self.event(obj(vec![("act", s(&name)), ("ent", s(ch)), ("ev", ev)]));
            }
            "ent.wallet" => {
                // the enterprise's own wallet (usually a shared wallet), named by the charter's holder
                let ch = a.str("charter").ok_or("ent.wallet needs charter")?;
                let wallet = a.str("wallet").filter(|w| is_address(w)).ok_or("ent.wallet needs wallet (an address)")?.to_string();
                let holder = self.holders.get(ch).cloned();
                let e = self.enterprises.get_mut(ch).ok_or("no valid charter with that id")?;
                if e.registered.is_none() {
                    return Err("register the enterprise first".into());
                }
                if holder.as_deref() != Some(by.as_str()) {
                    return Err("only the charter's holder can name its wallet".into());
                }
                if e.wallet.as_deref() == Some(wallet.as_str()) {
                    return Err("that is already its wallet".into());
                }
                e.wallet = Some(wallet.clone());
                let ev = obj(vec![("h", Value::Int(b.height as i64)), ("e", s("wallet")), ("wallet", s(&wallet))]);
                e.history.push(ev.clone());
                self.event(obj(vec![("act", s(&name)), ("ent", s(ch)), ("ev", ev)]));
            }
            "exec.wallet" => {
                let n = a.int("n").ok_or("exec.wallet needs n")?;
                let wallet = a.str("wallet").filter(|w| is_address(w)).ok_or("exec.wallet needs wallet (an address)")?.to_string();
                let card = self.executives.get(&n).map(|e| e.card.clone()).ok_or("no executive with that number")?;
                if self.holders.get(&card).map(|h| h.as_str()) != Some(by.as_str()) {
                    return Err("only the card's holder can name its wallet".into());
                }
                let e = self.executives.get_mut(&n).unwrap();
                if e.wallet.as_deref() == Some(wallet.as_str()) {
                    return Err("that is already its wallet".into());
                }
                e.wallet = Some(wallet.clone());
                let ev = obj(vec![("h", Value::Int(b.height as i64)), ("e", s("wallet")), ("wallet", s(&wallet))]);
                e.history.push(ev.clone());
                self.event(obj(vec![("act", s(&name)), ("exec", Value::Int(n)), ("ev", ev)]));
            }
            _ => return Err(format!("unknown action {name:?}")),
        }
        self.nonces.insert(by, nonce);
        Ok(fee)
    }

    // ---------- state as leaves ----------
    pub fn leaves(&self) -> BTreeMap<String, String> {
        let mut l = BTreeMap::new();
        l.insert("meta/genesis".into(), self.rules.genesis_hash.clone());
        l.insert("meta/issuer".into(), self.issuer.clone());
        l.insert("meta/height".into(), self.height.map_or("none".into(), |h| h.to_string()));
        l.insert("meta/events".into(), format!("{}:{}", self.event_count, hex(&self.events)));
        l.insert("meta/fees".into(), self.fees_paid.to_string());
        for (n, e) in &self.executives {
            let mut j = exec_json(e);
            if let Value::Obj(m) = &mut j {
                m.push(("holder".into(), s(self.holders.get(&e.card).map_or("", |h| h))));
            }
            l.insert(format!("exec/{n:06}"), canon(&j));
        }
        for (id, c) in &self.collections {
            l.insert(format!("col/{id}"), canon(c));
        }
        for (id, e) in &self.enterprises {
            let mut j = ent_json(e);
            if let Value::Obj(m) = &mut j {
                m.push(("holder".into(), s(self.holders.get(id).map_or("", |h| h))));
            }
            l.insert(format!("ent/{id}"), canon(&j));
        }
        for (a, c) in &self.citizens {
            l.insert(format!("cit/{a}"), canon(&cit_json(c)));
        }
        for (id, p) in &self.places {
            l.insert(format!("geo/{id}"), canon(&place_json(p)));
        }
        for (a, n) in &self.nonces {
            l.insert(format!("nonce/{a}"), n.to_string());
        }
        l
    }

    pub fn root(&self) -> String {
        hex(&merkle::root(&self.leaves()))
    }
}

pub fn exec_json(e: &Executive) -> Value {
    let mut v = vec![
        ("n", Value::Int(e.n)),
        ("card", s(&e.card)),
        ("collection", s(&e.collection)),
        ("record", e.record.clone()),
        ("history", Value::Arr(e.history.clone())),
    ];
    if let Some(w) = &e.wallet {
        v.push(("wallet", s(w)));
    }
    obj(v)
}

pub fn ent_json(e: &Enterprise) -> Value {
    let mut v = vec![
        ("n", Value::Int(e.n)),
        ("charter", s(&e.charter)),
        ("industry", s(&e.industry)),
        ("name", s(&e.name)),
        ("record", e.record.clone()),
        ("registered", e.registered.map_or(Value::Null, |h| Value::Int(h as i64))),
        ("history", Value::Arr(e.history.clone())),
    ];
    if let Some(w) = &e.wallet {
        v.push(("wallet", s(w)));
    }
    obj(v)
}

pub fn cit_json(c: &Citizen) -> Value {
    obj(vec![("address", s(&c.address)), ("name", s(&c.name)), ("since", Value::Int(c.since as i64)), ("kind", s("player"))])
}

pub fn place_json(p: &Place) -> Value {
    obj(vec![
        ("level", s(&p.level)),
        ("id", s(&p.id)),
        ("name", s(&p.name)),
        ("parent", p.parent.as_ref().map_or(Value::Null, |x| s(x))),
        ("parcels", Value::Arr(p.parcels.iter().map(|x| s(x)).collect())),
        ("since", Value::Int(p.since as i64)),
    ])
}

/// Run a whole world: genesis plus every block, one JSON object per line.
pub fn replay(genesis: &str, blocks: &str) -> R<World> {
    let mut w = World::new(Rules::from_json(genesis)?)?;
    for (i, line) in blocks.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let b = Block::from_json(line).map_err(|e| format!("block line {}: {e}", i + 1))?;
        w.apply(&b)?;
    }
    Ok(w)
}
