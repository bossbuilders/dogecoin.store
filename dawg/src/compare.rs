//! Checks ÐAWG against an ord-dogecoin indexer, using random Doginals. It only reads.
use crate::chain::hex_rev;
use crate::db::Db;
use crate::index::rec_by_num;
use crate::rpc::J;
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

pub fn run(dir: &str, ord: &str, sample: u32) -> Result<(), String> {
    let host = ord.strip_prefix("http://").unwrap_or(ord).trim_end_matches('/');
    let height = || get(host, "/block-count").and_then(|(_, b)| b.parse::<i64>().map_err(|_| "ord didn't give its block count".to_string())).map(|n| n - 1);
    let db = Db::open(&format!("{dir}/dawg.sqlite"), false)?;
    let mut seed = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(1, |d| d.as_nanos() as u64) | 1;
    let (mut same, mut places, mut later, mut wrong) = (0, 0, 0, 0);
    let ord_at = height()?;
    let ours = db.int("SELECT max(height) FROM blocks", &[])?.unwrap_or(0);
    let shared = ord_at.min(ours);
    // Only Doginals both have read about.
    let count = db.int("SELECT max(num)+1 FROM doginals WHERE height<=?", &[crate::db::V::I(shared)])?.unwrap_or(0) as u64;
    if count == 0 {
        return Err("nothing to compare yet".into());
    }
    println!("ord has read up to block {ord_at}, ÐAWG up to {ours}. Checking {sample} of {count} shared Doginals.");
    for _ in 0..sample {
        seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17;
        let n = seed % count;
        db.exec("BEGIN")?;
        let r = rec_by_num(&db, n)?;
        let ours = db.int("SELECT max(height) FROM blocks", &[])?.unwrap_or(0);
        db.exec("COMMIT")?;
        let Some(r) = r else { wrong += 1; println!("DIFFERENT #{n}: ÐAWG has no record"); continue };
        let id = format!("{}i0", hex_rev(&r.first));
        let before = height()?;
        let (code, body) = get(host, &format!("/inscription/{id}"))?;
        let level = before == ours && height()? == ours;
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
        // Where it is now can only be compared when both have read exactly the same blocks.
        if level && !r.lost {
            places += 1;
            let at = format!("{}:{}:{}", hex_rev(&r.at), r.vout, r.off);
            if j.get("satpoint").str() != Some(&at) {
                diff.push(format!("place: ord {:?}, ÐAWG {at}", j.get("satpoint").str()));
            }
        } else {
            later += 1;
        }
        if diff.is_empty() { same += 1 } else {
            wrong += 1;
            println!("DIFFERENT #{n} {id}: {}", diff.join("; "));
        }
    }
    println!("{same} the same, {wrong} different. Current place checked for {places}{}.", if later > 0 { format!("; {later} not checked, because the two aren't at the same block") } else { String::new() });
    if wrong > 0 { Err("ÐAWG and ord disagree. Don't use ÐAWG for ÐWallet until this is explained.".into()) } else { Ok(()) }
}
