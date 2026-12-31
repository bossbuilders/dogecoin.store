//! Reads token messages as strictly as the reference indexer does (serde_json's rules). A message one indexer accepts and
//! another refuses would mean different balances, so "close enough" isn't good enough here.

#[derive(Debug, PartialEq, Clone)]
pub enum Val {
    Text(String),
    Null,
    /// A nested object, as written.
    Object(String),
    Other,
}

struct P<'a> {
    b: &'a [u8],
    i: usize,
}

/// The fields of a JSON object, the last one winning when a name is repeated. None for anything that isn't valid JSON or
/// isn't an object. Nested values are checked but not taken apart.
pub fn object(s: &str) -> Option<Vec<(String, Val)>> {
    let mut p = P { b: s.as_bytes(), i: 0 };
    p.ws();
    if p.b.get(p.i) != Some(&b'{') {
        return None;
    }
    let mut out = vec![];
    p.members(&mut Some(&mut out), 127)?;
    p.ws();
    (p.i == p.b.len()).then_some(out)
}

pub fn field<'a>(o: &'a [(String, Val)], k: &str) -> Option<&'a Val> {
    o.iter().rev().find(|(n, _)| n == k).map(|(_, v)| v)
}

impl P<'_> {
    fn ws(&mut self) {
        while matches!(self.b.get(self.i), Some(b' ' | b'\n' | b'\t' | b'\r')) {
            self.i += 1;
        }
    }
    fn eat(&mut self, c: u8) -> Option<()> {
        (self.b.get(self.i) == Some(&c)).then(|| self.i += 1)
    }
    fn members(&mut self, out: &mut Option<&mut Vec<(String, Val)>>, depth: u32) -> Option<()> {
        self.eat(b'{')?;
        self.ws();
        if self.eat(b'}').is_some() {
            return Some(());
        }
        loop {
            self.ws();
            let k = self.string()?;
            self.ws();
            self.eat(b':')?;
            let v = self.value(depth)?;
            if let Some(o) = out {
                o.push((k, v));
            }
            self.ws();
            if self.eat(b'}').is_some() {
                return Some(());
            }
            self.eat(b',')?;
        }
    }
    fn value(&mut self, depth: u32) -> Option<Val> {
        self.ws();
        match *self.b.get(self.i)? {
            b'"' => return self.string().map(Val::Text),
            b'{' => {
                let from = self.i;
                self.members(&mut None, depth.checked_sub(1).filter(|d| *d > 0)?)?;
                return Some(Val::Object(std::str::from_utf8(&self.b[from..self.i]).ok()?.into()));
            }
            b'[' => {
                let depth = depth.checked_sub(1).filter(|d| *d > 0)?;
                self.i += 1;
                self.ws();
                if self.eat(b']').is_none() {
                    loop {
                        self.value(depth)?;
                        self.ws();
                        if self.eat(b']').is_some() {
                            break;
                        }
                        self.eat(b',')?;
                    }
                }
            }
            b'-' | b'0'..=b'9' => self.number()?,
            _ => {
                for (w, v) in [("null", Val::Null), ("true", Val::Other), ("false", Val::Other)] {
                    if self.b[self.i..].starts_with(w.as_bytes()) {
                        self.i += w.len();
                        return Some(v);
                    }
                }
                return None;
            }
        }
        Some(Val::Other)
    }
    fn digits(&mut self) -> Option<()> {
        let s = self.i;
        while matches!(self.b.get(self.i), Some(b'0'..=b'9')) {
            self.i += 1;
        }
        (self.i > s).then_some(())
    }
    fn number(&mut self) -> Option<()> {
        let s = self.i;
        let _ = self.eat(b'-');
        if self.eat(b'0').is_none() {
            self.digits()?;
        }
        if self.eat(b'.').is_some() {
            self.digits()?;
        }
        if matches!(self.b.get(self.i), Some(b'e' | b'E')) {
            self.i += 1;
            if matches!(self.b.get(self.i), Some(b'+' | b'-')) {
                self.i += 1;
            }
            self.digits()?;
        }
        // Too large for a number is an error too.
        std::str::from_utf8(&self.b[s..self.i]).ok()?.parse::<f64>().ok().filter(|f| f.is_finite()).map(|_| ())
    }
    fn hex4(&mut self) -> Option<u32> {
        let h = self.b.get(self.i..self.i + 4)?;
        if !h.iter().all(u8::is_ascii_hexdigit) {
            return None;
        }
        self.i += 4;
        u32::from_str_radix(std::str::from_utf8(h).ok()?, 16).ok()
    }
    fn string(&mut self) -> Option<String> {
        self.eat(b'"')?;
        let mut out = vec![];
        loop {
            let c = *self.b.get(self.i)?;
            self.i += 1;
            match c {
                b'"' => return String::from_utf8(out).ok(),
                0..=31 => return None,
                b'\\' => {
                    let e = *self.b.get(self.i)?;
                    self.i += 1;
                    let ch = match e {
                        b'"' | b'\\' | b'/' => e as char,
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let a = self.hex4()?;
                            let n = if (0xd800..0xdc00).contains(&a) {
                                self.eat(b'\\')?;
                                self.eat(b'u')?;
                                let b = self.hex4().filter(|b| (0xdc00..0xe000).contains(b))?;
                                0x10000 + ((a - 0xd800) << 10) + (b - 0xdc00)
                            } else {
                                a
                            };
                            char::from_u32(n)?
                        }
                        _ => return None,
                    };
                    out.extend(ch.encode_utf8(&mut [0; 4]).bytes());
                }
                c => out.push(c),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_and_refuses_like_serde_json() {
        for ok in ["{}", " {\"a\" : 1 }\n", "{\"a\":[1,2.5,-0,1e5,{\"b\":null}]}", "{\"a\":\"\\u0041\\ud83d\\ude00\\/\"}"] {
            assert!(object(ok).is_some(), "{ok}");
        }
        for bad in ["", "[]", "\"p\"", "{\"a\":1,}", "{a:1}", "{\"a\":01}", "{\"a\":1.}", "{\"a\":.5}", "{\"a\":+1}", "{\"a\":1e999}", "{\"a\":nul}", "{\"a\":\"\t\"}",
            "{\"a\":\"\\ud83d\"}", "{\"a\":\"\\udc00\"}", "{\"a\":\"\\x\"}", "{\"a\":1} x", "\u{feff}{}", "{\"a\":\"\\u00g0\"}", "{'a':1}", "{\"a\":\"\\u+123\"}"] {
            assert!(object(bad).is_none(), "{bad}");
        }
        let o = object("{\"a\":\"1\",\"a\":\"2\"}").unwrap();
        assert_eq!(field(&o, "a"), Some(&Val::Text("2".into())));
        let deep = |n: usize| format!("{{\"a\":{}{}}}", "[".repeat(n), "]".repeat(n));
        assert!(object(&deep(126)).is_some() && object(&deep(127)).is_none());
    }
}
