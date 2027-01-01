//! Answers questions about the ÐSocial rules, one JSON object per line in, one line out. Used to compare the checkers.
use std::io::{BufRead, Write};

fn main() {
    let (stdin, mut out) = (std::io::stdin(), std::io::stdout().lock());
    for line in stdin.lock().lines() {
        let q = dworld::json::parse(&line.expect("UTF-8 text")).expect("a JSON question");
        let a = dsocial_rules::answer(&q).expect("a question these rules answer");
        writeln!(out, "{}", dworld::json::canon(&a)).expect("output");
    }
}
