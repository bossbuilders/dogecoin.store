//! Phase 1 acceptance: tests 1 and 2 (register DOGExecutive #0001, its identity and record), plus the attacks the rules
//! must refuse. Vectors are made with ÐWallet's own signing code (tests/make_vectors.mjs).

use dworld::engine::{replay, World};
use dworld::json::{self, Value};
use dworld::{merkle, report, secp};

fn v(name: &str) -> String {
    std::fs::read_to_string(format!("{}/tests/vectors/{name}", env!("CARGO_MANIFEST_DIR"))).unwrap()
}

fn world() -> World {
    replay(&v("phase1-genesis.json"), &v("phase1-blocks.jsonl")).unwrap()
}

fn people() -> Value {
    json::parse(&v("phase1-people.json")).unwrap()
}

#[test]
fn wallet_signatures_check_out_exactly() {
    let all = json::parse(&v("sigs.json")).unwrap();
    let Value::Arr(cases) = all else { panic!() };
    assert_eq!(cases.len(), 96);
    for c in cases {
        let (a, m, s, ok) = (c.str("address").unwrap(), c.str("message").unwrap(), c.str("sig").unwrap(), c.get("valid") == Some(&Value::Bool(true)));
        assert_eq!(secp::verify_message(a, m, s), ok, "{m:?} by {a}");
    }
}

#[test]
fn executive_0001_registered_with_identity_and_history() {
    let w = world();
    let p = people();
    let (c1, alice, bob) = (p.str("c1").unwrap(), p.str("alice").unwrap(), p.str("bob").unwrap());
    // test 1: registered from the issuer's signed list
    assert_eq!(w.executives.len(), 2, "two cards; the repeated card and the fake list don't count");
    let e = &w.executives[&1];
    assert_eq!(e.card, c1);
    // test 2: a unique identity and record that survive two changes of holder
    assert_eq!(e.record.str("rarity"), Some("1/1"));
    assert_eq!(e.record.get("base").and_then(|b| b.int("lead")), Some(7));
    let kinds: Vec<_> = e.history.iter().map(|h| (h.str("e").unwrap().to_string(), h.str("to").map(|s| s.to_string()))).collect();
    assert_eq!(kinds, vec![("registered".into(), None), ("moved".into(), Some(alice.into())), ("moved".into(), Some(bob.into()))]);
    assert_eq!(w.holders[c1], bob);
    // its record, with a proof anyone can check against the root
    let g = json::parse(&report::get(&w, "exec/000001")).unwrap();
    let value = g.str("value").unwrap();
    assert!(value.contains("\"n\":1") && value.contains(bob));
    let root = dworld::hash::unhex(g.str("root").unwrap()).unwrap();
    let path: Vec<([u8; 32], bool)> = g
        .arr("proof")
        .unwrap()
        .iter()
        .map(|x| match x {
            Value::Arr(p) => (dworld::hash::unhex(p[0].as_str().unwrap()).unwrap().try_into().unwrap(), p[1] == Value::Bool(true)),
            _ => panic!(),
        })
        .collect();
    assert!(merkle::check("exec/000001", value, &path, &root.try_into().unwrap()));
}

#[test]
fn citizens_enterprises_fees_and_refusals() {
    let w = world();
    let p = people();
    let (alice, ch1) = (p.str("alice").unwrap(), p.str("ch1").unwrap());
    assert_eq!(w.citizens.len(), 1, "Bob didn't pay the fee address");
    assert_eq!(w.citizens[alice].name, "Alice");
    let e = &w.enterprises[ch1];
    assert_eq!((e.n, e.industry.as_str(), e.registered), (1, "FOOD", Some(106)));
    assert_eq!(w.enterprises.len(), 1, "a charter for an industry that isn't registered doesn't count");
    assert_eq!(w.fees_paid, 101_000_000, "1 DOGE citizenship + 0.01 DOGE registration");
    assert_eq!(w.places["harbour"].parcels, vec![p.str("p1").unwrap().to_string()]);
    let reasons: Vec<&str> = w.rejected.iter().map(|r| r.reason.as_str()).collect();
    for want in [
        "number or card already registered",
        "not signed by the world's issuer",
        "fee not paid in this transaction",
        "nonce already used (each action needs a higher one)",
        "signature doesn't match by",
        "industry isn't in the registry",
        "only the charter's holder can register it",
        "a parcel can be in one district only",
    ] {
        assert!(reasons.contains(&want), "expected a refusal: {want}; got {reasons:?}");
    }
    assert_eq!(w.days.len(), 1);
    assert_eq!(w.days[0].height, 109);
}

#[test]
fn same_blocks_same_state() {
    let (a, b) = (world(), world());
    assert_eq!(a.root(), b.root());
    assert_eq!(a.days[0].root, b.days[0].root);
    let expected = v("phase1-root.txt");
    assert_eq!(a.days[0].root, expected.trim(), "the state root changed: if the rules changed on purpose, update phase1-root.txt");
}

#[test]
fn every_change_to_a_block_changes_the_result_or_is_refused() {
    let g = v("phase1-genesis.json");
    let blocks = v("phase1-blocks.jsonl");
    let base = world().root();
    // dropping, reordering or skipping blocks
    let lines: Vec<&str> = blocks.lines().collect();
    let skip = [&lines[..3], &lines[4..]].concat().join("\n");
    assert!(replay(&g, &skip).is_err(), "a missing block stops the engine");
    // a change to any signed action or record
    let hx = |t: &str| dworld::hash::hex(t.as_bytes());
    let tampered = blocks.replacen(&hx("Moon Noodles"), &hx("Moon Noodlez"), 1);
    assert_ne!(tampered, blocks);
    let w = replay(&g, &tampered).unwrap();
    assert!(w.enterprises.is_empty());
    assert_ne!(w.root(), base);
    // a different fee address in the genesis means a different world
    let g2 = g.replacen("\"start_height\": 100", "\"start_height\": 100, \"note\": 1", 1);
    assert_ne!(replay(&g2, &blocks).unwrap().root(), base);
}

#[test]
fn a_business_owned_by_its_members() {
    let w = replay(&v("phase1-genesis.json"), &v("shared-blocks.jsonl")).unwrap();
    let p = dworld::json::parse(&v("shared-people.json")).unwrap();
    let (s1, s2, sb) = (p.str("S").unwrap(), p.str("S2").unwrap(), p.str("SB").unwrap());
    let e = w.enterprises.get(p.str("ch7").unwrap()).unwrap();
    assert_eq!(e.registered, Some(102), "registered by 2 of its 3 members");
    assert_eq!(e.wallet.as_deref(), Some(s2), "named its own wallet, then its new form did");
    assert_eq!(w.holders.get(p.str("ch7").unwrap()).map(|x| x.as_str()), Some(s2));
    assert_eq!(w.executives.get(&1).unwrap().wallet.as_deref(), Some(sb));
    assert!(w.citizens.contains_key(sb) && !w.citizens.contains_key(s1));
    let why: Vec<&str> = w.rejected.iter().map(|r| r.reason.as_str()).collect();
    assert_eq!(why, [
        "needs 2 members' signatures, has 1", "a signature from someone who isn't a member", "needs 2 members' signatures, has 1",
        "only the charter's holder can register it", "a shared wallet's action has sigs, not sig", "a member's signature doesn't match",
        "only the card's holder can name its wallet", "a signature from someone who isn't a member",
        "only the charter's holder can name its wallet", "that is already its wallet",
        "not a shared-wallet script", "not a shared-wallet script", "redeem script isn't the shared wallet's",
        "redeem and sigs are for shared wallets", "that is already its wallet",
    ]);
    assert_eq!(w.root(), v("shared-root.txt").trim());
}

#[test]
fn shared_wallet_scripts_both_wallets_make() {
    use dworld::shared::members;
    // a 2-of-3 and a 1-of-1 with a backup key, made by ÐWallet (shared-blocks.jsonl)
    let p = dworld::json::parse(&v("shared-people.json")).unwrap();
    let found = p.arr("redeems").unwrap();
    assert_eq!(found.len(), 3);
    for r in found {
        let raw = dworld::hash::unhex(r.as_str().unwrap()).unwrap();
        assert!(members(&raw).is_some(), "{:?}", r.as_str());
        let mut broken = raw.clone();
        broken.pop();
        assert!(members(&broken).is_none());
    }
    assert!(members(&[0x51, 0x21]).is_none());
}
