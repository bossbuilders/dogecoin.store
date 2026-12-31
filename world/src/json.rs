//! Strict JSON for ÐAWG Protocol records, and the canonical form that signatures cover.
//!
//! Two nodes must never read the same inscription differently, so anything with more than one reasonable reading is
//! refused: fractions and exponents (no floating point anywhere in the engine), integers beyond JavaScript's safe range,
//! repeated keys, lone surrogates, control characters and nesting deeper than 32.
//!
//! The canonical form is exactly what ÐWallet's `canon()` produces in JavaScript: keys sorted (by UTF-16 code units, as
//! `Array.prototype.sort` does), no spaces, strings escaped as `JSON.stringify` escapes them.

use std::cmp::Ordering;

pub const MAX_SAFE: i64 = 9_007_199_254_740_991; // 2^53 - 1

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    Arr(Vec<Value>),
    Obj(Vec<(String, Value)>),
}

impl Value {
    pub fn get(&self, k: &str) -> Option<&Value> {
        match self {
            Value::Obj(m) => m.iter().find(|(n, _)| n == k).map(|(_, v)| v),
            _ => None,
        }
    }
    pub fn str(&self, k: &str) -> Option<&str> {
        match self.get(k) {
            Some(Value::Str(s)) => Some(s),
            _ => None,
        }
    }
    pub fn int(&self, k: &str) -> Option<i64> {
        match self.get(k) {
            Some(Value::Int(i)) => Some(*i),
            _ => None,
        }
    }
    pub fn arr(&self, k: &str) -> Option<&[Value]> {
        match self.get(k) {
            Some(Value::Arr(a)) => Some(a),
            _ => None,
        }
    }
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(s) => Some(s),
            _ => None,
        }
    }
    pub fn as_int(&self) -> Option<i64> {
        match self {
            Value::Int(i) => Some(*i),
            _ => None,
        }
    }
    /// The same object without one key (used to take the signature out before checking it).
    pub fn without(&self, k: &str) -> Value {
        match self {
            Value::Obj(m) => Value::Obj(m.iter().filter(|(n, _)| n != k).cloned().collect()),
            v => v.clone(),
        }
    }
    pub fn keys(&self) -> Vec<&str> {
        match self {
            Value::Obj(m) => m.iter().map(|(k, _)| k.as_str()).collect(),
            _ => vec![],
        }
    }
}

pub fn obj(pairs: Vec<(&str, Value)>) -> Value {
    Value::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}

pub fn s(v: &str) -> Value {
    Value::Str(v.to_string())
}

// ---------- parsing ----------
pub fn parse(text: &str) -> Result<Value, String> {
    let mut p = Parser { b: text.as_bytes(), i: 0 };
    p.ws();
    let v = p.value(32)?;
    p.ws();
    if p.i != p.b.len() {
        return Err("extra text after the JSON value".into());
    }
    Ok(v)
}

struct Parser<'a> {
    b: &'a [u8],
    i: usize,
}

impl Parser<'_> {
    fn ws(&mut self) {
        while matches!(self.b.get(self.i), Some(b' ' | b'\n' | b'\t' | b'\r')) {
            self.i += 1;
        }
    }
    fn peek(&self) -> Option<u8> {
        self.b.get(self.i).copied()
    }
    fn lit(&mut self, w: &str, v: Value) -> Result<Value, String> {
        if self.b[self.i..].starts_with(w.as_bytes()) {
            self.i += w.len();
            Ok(v)
        } else {
            Err("not JSON".into())
        }
    }
    fn value(&mut self, depth: u32) -> Result<Value, String> {
        if depth == 0 {
            return Err("nested too deeply".into());
        }
        match self.peek() {
            Some(b'{') => self.object(depth),
            Some(b'[') => self.array(depth),
            Some(b'"') => Ok(Value::Str(self.string()?)),
            Some(b't') => self.lit("true", Value::Bool(true)),
            Some(b'f') => self.lit("false", Value::Bool(false)),
            Some(b'n') => self.lit("null", Value::Null),
            Some(b'-' | b'0'..=b'9') => self.number(),
            _ => Err("not JSON".into()),
        }
    }
    fn object(&mut self, depth: u32) -> Result<Value, String> {
        self.i += 1;
        let mut m: Vec<(String, Value)> = vec![];
        self.ws();
        if self.peek() == Some(b'}') {
            self.i += 1;
            return Ok(Value::Obj(m));
        }
        loop {
            self.ws();
            if self.peek() != Some(b'"') {
                return Err("object keys must be strings".into());
            }
            let k = self.string()?;
            if m.iter().any(|(n, _)| *n == k) {
                return Err(format!("the key {k:?} appears twice"));
            }
            self.ws();
            if self.peek() != Some(b':') {
                return Err("missing ':'".into());
            }
            self.i += 1;
            self.ws();
            let v = self.value(depth - 1)?;
            m.push((k, v));
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(Value::Obj(m));
                }
                _ => return Err("missing ',' or '}'".into()),
            }
        }
    }
    fn array(&mut self, depth: u32) -> Result<Value, String> {
        self.i += 1;
        let mut a = vec![];
        self.ws();
        if self.peek() == Some(b']') {
            self.i += 1;
            return Ok(Value::Arr(a));
        }
        loop {
            self.ws();
            a.push(self.value(depth - 1)?);
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(Value::Arr(a));
                }
                _ => return Err("missing ',' or ']'".into()),
            }
        }
    }
    fn number(&mut self) -> Result<Value, String> {
        let start = self.i;
        if self.peek() == Some(b'-') {
            self.i += 1;
        }
        let digits = self.i;
        while matches!(self.peek(), Some(b'0'..=b'9')) {
            self.i += 1;
        }
        let d = &self.b[digits..self.i];
        if d.is_empty() || (d.len() > 1 && d[0] == b'0') {
            return Err("not a number".into());
        }
        if matches!(self.peek(), Some(b'.' | b'e' | b'E')) {
            return Err("only whole numbers are allowed".into());
        }
        if d.len() > 16 {
            return Err("number too large".into());
        }
        let n: i64 = std::str::from_utf8(&self.b[start..self.i]).unwrap().parse().map_err(|_| "not a number")?;
        if n.abs() > MAX_SAFE {
            return Err("number too large".into());
        }
        Ok(Value::Int(n))
    }
    fn hex4(&mut self) -> Result<u32, String> {
        let h = self.b.get(self.i..self.i + 4).ok_or("bad escape")?;
        let s = std::str::from_utf8(h).map_err(|_| "bad escape")?;
        if !s.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err("bad escape".into());
        }
        self.i += 4;
        Ok(u32::from_str_radix(s, 16).unwrap())
    }
    fn string(&mut self) -> Result<String, String> {
        self.i += 1;
        let mut out = String::new();
        loop {
            let c = self.peek().ok_or("unfinished string")?;
            match c {
                b'"' => {
                    self.i += 1;
                    return Ok(out);
                }
                b'\\' => {
                    self.i += 1;
                    let e = self.peek().ok_or("unfinished string")?;
                    self.i += 1;
                    match e {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let u = self.hex4()?;
                            let ch = if (0xD800..0xDC00).contains(&u) {
                                if self.b.get(self.i..self.i + 2) != Some(b"\\u") {
                                    return Err("lone surrogate".into());
                                }
                                self.i += 2;
                                let lo = self.hex4()?;
                                if !(0xDC00..0xE000).contains(&lo) {
                                    return Err("lone surrogate".into());
                                }
                                0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00)
                            } else if (0xDC00..0xE000).contains(&u) {
                                return Err("lone surrogate".into());
                            } else {
                                u
                            };
                            out.push(char::from_u32(ch).ok_or("bad escape")?);
                        }
                        _ => return Err("bad escape".into()),
                    }
                }
                0..=0x1f => return Err("control character in a string".into()),
                _ => {
                    // copy one UTF-8 character
                    let rest = std::str::from_utf8(&self.b[self.i..]).map_err(|_| "not UTF-8")?;
                    let ch = rest.chars().next().unwrap();
                    out.push(ch);
                    self.i += ch.len_utf8();
                }
            }
        }
    }
}

// ---------- canonical form ----------
fn utf16_cmp(a: &str, b: &str) -> Ordering {
    a.encode_utf16().cmp(b.encode_utf16())
}

pub fn quote(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

pub fn canon(v: &Value) -> String {
    let mut out = String::new();
    write(v, &mut out);
    out
}

fn write(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(i) => out.push_str(&i.to_string()),
        Value::Str(s) => quote(s, out),
        Value::Arr(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write(x, out);
            }
            out.push(']');
        }
        Value::Obj(m) => {
            let mut keys: Vec<&(String, Value)> = m.iter().collect();
            keys.sort_by(|a, b| utf16_cmp(&a.0, &b.0));
            out.push('{');
            for (i, (k, x)) in keys.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                quote(k, out);
                out.push(':');
                write(x, out);
            }
            out.push('}');
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_and_canonical() {
        let v = parse(r#" {"b":1, "a":[true,null,"x\u00e9\ud83d\ude00"], "c":{"z":-3,"y":"\n"}} "#).unwrap();
        assert_eq!(canon(&v), "{\"a\":[true,null,\"xé😀\"],\"b\":1,\"c\":{\"y\":\"\\n\",\"z\":-3}}");
        for bad in ["{\"a\":1,\"a\":2}", "1.5", "1e3", "01", "9007199254740992", "\"\\ud800\"", "{\"a\":1}x", "\"a\u{1}\"", "[1,]", "{'a':1}"] {
            assert!(parse(bad).is_err(), "{bad} should be refused");
        }
        assert_eq!(parse("-9007199254740991").unwrap(), Value::Int(-MAX_SAFE));
        assert_eq!(canon(&parse("\"\\u001f\\u007f\"").unwrap()), "\"\\u001f\u{7f}\"");
        let deep = "[".repeat(40) + &"]".repeat(40);
        assert!(parse(&deep).is_err());
    }
}
