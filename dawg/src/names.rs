//! Names ending in .doge and .dogecoin: who holds each one, and where its website is.
//!
//! People have inscribed these names since February 2023, so a list of our own that left theirs out would sell names twice.
//! ÐAWG therefore counts every one of them, by the rules they were made under:
//!  * a name is a one-part Doginal: plain text `maria.doge`, or JSON {"p":"dns","op":"reg","name":"maria.doge"};
//!  * the first one wins. Its place in line is its reveal, or its commit when the commit already fixed every byte of the
//!    reveal and is at most 30 blocks older. So nobody can copy a name they see on its way and get in first;
//!  * whoever holds that Doginal holds the name;
//!  * the holder can point it somewhere: {"p":"dns","op":"config","name":"maria.doge","site":"<id>"}, signed with the
//!    holder's own key. When the name goes to another address, that's forgotten.
//! Only names in a-z, 0-9 and "-" are followed; full-width letters count as the plain ones.
use crate::chain::{sha256, Block, Hash};
use crate::db::Db;
use crate::envelope::{assemble, pushes_std, Std};
use crate::json::{field, object, Val};
use crate::tokens::{key, Kv, Owner, Rd, W};

pub const WINDOW: u32 = 30;
const NOBODY: Owner = [0; 21];

/// `maria.doge` from any way of writing it, or None when it isn't a name we follow.
pub fn normal(s: &str) -> Option<String> {
    if s.contains('\u{ff0e}') {
        return None; // a full stop that only looks like one
    }
    let s: String = s.chars().map(|c| match c { '\u{ff01}'..='\u{ff5e}' => char::from_u32(c as u32 - 0xfee0).unwrap(), c => c }).collect::<String>().to_ascii_lowercase();
    let (label, end) = s.split_once('.')?;
    let fine = (1..=63).contains(&label.len()) && label.bytes().all(|c| matches!(c, b'a'..=b'z' | b'0'..=b'9' | b'-')) && !label.starts_with('-') && !label.ends_with('-');
    (fine && matches!(end, "doge" | "dogecoin")).then_some(s)
}

#[derive(Default, Clone, Debug, PartialEq)]
pub struct Records {
    pub site: String,
    pub url: String,
    pub pay: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Name {
    pub num: u64, // the Doginal that is the name
    pub rank: (u32, u32, u32),
    pub holder: Owner,
    pub since: u32, // the block it came to this holder
    pub rec: Records,
}

impl Name {
    fn bytes(&self) -> Vec<u8> {
        let mut w = W(vec![]);
        w.n(self.num as u128).n(self.rank.0 as u128).n(self.rank.1 as u128).n(self.rank.2 as u128).b(&self.holder).n(self.since as u128);
        w.b(self.rec.site.as_bytes()).b(self.rec.url.as_bytes()).b(self.rec.pay.as_bytes());
        w.0
    }
    pub fn from(b: &[u8]) -> Result<Name, String> {
        let mut r = Rd(b);
        let (num, rank) = (r.n()? as u64, (r.n()? as u32, r.n()? as u32, r.n()? as u32));
        let holder = r.b()?.try_into().map_err(|_| "damaged name record")?;
        let since = r.n()? as u32;
        let mut t = || r.b().and_then(|b| String::from_utf8(b).map_err(|_| "damaged name record".into()));
        Ok(Name { num, rank, holder, since, rec: Records { site: t()?, url: t()?, pay: t()? } })
    }
    pub fn nobody(&self) -> bool {
        self.holder == NOBODY
    }
}

// n name               a name                    m doginal            the name that Doginal is
// h owner name         the same, by holder
pub fn name_key(name: &str) -> Vec<u8> {
    key(b'n', &[name.as_bytes()])
}
pub fn held_key(o: &Owner, name: &str) -> Vec<u8> {
    key(b'h', &[o, name.as_bytes()])
}

/// What a Doginal says about names.
#[derive(Debug, PartialEq)]
enum Say {
    Register { name: String, rec: Vec<(char, String)>, work: [Option<String>; 2] },
    Config { name: String, rec: Vec<(char, String)> },
}

fn id_ok(s: &str) -> bool {
    s.split_once('i').is_some_and(|(t, n)| t.len() == 64 && t.bytes().all(|c| c.is_ascii_hexdigit()) && (1..=10).contains(&n.len()) && n.bytes().all(|c| c.is_ascii_digit()) && (n == "0" || !n.starts_with('0')))
}

fn url_ok(s: &str) -> bool {
    let low = s.to_ascii_lowercase();
    let rest = low.strip_prefix("https://").or_else(|| low.strip_prefix("http://"));
    rest.is_some_and(|r| !r.is_empty() && !r.starts_with('/')) && s.chars().count() <= 512 && !s.chars().any(|c| c.is_control() || c.is_whitespace())
}

fn read(kind: &[u8], body: &[u8], own_id: &str) -> Option<Say> {
    let kind = std::str::from_utf8(kind).ok()?.to_ascii_lowercase();
    if !matches!(kind.split(';').next().unwrap().trim(), "text/plain" | "application/json") {
        return None;
    }
    let s = std::str::from_utf8(body).ok()?;
    if !s.trim_start().starts_with('{') {
        return Some(Say::Register { name: normal(s.split_whitespace().next()?)?, rec: vec![], work: [None, None] });
    }
    let o = object(s).or_else(|| object(&loose(s)))?;
    let inner = match field(&o, "config") { Some(Val::Object(t)) => object(t).unwrap_or_default(), _ => vec![] };
    let text = |k: &str| match field(&o, k) { Some(Val::Text(t)) => Some(t.as_str()), _ => None };
    let reg = matches!(text("op"), Some("reg" | "register"));
    let inner = if reg { vec![] } else { inner }; // only an update may keep its fields one level down
    if text("p")? != "dns" {
        return None;
    }
    let name = normal(text("name")?)?;
    // The first of a field's names that's there counts, even when what it says can't be used.
    let one = |ks: &[&str]| [&o, &inner].iter().find_map(|o| ks.iter().find_map(|k| field(o, k))).map(|v| if let Val::Text(t) = v { t.clone() } else { "?".into() });
    let mut rec = vec![];
    match one(&["site", "relay", "insc", "html"]) {
        Some(t) if t.is_empty() || id_ok(&t) => rec.push(('s', t.to_ascii_lowercase())),
        Some(_) => {}
        // A list of pages inside the message itself: the message is the site.
        None => {
            let map = [&o, &inner].iter().find_map(|o| field(o, "map").cloned());
            if matches!(map, Some(Val::Object(m)) if map_ok(&m)) {
                rec.push(('s', own_id.into()));
            }
        }
    }
    if let Some(t) = one(&["url", "website"]).filter(|t| t.is_empty() || url_ok(t)) {
        rec.push(('u', t));
    }
    if let Some(t) = one(&["address", "rev"]).filter(|t| t.is_empty() || crate::chain::unbase58check(t).is_some_and(|(v, h)| h.len() == 20 && matches!(v, 30 | 22))) {
        rec.push(('a', t));
    }
    match field(&o, "op") {
        Some(Val::Text(t)) => match t.as_str() {
            "reg" | "register" => {
                // Anything but text is a promise nothing can keep.
                let work = |k| field(&o, k).map(|v| if let Val::Text(t) = v { t.clone() } else { String::new() });
                Some(Say::Register { name, rec, work: [work("bitworkc"), work("bitworkr")] })
            }
            "config" | "update" | "upd" => Some(Say::Config { name, rec }),
            _ => None,
        },
        None if !rec.is_empty() => Some(Say::Config { name, rec }),
        _ => None,
    }
}

/// Forgives a comma right before a closing bracket, outside of texts.
fn loose(s: &str) -> String {
    let (mut out, mut quoted, mut skip) = (String::new(), false, false);
    for (i, c) in s.char_indices() {
        if skip {
            skip = false;
        } else if quoted && c == '\\' {
            skip = true;
        } else if c == '"' {
            quoted = !quoted;
        } else if c == ',' && !quoted && s[i + 1..].trim_start().starts_with(['}', ']']) {
            continue;
        }
        out.push(c);
    }
    out
}

fn map_ok(m: &str) -> bool {
    let path = |p: &str| p.starts_with('/') && p.len() <= 256 && !p.chars().any(|c| c.is_whitespace() || c.is_control() || matches!(c, '?' | '#' | '\\')) && !p.split('/').any(|x| x == "." || x == "..");
    object(m).is_some_and(|o| (1..=2000).contains(&o.len()) && o.iter().all(|(k, v)| path(k) && matches!(v, Val::Text(t) if id_ok(t))))
}

/// A promise of work: the transaction's id must start with these digits (`0000` or `0000.8`).
fn worked(rule: &str, txid: &Hash) -> bool {
    let id = crate::chain::hex_rev(txid);
    let (pre, ext) = match rule.split_once('.') { Some((p, e)) => (p, e), None => (rule, "0") };
    let Some(ext) = e_num(ext) else { return false };
    (1..=64).contains(&pre.len()) && id.starts_with(pre) && id[pre.len()..].chars().next().map_or(ext == 0, |c| c.to_digit(16).unwrap() >= ext)
}
fn e_num(s: &str) -> Option<u32> {
    (s.len() <= 2 && !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit())).then(|| s.parse().ok()).flatten().filter(|n| *n < 16)
}

fn hash160(b: &[u8]) -> [u8; 20] {
    ripemd160(&sha256(b))
}

/// The script's own pushes, as they'd lie on the stack.
fn stack(script: &[u8]) -> Option<Vec<Vec<u8>>> {
    pushes_std(script).map(|p| match p {
        Std::Push(d) => Some(d.to_vec()),
        Std::Op(0x4f) => Some(vec![0x81]),
        Std::Op(op @ 0x51..=0x60) => Some(vec![op - 0x50]),
        _ => None,
    }).collect()
}

/// The key that had to sign to spend this input, when its lock starts with a plain signature check.
fn signer(redeem: &[u8]) -> Option<[u8; 20]> {
    match redeem {
        [33, k @ .., ] if k.len() > 33 && k[33] == 0xad => Some(hash160(&k[..33])),
        [65, k @ .., ] if k.len() > 65 && k[65] == 0xad => Some(hash160(&k[..65])),
        _ => None,
    }
}

/// Did the lock fix every byte that was revealed? Then the commit already settled what this Doginal says.
fn fixed(st: &[Vec<u8>]) -> bool {
    let Some((redeem, st)) = st.split_last() else { return false };
    let Some((_, data)) = st.split_last() else { return false };
    if redeem.len() < 35 || redeem[0] != 33 || !matches!(redeem[1], 2 | 3) || redeem[34] != 0xad || data.is_empty() {
        return false;
    }
    let mut want = redeem[..35].to_vec();
    for d in data.iter().rev() {
        match &d[..] {
            [] => want.push(0),
            [n @ 1..=16] => want.push(0x50 + n),
            [0x81] => want.push(0x4f),
            d if d.len() <= 20 => { want.push(d.len() as u8); want.extend(d); }
            d => { want.extend([0xa9, 20]); want.extend(hash160(d)); }
        }
        want.push(0x88);
    }
    want.push(0x51);
    want == *redeem
}

/// Where a transaction is: block height, place in the block, and the script of one of its outputs.
pub trait Find {
    fn find(&mut self, id: &Hash, vout: u32) -> Result<(u32, u32, Vec<u8>), String>;
}

/// Something a block did with a Doginal that can matter to names.
pub struct Move {
    pub tx: usize,
    pub num: u64,
    pub new: bool,
    pub to: Option<Owner>, // None: gone for good
}

pub struct Registry<'a> {
    pub db: &'a Db,
    pub kv: &'a mut Kv,
    pub height: u32,
}

impl Registry<'_> {
    fn name(&self, name: &str) -> Result<Option<Name>, String> {
        self.kv.get(self.db, &name_key(name))?.map(|b| Name::from(&b)).transpose()
    }
    fn set(&mut self, name: &str, old: Option<&Name>, new: &Name) -> Result<(), String> {
        if let Some(o) = old.filter(|o| o.num != new.num) {
            self.kv.put(self.db, key(b'm', &[&o.num.to_be_bytes()]), None)?;
        }
        if let Some(o) = old.filter(|o| o.holder != new.holder) {
            self.kv.put(self.db, held_key(&o.holder, name), None)?;
        }
        if old.is_none_or(|o| o.num != new.num) {
            self.kv.put(self.db, key(b'm', &[&new.num.to_be_bytes()]), Some(name.into()))?;
        }
        if old.is_none_or(|o| o.holder != new.holder) && !new.nobody() {
            self.kv.put(self.db, held_key(&new.holder, name), Some(vec![]))?;
        }
        self.kv.put(self.db, name_key(name), Some(new.bytes()))
    }

    /// Runs one block's names in the order of its transactions. Returns the Doginals to watch from now on.
    pub fn block(&mut self, b: &Block, mut moves: Vec<Move>, find: &mut dyn Find) -> Result<Vec<u64>, String> {
        moves.sort_by_key(|m| (m.tx, m.new)); // what a transaction moves comes before what it says
        let mut watch = vec![];
        for m in moves {
            let to = m.to.unwrap_or(NOBODY);
            if !m.new {
                let Some(name) = self.kv.get(self.db, &key(b'm', &[&m.num.to_be_bytes()]))? else { continue };
                let name = String::from_utf8(name).map_err(|_| "damaged name record")?;
                let old = self.name(&name)?.ok_or("damaged database: missing name")?;
                if old.holder != to {
                    self.set(&name, Some(&old), &Name { holder: to, since: self.height, rec: Records::default(), ..old.clone() })?;
                }
                continue;
            }
            let (t, x) = (&b.txs[m.tx], &b.txs[m.tx].ins[0]);
            let script = &b.raw[x.script.0..x.script.1];
            let id = format!("{}i0", crate::chain::hex_rev(&t.txid));
            let Some(say) = assemble(&[script]).and_then(|c| read(&c.kind, &c.body, &id)) else { continue };
            let st = stack(script).unwrap_or_default();
            let redeem = st.last().cloned().unwrap_or_default();
            // The commit, if it's what it should be: an output locked with exactly this script, at most 30 blocks ago.
            let mut commit = || -> Result<Option<(u32, u32, u32)>, String> {
                let (h, i, lock) = match b.txs[..m.tx].iter().position(|p| p.txid == x.prev) {
                    Some(i) => { let o = b.txs[i].outs.get(x.vout as usize).ok_or("spends a missing output")?; (self.height, i as u32, b.raw[o.script.0..o.script.1].to_vec()) }
                    None => find.find(&x.prev, x.vout)?,
                };
                let want = [&[0xa9, 20][..], &hash160(&redeem), &[0x87]].concat();
                Ok((lock == want && self.height - h.min(self.height) <= WINDOW).then_some((h, i, x.vout)))
            };
            let by_holder = to[0] == b'p' && signer(&redeem).is_some_and(|k| k == to[1..]);
            match say {
                Say::Register { name, rec, work } => {
                    if work.iter().zip([&x.prev, &t.txid]).any(|(w, id)| w.as_ref().is_some_and(|w| !worked(w, id))) {
                        continue;
                    }
                    let place = if fixed(&st) { commit()? } else { None };
                    let rank = place.unwrap_or((self.height, m.tx as u32, 0));
                    let old = self.name(&name)?;
                    if old.as_ref().is_some_and(|o| rank >= o.rank || self.height > o.rank.0 + WINDOW) {
                        continue;
                    }
                    let mut n = Name { num: m.num, rank, holder: to, since: self.height, rec: Records::default() };
                    if !rec.is_empty() && by_holder && (place.is_some() || commit()?.is_some()) {
                        note(&mut n.rec, rec);
                    }
                    self.set(&name, old.as_ref(), &n)?;
                    watch.push(m.num);
                }
                Say::Config { name, rec } => {
                    let Some(old) = self.name(&name)?.filter(|o| o.holder == to && by_holder) else { continue };
                    if commit()?.is_some() {
                        let mut n = old.clone();
                        note(&mut n.rec, rec);
                        self.set(&name, Some(&old), &n)?;
                    }
                }
            }
        }
        Ok(watch)
    }
}

fn note(r: &mut Records, rec: Vec<(char, String)>) {
    for (k, v) in rec {
        *(match k { 's' => &mut r.site, 'u' => &mut r.url, _ => &mut r.pay }) = v;
    }
}

fn ripemd160(msg: &[u8]) -> [u8; 20] {
    const R: [[u8; 80]; 2] = [
        [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 7, 4, 13, 1, 10, 6, 15, 3, 12, 0, 9, 5, 2, 14, 11, 8, 3, 10, 14, 4, 9, 15, 8, 1, 2, 7, 0, 6, 13, 11, 5, 12, 1, 9, 11, 10, 0, 8, 12, 4, 13, 3, 7, 15, 14, 5, 6, 2, 4, 0, 5, 9, 7, 12, 2, 10, 14, 1, 3, 8, 11, 6, 15, 13],
        [5, 14, 7, 0, 9, 2, 11, 4, 13, 6, 15, 8, 1, 10, 3, 12, 6, 11, 3, 7, 0, 13, 5, 10, 14, 15, 8, 12, 4, 9, 1, 2, 15, 5, 1, 3, 7, 14, 6, 9, 11, 8, 12, 2, 10, 0, 4, 13, 8, 6, 4, 1, 3, 11, 15, 0, 5, 12, 2, 13, 9, 7, 10, 14, 12, 15, 10, 4, 1, 5, 8, 7, 6, 2, 13, 14, 0, 3, 9, 11]];
    const S: [[u8; 80]; 2] = [
        [11, 14, 15, 12, 5, 8, 7, 9, 11, 13, 14, 15, 6, 7, 9, 8, 7, 6, 8, 13, 11, 9, 7, 15, 7, 12, 15, 9, 11, 7, 13, 12, 11, 13, 6, 7, 14, 9, 13, 15, 14, 8, 13, 6, 5, 12, 7, 5, 11, 12, 14, 15, 14, 15, 9, 8, 9, 14, 5, 6, 8, 6, 5, 12, 9, 15, 5, 11, 6, 8, 13, 12, 5, 12, 13, 14, 11, 8, 5, 6],
        [8, 9, 9, 11, 13, 15, 15, 5, 7, 7, 8, 11, 14, 14, 12, 6, 9, 13, 15, 7, 12, 8, 9, 11, 7, 7, 12, 7, 6, 15, 13, 11, 9, 7, 15, 11, 8, 6, 6, 14, 12, 13, 5, 14, 13, 13, 7, 5, 15, 5, 8, 11, 14, 14, 6, 14, 6, 9, 12, 9, 12, 5, 15, 8, 8, 5, 12, 9, 12, 5, 14, 6, 8, 13, 6, 5, 15, 13, 11, 11]];
    const K: [[u32; 5]; 2] = [[0, 0x5a827999, 0x6ed9eba1, 0x8f1bbcdc, 0xa953fd4e], [0x50a28be6, 0x5c4dd124, 0x6d703ef3, 0x7a6d76e9, 0]];
    let f = |j: usize, x: u32, y: u32, z: u32| match j { 0 => x ^ y ^ z, 1 => x & y | !x & z, 2 => (x | !y) ^ z, 3 => x & z | y & !z, _ => x ^ (y | !z) };
    let mut h = [0x67452301u32, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0];
    let mut m = msg.to_vec();
    m.push(0x80);
    m.resize(m.len().next_multiple_of(64) + if m.len() % 64 > 56 || m.len() % 64 == 0 { 64 } else { 0 }, 0);
    let at = m.len() - 8;
    m[at..].copy_from_slice(&(msg.len() as u64 * 8).to_le_bytes());
    for c in m.chunks_exact(64) {
        let x: Vec<u32> = c.chunks_exact(4).map(|b| u32::from_le_bytes(b.try_into().unwrap())).collect();
        let mut v = [h, h];
        for (side, v) in v.iter_mut().enumerate() {
            for i in 0..80 {
                let j = i / 16;
                let g = f(if side == 0 { j } else { 4 - j }, v[1], v[2], v[3]);
                let t = v[0].wrapping_add(g).wrapping_add(x[R[side][i] as usize]).wrapping_add(K[side][j]).rotate_left(S[side][i] as u32).wrapping_add(v[4]);
                *v = [v[4], t, v[1], v[2].rotate_left(10), v[3]];
            }
        }
        let [a, b] = v;
        h = [h[1].wrapping_add(a[2]).wrapping_add(b[3]), h[2].wrapping_add(a[3]).wrapping_add(b[4]), h[3].wrapping_add(a[4]).wrapping_add(b[0]),
            h[4].wrapping_add(a[0]).wrapping_add(b[1]), h[0].wrapping_add(a[1]).wrapping_add(b[2])];
    }
    let mut o = [0; 20];
    h.iter().enumerate().for_each(|(i, w)| o[i * 4..i * 4 + 4].copy_from_slice(&w.to_le_bytes()));
    o
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ripemd160_known_answers() {
        let hex = |b: [u8; 20]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
        assert_eq!(hex(ripemd160(b"")), "9c1185a5c5e9fc54612808977ee8f548b2258d31");
        assert_eq!(hex(ripemd160(b"abc")), "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc");
        assert_eq!(hex(ripemd160(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq")), "12a053384a9c0c88e405a06c27dcf49ada62eb2b");
        assert_eq!(hex(ripemd160(&b"1234567890".repeat(8))), "9b752e45573d4b39f4dbd3323cab82bf63326bfb");
    }

    #[test]
    fn names_and_messages() {
        for (s, w) in [("Maria.DOGE", "maria.doge"), ("ｍaria.doge", "maria.doge"), ("a-1.dogecoin", "a-1.dogecoin"), ("www.doge", "www.doge")] {
            assert_eq!(normal(s).as_deref(), Some(w));
        }
        for s in ["maria", ".doge", "a.b.doge", "-a.doge", "a-.doge", "a_b.doge", "a.dogee", "a.doge.", "é.doge", "jоn.doge", "a b.doge", "a.eth", &format!("{}.doge", "a".repeat(64))] {
            assert_eq!(normal(s), None, "{s}");
        }
        let id = "ab".repeat(32) + "i0";
        let r = |s: &str| read(b"text/plain;charset=utf-8", s.as_bytes(), &id);
        let reg = |n: &str| Some(Say::Register { name: n.into(), rec: vec![], work: [None, None] });
        assert_eq!(r(" maria.doge and more"), reg("maria.doge"));
        assert_eq!(r("{\"p\":\"dns\",\"op\":\"reg\",\"name\":\"maria.doge\",}"), reg("maria.doge"));
        assert_eq!(read(b"image/png", b"maria.doge", &id), None);
        for s in ["{\"p\":\"dns\",\"op\":\"transfer\",\"name\":\"maria.doge\"}", "{\"p\":\"dns\",\"name\":\"maria.doge\"}", "{\"p\":\"sns\",\"op\":\"reg\",\"name\":\"maria.doge\"}", "DNS1|reg|maria.doge|D", "{\"p\":\"dns\",\"op\":5,\"name\":\"maria.doge\",\"url\":\"https://a\"}"] {
            assert_eq!(r(s), None, "{s}");
        }
        assert_eq!(r(&format!("{{\"p\":\"dns\",\"op\":\"config\",\"name\":\"maria.doge\",\"site\":\"{id}\",\"url\":\"ftp://x\"}}")), Some(Say::Config { name: "maria.doge".into(), rec: vec![('s', id.clone())] }));
        assert_eq!(r(&"{\"p\":\"dns\",\"name\":\"maria.doge\",\"map\":{\"/\":\"{id}\"}}".replace("{id}", &id)), Some(Say::Config { name: "maria.doge".into(), rec: vec![('s', id.clone())] }));
        assert_eq!(r("{\"p\":\"dns\",\"op\":\"upd\",\"name\":\"maria.doge\",\"site\":\"\",\"address\":\"nope\"}"), Some(Say::Config { name: "maria.doge".into(), rec: vec![('s', String::new())] }));
    }

    #[test]
    fn promised_work() {
        let id = crate::chain::hash_from_hex("0000a7f3c1e5d2b4a69788716253443526170899aabbccddeeff001122334455").unwrap();
        for (r, w) in [("0000", true), ("0000.10", true), ("0000.11", false), ("0000a7", true), ("00000", false), ("0000.0", true), ("0000.8", true), ("0000.16", false), ("ABCD", false), ("00g0", false), ("00.1.2", false), ("", false)] {
            assert_eq!(worked(r, &id), w, "{r}");
        }
    }

    #[test]
    fn a_lock_that_fixes_the_bytes_is_told_apart() {
        // From the standard's own test data: the key is 02 followed by 32 bytes of 11.
        let key = [&[2u8][..], &[0x11; 32]].concat();
        let data: Vec<Vec<u8>> = vec![b"ord".to_vec(), vec![1], b"text/plain".to_vec(), vec![], b"a-much-longer-name-than-20.doge".to_vec()];
        let mut lock = [&[33u8][..], &key, &[0xad]].concat();
        lock.extend([&[0xa9, 20][..], &hash160(&data[4]), &[0x88, 0, 0x88, 10]].concat());
        lock.extend(b"text/plain\x88\x51\x88\x03ord\x88\x51");
        let st = |d: &[Vec<u8>], l: &[u8]| [d, &[b"sig".to_vec(), l.to_vec()]].concat();
        assert!(fixed(&st(&data, &lock)));
        let mut other = data.clone();
        other[4][0] = b'b';
        assert!(!fixed(&st(&other, &lock)));
        let drops = [&[33u8][..], &key, &[0xad, 0x75, 0x75, 0x75, 0x75, 0x75, 0x51]].concat();
        assert!(!fixed(&st(&data, &drops)) && signer(&drops) == Some(hash160(&key)) && signer(&[0x51]).is_none() && !fixed(&[]));
    }
}
