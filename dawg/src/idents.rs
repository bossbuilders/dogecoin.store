//! ÐSocial's recovery records: who brings an identity back, and which wallet it has moved to (dsocial/spec/DSOCIAL-1.md, section 4).
//!
//! A record is a Doginal whose whole content is {"p":"dsocial","rec":<the signed record>}, in one part or several.
//! ÐAWG keeps the ones shaped like a record, by identity and in chain order. It does not check signatures: whoever asks must,
//! because the answer has to hold even if this ÐAWG is lying. Where the Doginal goes afterwards doesn't matter.
//!
//! Records count from block FIRST_RECORD on. So a data folder that had not passed that block when ÐAWG learned to read them
//! has them all.
use crate::chain::Hash;
use crate::json::{field, object, Val};
use crate::tokens::{key, Rd, W};

pub const FIRST_RECORD: u32 = 6_580_000;
pub const MAX_RECORD: usize = 32_768;
const OPEN: &[u8] = b"{\"p\":\"dsocial\",\"rec\":{";
const MAX_BODY: usize = MAX_RECORD + OPEN.len();

// r height tx          a record                  i identity height tx  the same, by identity
// q txid               what an unfinished one says so far
pub type Ident = [u8; 20];

pub fn ident(s: &str) -> Option<Ident> {
    let h = s.strip_prefix("ds1").filter(|h| h.len() == 40 && h.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f')))?;
    crate::chain::unhex(h).ok()?.try_into().ok()
}

pub fn part_key(txid: &Hash) -> Vec<u8> {
    key(b'q', &[txid])
}
pub fn record_key(height: u32, tx: u32) -> Vec<u8> {
    key(b'r', &[&height.to_be_bytes(), &tx.to_be_bytes()])
}
pub fn by_key(id: &Ident, height: u32, tx: u32) -> Vec<u8> {
    key(b'i', &[id, &height.to_be_bytes(), &tx.to_be_bytes()])
}

/// Could this still become a record? Asked of the first part, which must hold the opening words.
pub fn may_be(body: &[u8]) -> bool {
    body.starts_with(OPEN) && body.len() <= MAX_BODY
}

/// The identity a finished body speaks about, and the record exactly as it was written.
pub fn read(body: &[u8]) -> Option<(Ident, &str)> {
    if !may_be(body) {
        return None;
    }
    let s = std::str::from_utf8(body).ok()?;
    let rec = s[OPEN.len() - 1..].strip_suffix('}')?;
    let o = object(rec).filter(|_| rec.ends_with('}') && rec.len() <= MAX_RECORD)?;
    let text = |k| match field(&o, k) { Some(Val::Text(t)) => Some(t.as_str()), _ => None };
    matches!(text("action")?, "social.id.recovery" | "social.id.rotate" | "social.id.recover").then_some(())?;
    Some((ident(text("id")?)?, rec))
}

pub struct Kept {
    pub id: Ident,
    pub made: Hash, // the transaction in its Doginal's id
    pub rec: String,
}

impl Kept {
    pub fn bytes(id: &Ident, made: &Hash, rec: &str) -> Vec<u8> {
        let mut w = W(vec![]);
        w.b(id).b(made).b(rec.as_bytes());
        w.0
    }
    pub fn from(b: &[u8]) -> Result<Kept, String> {
        let bad = || "damaged record".to_string();
        let mut r = Rd(b);
        Ok(Kept { id: r.b()?.try_into().map_err(|_| bad())?, made: r.b()?.try_into().map_err(|_| bad())?, rec: String::from_utf8(r.b()?).map_err(|_| bad())? })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_whole_records_are_read() {
        let id = format!("ds1{}", "ab".repeat(20));
        let rec = format!("{{\"action\":\"social.id.rotate\",\"id\":\"{id}\"}}");
        let whole = format!("{{\"p\":\"dsocial\",\"rec\":{rec}}}");
        assert_eq!(read(whole.as_bytes()), Some(([0xab; 20], &rec[..])));
        let long = |n: usize| whole.replace("\"id\"", &format!("\"x\":\"{}\",\"id\"", "y".repeat(n)));
        let room = MAX_RECORD - rec.len() - "\"x\":\"\",".len();
        assert!(read(long(room).as_bytes()).is_some() && read(long(room + 1).as_bytes()).is_none());
        for s in [
            format!("{whole}\n"), format!(" {whole}"), format!("{whole}}}"), whole[..whole.len() - 1].into(), whole.replace("\"p\"", "\"p\" "),
            whole.replace("id.rotate", "device.add"), whole.replace("ds1a", "ds1A"), whole.replace("ds1a", "ds1"), whole.replace("dsocial", "dns"),
            format!("{{\"p\":\"dsocial\",\"rec\":{rec},\"x\":{{}}}}"), format!("{{\"p\":\"dsocial\",\"rec\":{rec} }}"), rec.clone(), String::new(),
        ] {
            assert_eq!(read(s.as_bytes()), None, "{s}");
        }
        let mut bytes = long(3).into_bytes();
        let at = bytes.iter().position(|b| *b == b'y').unwrap();
        bytes[at] = 0xff;
        assert_eq!(read(&bytes), None);
        let k = Kept::from(&Kept::bytes(&[7; 20], &[9; 32], &rec)).unwrap();
        assert_eq!((k.id, k.made, k.rec), ([7; 20], [9; 32], rec));
    }
}
