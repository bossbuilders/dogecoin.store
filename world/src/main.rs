//! dworld: run the ÐWorld Engine on a genesis record and a file of blocks (one JSON object per line).
//!
//!   dworld <genesis.json> <blocks.jsonl>               summary: height, root, counts, closed days
//!   dworld <genesis.json> <blocks.jsonl> get <key>     one piece of state, with its Merkle proof
//!   dworld <genesis.json> <blocks.jsonl> leaves        every key and value
//!   dworld <genesis.json> <blocks.jsonl> rejected      inscriptions and actions that didn't count, and why
//!   dworld follow --genesis FILE --dawg http://127.0.0.1:8090 --data FOLDER [--port 8095]
//!                                                      the real chain, read from ÐAWG's DogeWorld feed (see follow.rs)

use dworld::{engine, report};

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.get(1).map(|s| s.as_str()) == Some("follow") {
        let mut o = std::collections::HashMap::new();
        let mut it = a[2..].iter();
        while let (Some(k), Some(v)) = (it.next(), it.next()) {
            o.insert(k.trim_start_matches("--").to_string(), v.clone());
        }
        let need = |k: &str| o.get(k).cloned().unwrap_or_else(|| {
            eprintln!("usage: dworld follow --genesis FILE --dawg http://127.0.0.1:8090 --data FOLDER [--port 8095]");
            std::process::exit(2)
        });
        let port = o.get("port").and_then(|p| p.parse().ok()).unwrap_or(8095);
        let poll = o.get("poll").and_then(|p| p.parse().ok()).unwrap_or(3000);
        if let Err(e) = dworld::follow::run(&need("genesis"), &need("dawg"), &need("data"), port, poll) {
            eprintln!("stopped: {e}");
            std::process::exit(1);
        }
        return;
    }
    if a.len() < 3 {
        eprintln!("usage: dworld <genesis.json> <blocks.jsonl> [get <key> | leaves | rejected]");
        std::process::exit(2);
    }
    let read = |p: &str| std::fs::read_to_string(p).unwrap_or_else(|e| {
        eprintln!("can't read {p}: {e}");
        std::process::exit(2)
    });
    let w = match engine::replay(&read(&a[1]), &read(&a[2])) {
        Ok(w) => w,
        Err(e) => {
            eprintln!("stopped: {e}");
            std::process::exit(1)
        }
    };
    match a.get(3).map(|s| s.as_str()) {
        None => println!("{}", report::summary(&w)),
        Some("get") => println!("{}", report::get(&w, a.get(4).map_or("", |s| s))),
        Some("leaves") => {
            for (k, v) in w.leaves() {
                println!("{k}\t{v}");
            }
        }
        Some("rejected") => println!("{}", report::rejected(&w)),
        Some(x) => {
            eprintln!("unknown command {x}");
            std::process::exit(2)
        }
    }
}
