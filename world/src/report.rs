//! Readable output: the state, one key, a proof, the rejections. Shared by the command line and the browser build.

use crate::engine::World;
use crate::hash::hex;
use crate::json::quote;
use crate::merkle;

fn q(s: &str) -> String {
    let mut o = String::new();
    quote(s, &mut o);
    o
}

pub fn summary(w: &World) -> String {
    let days: Vec<String> = w.days.iter().map(|d| format!("{{\"day\":{},\"height\":{},\"root\":\"{}\",\"events\":\"{}\"}}", d.day, d.height, d.root, d.events)).collect();
    format!(
        "{{\"world\":{},\"height\":{},\"root\":\"{}\",\"executives\":{},\"enterprises\":{},\"citizens\":{},\"places\":{},\"fees_koinu\":{},\"rejected\":{},\"days\":[{}]}}",
        q(&w.rules.world),
        w.height.map_or("null".into(), |h| h.to_string()),
        w.root(),
        w.executives.len(),
        w.enterprises.len(),
        w.citizens.len(),
        w.places.len(),
        w.fees_paid,
        w.rejected.len(),
        days.join(",")
    )
}

/// One piece of state with the Merkle path that ties it to the current root.
pub fn get(w: &World, key: &str) -> String {
    let leaves = w.leaves();
    match (leaves.get(key), merkle::proof(&leaves, key)) {
        (Some(v), Some(p)) => {
            let path: Vec<String> = p.iter().map(|(h, l)| format!("[\"{}\",{}]", hex(h), l)).collect();
            format!("{{\"key\":{},\"value\":{},\"root\":\"{}\",\"proof\":[{}]}}", q(key), q(v), w.root(), path.join(","))
        }
        _ => format!("{{\"key\":{},\"value\":null,\"root\":\"{}\"}}", q(key), w.root()),
    }
}

pub fn rejected(w: &World) -> String {
    let r: Vec<String> = w
        .rejected
        .iter()
        .map(|r| format!("{{\"height\":{},\"id\":{},\"index\":{},\"reason\":{}}}", r.height, q(&r.id), r.index.map_or("null".into(), |i| i.to_string()), q(&r.reason)))
        .collect();
    format!("[{}]", r.join(","))
}
