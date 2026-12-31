//! The state fingerprint: a Merkle tree over every leaf (key, value), sorted by key.
//! leaf = sha256(0x00 ‖ key ‖ 0x00 ‖ value), node = sha256(0x01 ‖ left ‖ right); an odd node moves up unchanged.

use crate::hash::sha256;
use std::collections::BTreeMap;

pub fn leaf(k: &str, v: &str) -> [u8; 32] {
    let mut d = vec![0u8];
    d.extend_from_slice(k.as_bytes());
    d.push(0);
    d.extend_from_slice(v.as_bytes());
    sha256(&d)
}

fn node(a: &[u8; 32], b: &[u8; 32]) -> [u8; 32] {
    let mut d = vec![1u8];
    d.extend_from_slice(a);
    d.extend_from_slice(b);
    sha256(&d)
}

pub fn root(leaves: &BTreeMap<String, String>) -> [u8; 32] {
    let mut level: Vec<[u8; 32]> = leaves.iter().map(|(k, v)| leaf(k, v)).collect();
    if level.is_empty() {
        return sha256(b"");
    }
    while level.len() > 1 {
        level = level.chunks(2).map(|p| if p.len() == 2 { node(&p[0], &p[1]) } else { p[0] }).collect();
    }
    level[0]
}

/// The hashes needed to go from one leaf to the root: (sibling, sibling_is_on_the_left).
pub fn proof(leaves: &BTreeMap<String, String>, key: &str) -> Option<Vec<([u8; 32], bool)>> {
    let mut i = leaves.keys().position(|k| k == key)?;
    let mut level: Vec<[u8; 32]> = leaves.iter().map(|(k, v)| leaf(k, v)).collect();
    let mut path = vec![];
    while level.len() > 1 {
        let sib = i ^ 1;
        if sib < level.len() {
            path.push((level[sib], sib < i));
        }
        level = level.chunks(2).map(|p| if p.len() == 2 { node(&p[0], &p[1]) } else { p[0] }).collect();
        i /= 2;
    }
    Some(path)
}

pub fn check(k: &str, v: &str, path: &[([u8; 32], bool)], root: &[u8; 32]) -> bool {
    let mut h = leaf(k, v);
    for (sib, left) in path {
        h = if *left { node(sib, &h) } else { node(&h, sib) };
    }
    &h == root
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn proofs() {
        for n in 1..12 {
            let m: BTreeMap<String, String> = (0..n).map(|i| (format!("k{i:02}"), format!("v{i}"))).collect();
            let r = root(&m);
            for (k, v) in &m {
                let p = proof(&m, k).unwrap();
                assert!(check(k, v, &p, &r));
                assert!(!check(k, "other", &p, &r));
            }
        }
    }
}
