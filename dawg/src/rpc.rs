//! Talks to your own Dogecoin Core on this computer. The login is read from dogecoin.conf and never printed.
use crate::chain::{hash_from_hex, hex_rev, unhex, Hash};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::time::Duration;

#[derive(Debug, Clone, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Num(String),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}

impl J {
    pub fn get(&self, k: &str) -> &J {
        match self {
            J::Obj(o) => o.iter().find(|(n, _)| n == k).map_or(&J::Null, |(_, v)| v),
            _ => &J::Null,
        }
    }
    pub fn str(&self) -> Option<&str> {
        if let J::Str(s) = self { Some(s) } else { None }
    }
    pub fn int(&self) -> Option<i64> {
        if let J::Num(s) = self { s.parse().ok() } else { None }
    }
    pub fn parse(s: &str) -> Result<J, String> {
        let b = s.as_bytes();
        let mut i = 0;
        let v = value(s, b, &mut i, 0)?;
        ws(b, &mut i);
        if i == b.len() { Ok(v) } else { Err("bad JSON".into()) }
    }
}

fn ws(b: &[u8], i: &mut usize) {
    while b.get(*i).is_some_and(|c| c.is_ascii_whitespace()) {
        *i += 1;
    }
}

fn value(s: &str, b: &[u8], i: &mut usize, depth: u32) -> Result<J, String> {
    let bad = || "bad JSON".to_string();
    if depth > 64 {
        return Err(bad());
    }
    ws(b, i);
    match b.get(*i).ok_or_else(bad)? {
        b'"' => string(s, b, i).map(J::Str),
        open @ (b'[' | b'{') => {
            let obj = *open == b'{';
            let close = if obj { b'}' } else { b']' };
            *i += 1;
            let (mut a, mut o) = (Vec::new(), Vec::new());
            ws(b, i);
            if b.get(*i) == Some(&close) {
                *i += 1;
            } else {
                loop {
                    if obj {
                        ws(b, i);
                        if b.get(*i) != Some(&b'"') {
                            return Err(bad());
                        }
                        let k = string(s, b, i)?;
                        ws(b, i);
                        if b.get(*i) != Some(&b':') {
                            return Err(bad());
                        }
                        *i += 1;
                        o.push((k, value(s, b, i, depth + 1)?));
                    } else {
                        a.push(value(s, b, i, depth + 1)?);
                    }
                    ws(b, i);
                    let c = *b.get(*i).ok_or_else(bad)?;
                    *i += 1;
                    if c == close {
                        break;
                    }
                    if c != b',' {
                        return Err(bad());
                    }
                }
            }
            Ok(if obj { J::Obj(o) } else { J::Arr(a) })
        }
        _ => {
            let st = *i;
            while b.get(*i).is_some_and(|c| c.is_ascii_alphanumeric() || b"+-.".contains(c)) {
                *i += 1;
            }
            match &s[st..*i] {
                "null" => Ok(J::Null),
                "true" => Ok(J::Bool(true)),
                "false" => Ok(J::Bool(false)),
                n if n.parse::<f64>().is_ok() => Ok(J::Num(n.into())),
                _ => Err(bad()),
            }
        }
    }
}

fn string(s: &str, b: &[u8], i: &mut usize) -> Result<String, String> {
    let bad = || "bad JSON".to_string();
    *i += 1;
    let mut out = String::new();
    loop {
        let st = *i;
        while !matches!(b.get(*i).ok_or_else(bad)?, b'"' | b'\\') {
            *i += 1;
        }
        out.push_str(&s[st..*i]);
        *i += 1;
        if b[*i - 1] == b'"' {
            return Ok(out);
        }
        let c = *b.get(*i).ok_or_else(bad)?;
        *i += 1;
        out.push(match c {
            b'n' => '\n', b't' => '\t', b'r' => '\r', b'b' => '\u{8}', b'f' => '\u{c}',
            b'"' | b'\\' | b'/' => c as char,
            b'u' => {
                let h = b.get(*i..*i + 4).and_then(|h| std::str::from_utf8(h).ok()).ok_or_else(bad)?;
                *i += 4;
                char::from_u32(u32::from_str_radix(h, 16).map_err(|_| bad())?).unwrap_or('\u{fffd}')
            }
            _ => return Err(bad()),
        });
    }
}

/// Text made safe to put in a JSON answer, quotes included.
pub fn q(s: &str) -> String {
    let mut o = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            c if (c as u32) < 32 || c as u32 == 127 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

#[derive(Clone)]
pub struct Conf {
    pub host: String,
    /// Where Core keeps its block files.
    pub blocks: std::path::PathBuf,
    auth: String,
}

fn b64(d: &[u8]) -> String {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    d.chunks(3).flat_map(|c| {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        (0..4).map(move |i| if i > c.len() { '=' } else { A[(n >> (18 - 6 * i) & 63) as usize] as char })
    }).collect()
}

impl Conf {
    pub fn read(path: &str) -> Result<Conf, String> {
        let t = std::fs::read_to_string(path).map_err(|e| format!("can't read {path}: {e}"))?;
        let get = |k: &str| {
            t.lines().map(|l| l.split('#').next().unwrap()).filter_map(|l| l.split_once('='))
                .filter(|(n, _)| n.trim() == k).map(|(_, v)| v.trim().to_string()).last()
        };
        let login = match (get("rpcuser"), get("rpcpassword")) {
            (Some(u), Some(p)) => format!("{u}:{p}"),
            _ => {
                let c = std::path::Path::new(path).with_file_name(".cookie");
                std::fs::read_to_string(c).map_err(|_| format!("no rpcuser and rpcpassword in {path}, and no .cookie file next to it"))?.trim().to_string()
            }
        };
        // Only ever this computer: Core's connection isn't encrypted.
        let dir = get("datadir").map(std::path::PathBuf::from).or_else(|| std::path::Path::new(path).parent().map(|p| p.into())).unwrap_or_default();
        Ok(Conf { blocks: dir.join("blocks"), host: format!("127.0.0.1:{}", get("rpcport").unwrap_or("22555".into())), auth: b64(login.as_bytes()) })
    }
}

pub struct Rpc {
    conf: Conf,
    conn: Option<BufReader<TcpStream>>,
}

#[derive(Debug)]
pub enum E {
    /// Core answered, and the answer is an error (its code).
    Core(i64, String),
    /// No usable answer: try again later, never treat it as a "no".
    Down(String),
}

impl std::fmt::Display for E {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        match self {
            E::Core(c, m) => write!(f, "Dogecoin Core error {c}: {m}"),
            E::Down(m) => write!(f, "Dogecoin Core isn't answering: {m}"),
        }
    }
}

const MAX_REPLY: usize = 64 << 20;

impl Rpc {
    pub fn new(conf: &Conf) -> Rpc {
        Rpc { conf: conf.clone(), conn: None }
    }
    pub fn call(&mut self, method: &str, params: &str) -> Result<J, E> {
        let reused = self.conn.is_some();
        let r = self.once(method, params);
        match r {
            Err(E::Down(_)) if reused => self.once(method, params), // Core drops idle connections
            r => r,
        }
    }
    fn once(&mut self, method: &str, params: &str) -> Result<J, E> {
        let r = self.http(method, params);
        let (keep, body) = match r {
            Ok(v) => v,
            Err(e) => {
                self.conn = None;
                return Err(E::Down(e));
            }
        };
        if !keep {
            self.conn = None;
        }
        let j = J::parse(&body).map_err(E::Down)?;
        match j.get("error") {
            J::Null => {}
            e => {
                let code = e.get("code").int().unwrap_or(0);
                let m = e.get("message").str().unwrap_or("").to_string();
                // -28: still starting up
                return Err(if code == -28 { E::Down(m) } else { E::Core(code, m) });
            }
        }
        match j {
            J::Obj(o) => o.into_iter().find(|(k, _)| k == "result").map(|(_, v)| v).ok_or(E::Down("no result".into())),
            _ => Err(E::Down("odd answer".into())),
        }
    }
    fn http(&mut self, method: &str, params: &str) -> Result<(bool, String), String> {
        let io = |e: std::io::Error| e.to_string();
        if self.conn.is_none() {
            let s = TcpStream::connect(&self.conf.host).map_err(io)?;
            s.set_read_timeout(Some(Duration::from_secs(120))).map_err(io)?;
            s.set_write_timeout(Some(Duration::from_secs(30))).map_err(io)?;
            s.set_nodelay(true).map_err(io)?;
            self.conn = Some(BufReader::with_capacity(1 << 16, s));
        }
        let c = self.conn.as_mut().unwrap();
        let body = format!("{{\"id\":1,\"method\":\"{method}\",\"params\":{params}}}");
        let req = format!("POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Basic {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}", self.conf.auth, body.len());
        c.get_mut().write_all(req.as_bytes()).map_err(io)?;
        let mut line = String::new();
        c.by_ref().take(4096).read_line(&mut line).map_err(io)?;
        let status = line.split(' ').nth(1).unwrap_or("").to_string();
        if status == "401" || status == "403" {
            return Err("it refused the login from dogecoin.conf".into());
        }
        let (mut len, mut keep) = (None, true);
        for _ in 0..100 {
            line.clear();
            c.by_ref().take(8192).read_line(&mut line).map_err(io)?;
            let l = line.trim_end().to_ascii_lowercase();
            if l.is_empty() {
                break;
            }
            if let Some(v) = l.strip_prefix("content-length:") {
                len = v.trim().parse::<usize>().ok();
            }
            keep &= !(l.starts_with("connection:") && l.contains("close"));
        }
        let len = len.filter(|n| *n <= MAX_REPLY).ok_or_else(|| format!("unusable answer (HTTP {status})"))?;
        let mut b = vec![0; len];
        c.read_exact(&mut b).map_err(io)?;
        Ok((keep, String::from_utf8(b).map_err(|_| "odd text")?))
    }

    pub fn tip(&mut self) -> Result<(u32, Hash), E> {
        let j = self.call("getblockchaininfo", "[]")?;
        let bad = || E::Down("odd getblockchaininfo answer".into());
        let h = j.get("blocks").int().and_then(|h| u32::try_from(h).ok()).ok_or_else(bad)?;
        Ok((h, j.get("bestblockhash").str().and_then(|s| hash_from_hex(s).ok()).ok_or_else(bad)?))
    }
    pub fn block_hash(&mut self, h: u32) -> Result<Hash, E> {
        let j = self.call("getblockhash", &format!("[{h}]"))?;
        j.str().and_then(|s| hash_from_hex(s).ok()).ok_or(E::Down("odd block hash".into()))
    }
    pub fn raw_block(&mut self, h: &Hash) -> Result<Vec<u8>, E> {
        let j = self.call("getblock", &format!("[\"{}\",false]", hex_rev(h)))?;
        j.str().and_then(|s| unhex(s).ok()).ok_or(E::Down("odd block".into()))
    }
    pub fn raw_tx(&mut self, id: &Hash) -> Result<Vec<u8>, E> {
        let j = self.call("getrawtransaction", &format!("[\"{}\",0]", hex_rev(id)))?;
        j.str().and_then(|s| unhex(s).ok()).ok_or(E::Down("odd transaction".into()))
    }
}
