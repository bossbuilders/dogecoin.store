//! ÐSocial rules, version 1 (dsocial/spec/DSOCIAL-1.md). The Rust checker, for relays and ÐAWG.
//!
//! The same rules as rules.mjs and dsocial_rules.py, written separately. All three must give the same answer for every
//! line of dsocial/spec/vectors.jsonl. Change none of them alone.

pub mod p256;

use dworld::hash::{address_of_pub, hex, is_address, sha256, unbase64, unhex};
use dworld::json::{self, obj, s, Value};
use dworld::{secp, shared};
use std::collections::{BTreeSet, HashMap};

pub const MAX_BYTES: usize = 32768;
pub const AHEAD: i64 = 600;
pub const MAX_DEVICE: i64 = 31_536_000;
pub const MAX_DROP: i64 = 2_592_000;
pub const RECOVERY_WAIT: i64 = 10_080;
const MAX_KEEP: usize = 16;
const MAX_SIGS: usize = 15;
const DEPTH: u32 = 32;

/// Why something was refused.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Refused {
    Json,
    Size,
    Shape,
    Time,
    Body,
    Signature,
}
use Refused::*;

impl Refused {
    pub fn why(self) -> &'static str {
        match self {
            Json => "json",
            Size => "size",
            Shape => "shape",
            Time => "time",
            Body => "body",
            Signature => "signature",
        }
    }
}

type Res<T> = Result<T, Refused>;

fn need(ok: bool, why: Refused) -> Res<()> {
    if ok { Ok(()) } else { Err(why) }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Kind {
    Record,
    Event,
    Drop,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Record => "record",
            Kind::Event => "event",
            Kind::Drop => "drop",
        }
    }
}

// ---------- strict JSON ----------
fn is_key(k: &str) -> bool {
    (1..=32).contains(&k.len())
        && k.as_bytes()[0].is_ascii_lowercase()
        && k.bytes().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
}

fn plain(v: &Value, depth: u32) -> Res<()> {
    need(depth > 0, Json)?;
    match v {
        Value::Arr(a) => a.iter().try_for_each(|x| plain(x, depth - 1)),
        Value::Obj(m) => m.iter().try_for_each(|(k, x)| need(is_key(k), Json).and_then(|_| plain(x, depth - 1))),
        Value::Int(i) => need(i.abs() <= json::MAX_SAFE, Json),
        _ => Ok(()),
    }
}

/// The ÐAWG Protocol's strict reading, and keys of lower-case letters, digits and _ only.
pub fn parse(text: &str) -> Res<Value> {
    let v = json::parse(text).map_err(|_| Json)?;
    plain(&v, DEPTH)?;
    Ok(v)
}

/// The one way to write a value as text, which signatures and hashes cover.
pub fn canon(v: &Value) -> Res<String> {
    plain(v, DEPTH)?;
    Ok(json::canon(v))
}

pub fn sha(text: &str) -> String {
    hex(&sha256(text.as_bytes()))
}

// ---------- small checks ----------
fn is_hash(v: &str) -> bool {
    v.len() == 64 && v.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

fn is_id(v: &str) -> bool {
    v.len() == 43 && v.strip_prefix("ds1").is_some_and(|h| h.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f')))
}

fn is_name(v: &str) -> bool {
    let Some(label) = v.strip_suffix(".doge").or_else(|| v.strip_suffix(".dogecoin")) else { return false };
    (1..=63).contains(&label.len())
        && label.bytes().all(|c| matches!(c, b'a'..=b'z' | b'0'..=b'9' | b'-'))
        && !label.starts_with('-')
        && !label.ends_with('-')
}

fn is_card(v: &str) -> bool {
    let Some((tx, n)) = v.split_once('i') else { return false };
    is_hash(tx) && (1..=9).contains(&n.len()) && n.bytes().all(|c| c.is_ascii_digit()) && (n == "0" || !n.starts_with('0'))
}

fn is_member_key(v: &str) -> bool {
    v.len() == 66 && (v.starts_with("02") || v.starts_with("03")) && is_hash(&v[2..])
}

fn is_ordinary(a: &str) -> bool {
    is_address(a) && a.starts_with('D')
}

/// The bytes of a base64 text, or None unless this is their one proper spelling.
fn un64(text: &str) -> Option<Vec<u8>> {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let body = text.trim_end_matches('=').as_bytes();
    let last = A.iter().position(|c| Some(c) == body.last())?;
    // the bits after the last whole byte must be zero
    let spare = match body.len() % 4 {
        0 => 0,
        2 => 15,
        3 => 3,
        _ => return None,
    };
    (last & spare == 0).then(|| unbase64(text)).flatten()
}

fn un64url(text: &str) -> Option<Vec<u8>> {
    if !text.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_') {
        return None;
    }
    un64(&(text.replace('-', "+").replace('_', "/") + &"=".repeat((4 - text.len() % 4) % 4)))
}

fn bytes(v: &str, n: usize) -> Option<Vec<u8>> {
    un64url(v).filter(|b| b.len() == n)
}

fn device(v: &str) -> Option<p256::Key> {
    p256::Key::new(&bytes(v, 65)?)
}

fn wallet_sig(v: &str) -> bool {
    v.len() == 88 && un64(v).is_some_and(|b| b.len() == 65)
}

/// Are the object's keys exactly these?
fn only(v: &Value, keys: &[&str]) -> bool {
    matches!(v, Value::Obj(_)) && v.keys().len() == keys.len() && keys.iter().all(|k| v.get(k).is_some())
}

fn rising<T: PartialOrd>(list: &[T]) -> bool {
    list.windows(2).all(|w| w[0] < w[1])
}

fn text_is(v: &Value, k: &str, f: impl Fn(&str) -> bool) -> bool {
    v.str(k).is_some_and(f)
}

fn count(v: &Value, k: &str) -> bool {
    v.int(k).is_some_and(|n| n >= 1)
}

/// seq and prev: the first has no previous one.
fn place(v: &Value) -> bool {
    match (v.int("seq"), v.get("prev")) {
        (Some(1), Some(Value::Null)) => true,
        (Some(n), Some(Value::Str(p))) => n > 1 && is_hash(p),
        _ => false,
    }
}

// ---------- one item at a time ----------
/// An identity's ID, from a wallet address or an executive card's inscription ID.
pub fn identity(origin: &str) -> Res<String> {
    let kind = if is_card(origin) { "card" } else { "addr" };
    need(kind == "card" || is_address(origin), Shape)?;
    Ok(format!("ds1{}", &sha(&format!("DSOCIAL-ID:v1\n{kind}:{origin}"))[..40]))
}

fn own_fields(action: &str) -> Option<&'static [&'static str]> {
    Some(match action {
        "social.device.add" => &["dev", "msg", "exp"],
        "social.device.revoke" => &["dev", "last"],
        "social.name.bind" => &["name"],
        "social.id.recovery" => &["seq", "prev", "addresses", "need"],
        "social.id.rotate" | "social.id.recover" => &["seq", "prev", "to", "keep"],
        _ => return None,
    })
}

pub fn record_text(r: &Value) -> Res<String> {
    Ok(format!("DOGE-ACTION:v1\n{}", canon(&r.without("sig").without("sigs"))?))
}

pub fn event_text(head: &Value) -> Res<String> {
    Ok(format!("DSOCIAL-EVENT:v1\n{}", canon(head)?))
}

fn record(r: &Value, now: Option<i64>) -> Res<String> {
    let action = r.str("action").ok_or(Shape)?;
    let own = own_fields(action).ok_or(Shape)?;
    let many = action == "social.id.recover";
    let by = r.str("by").unwrap_or("");
    need(many || is_address(by), Shape)?;
    let is_shared = !many && !is_ordinary(by);
    let mut keys = vec!["v", "action", "id", "ts"];
    keys.extend(own);
    keys.extend(if many { &["sigs"][..] } else if is_shared { &["by", "redeem", "sigs"][..] } else { &["by", "sig"][..] });
    need(only(r, &keys), Shape)?;
    need(r.int("v") == Some(1) && text_is(r, "id", is_id) && count(r, "ts"), Shape)?;
    let ts = r.int("ts").unwrap();
    for f in own {
        let fine = match *f {
            "dev" => text_is(r, "dev", |d| device(d).is_some()),
            "msg" => text_is(r, "msg", |m| bytes(m, 32).is_some()),
            "exp" => r.int("exp").is_some_and(|e| e > ts && e - ts <= MAX_DEVICE),
            "last" => r.get("last") == Some(&Value::Null) || text_is(r, "last", is_hash),
            "name" => text_is(r, "name", is_name),
            "seq" => place(r),
            "prev" => true, // with seq
            "addresses" => {
                let a: Option<Vec<&str>> = r.arr(f).and_then(|a| a.iter().map(|x| x.as_str().filter(|x| is_ordinary(x))).collect());
                a.is_some_and(|a| a.len() <= MAX_SIGS && rising(&a))
            }
            "need" => {
                let n = r.arr("addresses").map_or(0, |a| a.len()) as i64;
                r.int("need").is_some_and(|x| x <= n && x >= n.min(1))
            }
            "to" => text_is(r, "to", |t| is_address(t) && t != by),
            "keep" => r.arr("keep").is_some_and(|k| {
                let devs: Vec<_> = k.iter().map(|x| x.str("dev")).collect();
                k.len() <= MAX_KEEP
                    && k.iter().all(|x| only(x, &["dev", "last"]) && text_is(x, "last", is_hash) && text_is(x, "dev", |d| device(d).is_some()))
                    && rising(&devs)
            }),
            _ => false,
        };
        need(fine, Shape)?;
    }
    let mut signers: Vec<(&str, &str)> = vec![];
    if many || is_shared {
        let who = if many { "by" } else { "pub" };
        for x in r.arr("sigs").ok_or(Shape)? {
            need(only(x, &[who, "sig"]) && text_is(x, "sig", wallet_sig), Shape)?;
            need(text_is(x, who, |w| if many { is_ordinary(w) } else { is_member_key(w) }), Shape)?;
            signers.push((x.str(who).unwrap(), x.str("sig").unwrap()));
        }
        need((1..=MAX_SIGS).contains(&signers.len()) && signers.windows(2).all(|w| w[0].0 < w[1].0), Shape)?;
        if is_shared {
            let fine = |h: &str| h.len() % 2 == 0 && (74..=1040).contains(&h.len()) && h.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'));
            need(text_is(r, "redeem", fine), Shape)?;
        }
    } else {
        need(text_is(r, "sig", wallet_sig), Shape)?;
        signers.push((by, r.str("sig").unwrap()));
    }
    need(now.is_none_or(|n| ts <= n + AHEAD), Time)?;

    let text = record_text(r)?;
    if is_shared {
        let script = unhex(r.str("redeem").unwrap()).ok_or(Shape)?;
        need(shared::address(&script) == by, Signature)?;
        let (m, keys) = shared::members(&script).ok_or(Signature)?;
        need(signers.len() >= m, Signature)?;
        for (key, sig) in &signers {
            let k = keys.iter().find(|k| hex(k) == *key).ok_or(Signature)?;
            need(secp::verify_message(&address_of_pub(k), &text, sig), Signature)?;
        }
    } else {
        need(signers.iter().all(|(a, sig)| secp::verify_message(a, &text, sig)), Signature)?;
    }
    Ok(sha(&text))
}

fn event(e: &Value, now: Option<i64>) -> Res<String> {
    let body = e.get("body");
    need(only(e, if body.is_some() { &["head", "body", "sig"] } else { &["head", "sig"] }), Shape)?;
    let h = e.get("head").unwrap();
    need(only(h, &["v", "id", "dev", "seq", "prev", "kind", "ts", "body_hash"]), Shape)?;
    need(h.int("v") == Some(1) && text_is(h, "id", is_id) && count(h, "ts") && text_is(h, "body_hash", is_hash) && text_is(h, "kind", is_key), Shape)?;
    need(place(h), Shape)?;
    let key = h.str("dev").and_then(device).ok_or(Shape)?;
    let sig = e.str("sig").and_then(|x| bytes(x, 64)).ok_or(Shape)?;
    if let Some(b) = body {
        need(text_is(b, "r", |r| bytes(r, 16).is_some()), Shape)?;
    }
    need(now.is_none_or(|n| h.int("ts").unwrap() <= n + AHEAD), Time)?;
    if let Some(b) = body {
        need(h.str("body_hash") == Some(&sha(&canon(b)?)), Body)?;
    }
    let text = event_text(h)?;
    need(key.signed(&sha256(text.as_bytes()), &sig), Signature)?;
    Ok(sha(&text))
}

fn drop_(d: &Value, now: Option<i64>) -> Res<String> {
    need(only(d, &["v", "to", "exp", "ct"]) && d.int("v") == Some(1) && text_is(d, "to", is_hash) && count(d, "exp"), Shape)?;
    need(text_is(d, "ct", |c| un64url(c).is_some()), Shape)?;
    let exp = d.int("exp").unwrap();
    need(now.is_none_or(|n| exp > n && exp <= n + MAX_DROP), Time)?;
    Ok(sha(&format!("DSOCIAL-DROP:v1\n{}", canon(d)?)))
}

/// Checks one record, event or drop on its own, and gives its kind and ID. Leave `now` out to skip the clock.
pub fn check_value(v: &Value, now: Option<i64>) -> Res<(Kind, String)> {
    need(canon(v)?.len() <= MAX_BYTES, Size)?;
    need(matches!(v, Value::Obj(_)), Shape)?;
    if v.get("head").is_some() {
        Ok((Kind::Event, event(v, now)?))
    } else if v.get("action").is_some() {
        Ok((Kind::Record, record(v, now)?))
    } else {
        Ok((Kind::Drop, drop_(v, now)?))
    }
}

pub fn check(text: &str, now: Option<i64>) -> Res<(Kind, String)> {
    check_value(&parse(text)?, now)
}

fn tried(v: &Value, kind: Kind) -> Option<String> {
    check_value(v, None).ok().filter(|(k, _)| *k == kind).map(|(_, id)| id)
}

// ---------- who controls an identity ----------
#[derive(Debug, Clone, PartialEq)]
pub struct Recovery {
    pub addresses: Vec<String>,
    pub need: i64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Keep {
    pub dev: String,
    pub last: String,
}

#[derive(Debug, Clone)]
pub struct Control {
    pub id: String,
    pub controller: String,
    pub tip: Option<String>,
    pub seq: i64,
    pub recovery: Option<Recovery>,
    pub pending: Option<(Recovery, i64)>,
    pub kept: Vec<Keep>,
}

impl Control {
    fn settle(&mut self, height: i64) {
        if let Some((new, from)) = self.pending.take() {
            if height >= from {
                self.recovery = (!new.addresses.is_empty()).then_some(new);
            } else {
                self.pending = Some((new, from));
            }
        }
    }
}

pub fn keep_list(v: &Value) -> Vec<Keep> {
    let one = |k: &Value| Some(Keep { dev: k.str("dev")?.into(), last: k.str("last")?.into() });
    v.arr("keep").unwrap_or(&[]).iter().filter_map(one).collect()
}

/// From the identity's records on Dogecoin in chain order, (height, record), up to block `at`.
/// Records that don't count are passed over.
pub fn control(address: &str, entries: &[(i64, Value)], at: i64) -> Res<Control> {
    let mut c = Control { id: identity(address)?, controller: address.into(), tip: None, seq: 0, recovery: None, pending: None, kept: vec![] };
    // counted records: ID, seq, and what was kept by then
    let mut past: Vec<(Option<String>, i64, Vec<Keep>)> = vec![(None, 0, vec![])];
    let mut recovered = 0;
    for (height, rec) in entries {
        if *height > at {
            break;
        }
        let Some(id) = tried(rec, Kind::Record) else { continue };
        if rec.str("id") != Some(&c.id) || past.iter().any(|p| p.0.as_ref() == Some(&id)) {
            continue;
        }
        c.settle(*height);
        let (seq, prev) = (rec.int("seq").unwrap_or(0), rec.str("prev").map(String::from));
        let follows = rec.str("by") == Some(&c.controller) && prev == c.tip && seq == c.seq + 1;
        match rec.str("action").unwrap() {
            "social.id.recovery" if follows => {
                let addresses: Vec<String> = rec.arr("addresses").unwrap().iter().filter_map(|a| a.as_str().map(String::from)).collect();
                let new = Recovery { addresses, need: rec.int("need").unwrap() };
                if c.recovery.is_some() {
                    c.pending = Some((new, height + RECOVERY_WAIT));
                } else if !new.addresses.is_empty() {
                    c.recovery = Some(new);
                }
            }
            "social.id.rotate" if follows => {
                c.controller = rec.str("to").unwrap().into();
                c.kept.extend(keep_list(rec));
            }
            "social.id.recover" => {
                let Some(with) = &c.recovery else { continue };
                let Some(from) = past.iter().position(|p| p.0 == prev) else { continue };
                let sigs = rec.arr("sigs").unwrap();
                let known = sigs.iter().all(|x| with.addresses.iter().any(|a| x.str("by") == Some(a)));
                if from < recovered || seq != past[from].1 + 1 || (sigs.len() as i64) < with.need || !known {
                    continue;
                }
                c.controller = rec.str("to").unwrap().into();
                c.kept = past[from].2.clone();
                c.kept.extend(keep_list(rec));
                c.pending = None;
                recovered = past.len();
            }
            _ => continue,
        }
        c.tip = Some(id);
        c.seq = seq;
        past.push((c.tip.clone(), seq, c.kept.clone()));
    }
    c.settle(at);
    Ok(c)
}

// ---------- which events count ----------
#[derive(Debug, Default, PartialEq)]
pub struct History {
    pub counted: Vec<String>,
    pub current: Vec<String>,
}

/// The IDs of the events that count for an identity, and which of them are current.
pub fn history(id: &str, controller: &str, kept: &[Keep], records: &[Value], events: &[Value]) -> History {
    let mine = |r: &&Value| tried(r, Kind::Record).is_some() && r.str("id") == Some(id) && r.str("by") == Some(controller);
    let mine: Vec<&Value> = records.iter().filter(mine).collect();
    let known: HashMap<String, &Value> = events
        .iter()
        .filter_map(|e| Some((tried(e, Kind::Event)?, e.get("head")?)))
        .filter(|(_, h)| h.str("id") == Some(id))
        .collect();
    // a device's own chain, back from its last genuine event
    let up_to = |dev: &str, last: Option<&str>| {
        let mut out = BTreeSet::new();
        let (mut at, mut want) = (last, None);
        while let Some((eid, h)) = at.and_then(|x| known.get_key_value(x)) {
            if h.str("dev") != Some(dev) || want.is_some_and(|w| h.int("seq") != Some(w)) {
                break;
            }
            out.insert(eid.as_str());
            want = h.int("seq").map(|n| n - 1);
            at = h.str("prev");
        }
        out
    };
    let keep: BTreeSet<&str> = kept.iter().flat_map(|k| up_to(&k.dev, Some(&k.last))).collect();
    let of = |a: &'static str| mine.iter().filter(move |r| r.str("action") == Some(a));
    let stops: Vec<_> = of("social.device.revoke").map(|r| (r.str("dev"), up_to(r.str("dev").unwrap(), r.str("last")))).collect();
    let counts = |eid: &str, h: &Value| {
        let (dev, ts) = (h.str("dev"), h.int("ts").unwrap());
        let approved = of("social.device.add").any(|a| a.str("dev") == dev && ts >= a.int("ts").unwrap() - AHEAD && ts <= a.int("exp").unwrap());
        (keep.contains(eid) || approved) && stops.iter().all(|(d, ok)| *d != dev || ok.contains(eid))
    };
    let mut counted: Vec<String> = known.iter().filter(|(eid, h)| counts(eid, h)).map(|(eid, _)| eid.clone()).collect();
    counted.sort();
    let mut best: HashMap<(&str, &str), (i64, &String)> = HashMap::new();
    for eid in &counted {
        let h = known[eid];
        let kind = h.str("kind").unwrap();
        let per = match kind {
            "profile" | "relays" | "follow" => "id",
            "keys" | "relay" => "dev",
            _ => continue,
        };
        let ts = h.int("ts").unwrap();
        let b = best.entry((kind, h.str(per).unwrap())).or_insert((ts, eid));
        if ts > b.0 {
            *b = (ts, eid); // IDs come lowest first, so an equal time keeps the lower ID
        }
    }
    let mut current: Vec<String> = best.into_values().map(|b| b.1.clone()).collect();
    current.sort();
    History { counted, current }
}

// ---------- questions, as in vectors.jsonl ----------
fn texts(a: &[String]) -> Value {
    Value::Arr(a.iter().map(|x| s(x)).collect())
}

fn told(c: &Control) -> Value {
    let set = |r: &Recovery| vec![("addresses", texts(&r.addresses)), ("need", Value::Int(r.need))];
    let pending = |(r, from): &(Recovery, i64)| obj([set(r), vec![("from", Value::Int(*from))]].concat());
    obj(vec![
        ("id", s(&c.id)),
        ("controller", s(&c.controller)),
        ("tip", c.tip.as_deref().map_or(Value::Null, s)),
        ("seq", Value::Int(c.seq)),
        ("recovery", c.recovery.as_ref().map_or(Value::Null, |r| obj(set(r)))),
        ("pending", c.pending.as_ref().map_or(Value::Null, pending)),
        ("kept", Value::Arr(c.kept.iter().map(|k| obj(vec![("dev", s(&k.dev)), ("last", s(&k.last))])).collect())),
    ])
}

/// None when the question itself makes no sense.
pub fn answer(q: &Value) -> Option<Value> {
    let said = match q.str("op")? {
        "canon" => parse(q.str("text")?).and_then(|v| canon(&v)).map(|c| obj(vec![("canon", s(&c))])),
        "identity" => identity(q.str("origin")?).map(|i| obj(vec![("id", s(&i))])),
        "check" => check(q.str("text")?, q.int("now")).map(|(k, id)| obj(vec![("type", s(k.name())), ("id", s(&id))])),
        "control" => {
            let entries: Option<Vec<_>> = q.arr("entries")?.iter().map(|e| Some((e.int("height")?, e.get("rec")?.clone()))).collect();
            control(q.str("address")?, &entries?, q.int("at")?).map(|c| told(&c))
        }
        "history" => {
            let kept = keep_list(&obj(vec![("keep", q.get("kept")?.clone())]));
            let h = history(q.str("id")?, q.str("controller")?, &kept, q.arr("records")?, q.arr("events")?);
            Ok(obj(vec![("counted", texts(&h.counted)), ("current", texts(&h.current))]))
        }
        _ => return None,
    };
    Some(said.unwrap_or_else(|e| obj(vec![("refused", s(e.why()))])))
}
