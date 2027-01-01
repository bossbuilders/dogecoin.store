use dworld::json::{canon, parse};

#[test]
fn every_vector() {
    let text = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../spec/vectors.jsonl")).unwrap();
    let mut wrong = vec![];
    for line in text.lines() {
        let v = parse(line).unwrap();
        let got = dsocial_rules::answer(v.get("q").unwrap()).expect("a question these rules answer");
        if canon(&got) != canon(v.get("want").unwrap()) {
            wrong.push(format!("{}\n  want {}\n  got  {}", v.str("name").unwrap(), canon(v.get("want").unwrap()), canon(&got)));
        }
    }
    assert!(text.lines().count() > 100 && wrong.is_empty(), "{}", wrong.join("\n"));
}
