//! Checks ÐAWG against an ord-dogecoin indexer, using random Doginals. It only reads.
use crate::chain::{hash_from_hex, hex_rev, Hash};
use crate::db::{Db, V};
use crate::index::rec_by_num;
use crate::rpc::{Conf, Rpc, J};
use crate::tokens::{count, holder_key, scan, Dune, Token};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::Duration;

pub fn get(host: &str, path: &str) -> Result<(u16, String), String> {
    let io = |e: std::io::Error| format!("{host}: {e}");
    let mut s = TcpStream::connect(host).map_err(io)?;
    s.set_read_timeout(Some(Duration::from_secs(60))).map_err(io)?;
    // HTTP/1.0, so the answer comes in one piece
    write!(s, "GET {path} HTTP/1.0\r\nHost: {host}\r\nAccept: application/json\r\n\r\n").map_err(io)?;
    let mut b = vec![];
    s.take(8 << 20).read_to_end(&mut b).map_err(io)?;
    let t = String::from_utf8_lossy(&b);
    let (head, body) = t.split_once("\r\n\r\n").ok_or("odd answer")?;
    let code = head.split(' ').nth(1).and_then(|c| c.parse().ok()).ok_or("odd answer")?;
    Ok((code, body.trim().to_string()))
}

/// Which block a transaction is in, according to Core.
struct Core {
    rpc: Rpc,
    heights: HashMap<String, i64>,
}

impl Core {
    fn height(&mut self, id: &Hash) -> Result<i64, String> {
        let j = self.rpc.call("getrawtransaction", &format!("[\"{}\",1]", hex_rev(id))).map_err(|e| e.to_string())?;
        let b = j.get("blockhash").str().ok_or("Core didn't say which block a transaction is in")?.to_string();
        if let Some(h) = self.heights.get(&b) {
            return Ok(*h);
        }
        let h = self.rpc.call("getblockheader", &format!("[\"{b}\",true]")).map_err(|e| e.to_string())?.get("height").int().ok_or("Core didn't say how high a block is")?;
        self.heights.insert(b, h);
        Ok(h)
    }
}

pub fn run(dir: &str, ord: &str, sample: u32, conf: Option<&str>) -> Result<(), String> {
    let mut core = conf.map(|c| Conf::read(c).map(|c| Core { rpc: Rpc::new(&c), heights: HashMap::new() })).transpose()?;
    let host = ord.strip_prefix("http://").unwrap_or(ord).trim_end_matches('/');
    let height = || get(host, "/block-count").and_then(|(_, b)| b.parse::<i64>().map_err(|_| "ord didn't give its block count".to_string())).map(|n| n - 1);
    let db = Db::open(&format!("{dir}/dawg.sqlite"), false)?;
    let mut seed = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(1, |d| d.as_nanos() as u64) | 1;
    let (mut same, mut places, mut moved, mut later, mut wrong) = (0, 0, 0, 0, 0);
    let ord_at = height()?;
    let ours = db.int("SELECT max(height) FROM blocks", &[])?.unwrap_or(0);
    let shared = ord_at.min(ours);
    // Only Doginals both have read about.
    let count = db.int("SELECT max(num)+1 FROM doginals WHERE height<=?", &[crate::db::V::I(shared)])?.unwrap_or(0) as u64;
    if count == 0 {
        return Err("nothing to compare yet".into());
    }
    println!("ord has read up to block {ord_at}, ÐAWG up to {ours}. They share {count} Doginals; checking {sample} picked at random.");
    for i in 0..sample {
        seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17;
        let mut n = seed % count;
        db.exec("BEGIN")?;
        if i % 2 == 1 {
            // Every other one: a Doginal that has moved since it was made. Those are the ones a mistake would show up in.
            n = db.int("SELECT num FROM doginals WHERE num>=? AND num<min(?,?) AND at IS NOT NULL LIMIT 1", &[V::I(n as i64), V::I(count as i64), V::I(n as i64 + 200_000)])?.unwrap_or(n as i64) as u64;
        }
        let r = rec_by_num(&db, n)?;
        let ours = db.int("SELECT max(height) FROM blocks", &[])?.unwrap_or(0);
        db.exec("COMMIT")?;
        let Some(r) = r else { wrong += 1; println!("DIFFERENT #{n}: ÐAWG has no record"); continue };
        let id = format!("{}i0", hex_rev(&r.first));
        let before = height()?;
        let (code, body) = get(host, &format!("/inscription/{id}"))?;
        let after = height()?;
        let j = J::parse(&body).unwrap_or(J::Null);
        if code != 200 || j.get("number").int().is_none() {
            wrong += 1;
            println!("DIFFERENT #{n} {id}: ord answers HTTP {code}");
            continue;
        }
        let mut diff = vec![];
        for (k, v) in [("number", n), ("height", r.height as u64), ("content_length", r.body)] {
            if j.get(k).int() != Some(v as i64) {
                diff.push(format!("{k}: ord {:?}, ÐAWG {v}", j.get(k).int()));
            }
        }
        // The same place is agreement, whichever blocks the two have read. A different place is only a mistake if the one
        // that has read less had already read the block with the move. Core knows which block that is.
        let at = format!("{}:{}:{}", hex_rev(&r.at), r.vout, r.off);
        let theirs = j.get("satpoint").str().unwrap_or("nothing").to_string();
        let fair = if r.lost { None } else if theirs == at || before == ours && after == ours { Some(true) } else if let Some(c) = core.as_mut() {
            match theirs.split(':').next().and_then(|t| hash_from_hex(t).ok()) {
                None => Some(true),
                Some(t) if t == r.at => Some(true), // the same payment, so no later move explains it
                Some(_) if after <= ours => Some(c.height(&r.at)? <= before),
                Some(t) if before >= ours => Some(c.height(&t)? <= ours),
                Some(_) => Some(false), // one passed the other in the middle of this question
            }
        } else { None };
        match fair {
            Some(true) => {
                places += 1;
                moved += (r.at != r.last) as u32;
                if theirs != at {
                    diff.push(format!("place: ord {theirs}, ÐAWG {at}"));
                }
            }
            _ => later += 1,
        }
        if diff.is_empty() { same += 1 } else {
            wrong += 1;
            println!("DIFFERENT #{n} {id}: {}", diff.join("; "));
        }
    }
    println!("{same} the same, {wrong} different.");
    let why = if later == 0 { String::new() } else if core.is_some() { format!("; {later} not checked, because they moved after the block the other one is at") }
        else { format!("; {later} not checked, because the two aren't at the same block (add --conf to check more)") };
    println!("Current place checked for {places}, of which {moved} had moved since they were made{why}.");
    wrong += tokens(&db, host, sample, &height)?;
    if wrong > 0 { Err("ÐAWG and ord disagree. Don't use ÐAWG for ÐWallet until this is explained.".into()) } else { Ok(()) }
}

/// Compares tokens too, when the other indexer keeps them and has read exactly the same blocks.
fn tokens(db: &Db, host: &str, sample: u32, height: &dyn Fn() -> Result<i64, String>) -> Result<u32, String> {
    let (a, _) = get(host, "/api/v1/drc20/tokens?limit=1")?;
    let (b, _) = get(host, "/api/v1/dunes/tokens?limit=1")?;
    if a != 200 && b != 200 {
        println!("Tokens NOT checked: that indexer was set up without DRC-20 and Dunes.");
        return Ok(0);
    }
    db.exec("BEGIN")?;
    let ours = db.int("SELECT max(height) FROM blocks", &[])?.unwrap_or(0);
    if height()? != ours {
        println!("Tokens NOT checked: the two aren't at the same block, and balances change with every block.");
        return db.exec("COMMIT").map(|_| 0);
    }
    let escape = |s: &str| s.bytes().map(|b| format!("%{b:02X}")).collect::<String>();
    let mut jobs: Vec<(String, String, Vec<(&str, String)>)> = vec![];
    if a == 200 {
        let mut all = vec![];
        scan(db, b"T", b"", u32::MAX, |k, v| { all.push((k[1..].to_vec(), Token::from(&v)?)); Ok(()) })?;
        for (tick, t) in all {
            jobs.push((format!("DRC-20 {}", t.shown), format!("/api/v1/drc20/tokens/{}", escape(&t.shown)), vec![("deploy_inscription_number", t.deploy.to_string()),
                ("max_atomic", t.supply.to_string()), ("limit_atomic", t.limit.to_string()), ("minted_atomic", t.minted.to_string()), ("holder_count", count(db, &holder_key(&tick))?.to_string())]));
        }
    }
    if b == 200 {
        scan(db, b"D", b"", u32::MAX, |k, v| {
            let (id, d) = (u128::from_be_bytes(k[1..17].try_into().unwrap()), Dune::from(&v)?);
            jobs.push((format!("Dune {}", d.name()), format!("/api/v1/dunes/tokens/{}:{}", id >> 16, id & 0xffff), vec![("dune", d.name()), ("number", d.number.to_string()), ("supply_atomic", d.supply.to_string()),
                ("premine_atomic", d.premine.to_string()), ("mints_atomic", d.mints.to_string()), ("burned_atomic", d.burned.to_string())]));
            Ok(())
        })?;
    }
    db.exec("COMMIT")?;
    let step = (jobs.len() / sample.max(1) as usize).max(1);
    let (mut same, mut wrong) = (0, 0);
    let mut lines = vec![];
    for (name, path, want) in jobs.iter().step_by(step) {
        let (code, body) = get(host, path)?;
        let j = J::parse(&body).unwrap_or(J::Null);
        let diff: Vec<String> = want.iter().filter_map(|(k, v)| {
            let t = match j.get("token").get(k) { J::Null => j.get(k), t => t };
            let got = match t { J::Str(s) | J::Num(s) => s.clone(), _ => format!("nothing (HTTP {code})") };
            (got != *v).then(|| format!("{k}: ord {got}, ÐAWG {v}"))
        }).collect();
        if diff.is_empty() { same += 1 } else {
            wrong += 1;
            lines.push(format!("DIFFERENT {name}: {}", diff.join("; ")));
        }
    }
    if height()? != ours {
        println!("Tokens NOT checked: a new block arrived while comparing. Run it again.");
        return Ok(0);
    }
    lines.iter().for_each(|l| println!("{l}"));
    println!("Tokens: {same} the same, {wrong} different.");
    Ok(wrong)
}
